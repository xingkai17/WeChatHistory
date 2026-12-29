"""Observe the foreground conversation without generating input events."""

import argparse
import hashlib
import itertools
import json
import os
import re
import sqlite3
import subprocess
import time
from contextlib import closing

import cv2
import numpy as np

from collector import group_ocr, identity, idle, message_time
from collector.history import ROOT, BlankFrame, allowed, boxes, capture, ocr
from collector.watch import Archive, Pages


def vertical_edge(frame):
    # Require one continuous divider crossing the header, timeline and composer.
    # A floating card or a second plausible sidebar must not shift the OCR crop.
    limit = min(480, frame.shape[1] - 450)
    if limit < 180 or len(frame) < 300:
        raise ValueError("unknown header")
    band = frame[:, 178 : limit + 2, 0].astype(np.int16)
    bright = (band[:, 3:] >= 245) & (band[:, 3:] - band[:, :-3] >= 8)
    strength = bright[55:-10].mean(axis=0)
    strong = np.flatnonzero(strength >= 0.75)
    if not len(strong):
        return None
    if np.ptp(strong) > 3:
        raise ValueError("unknown header")
    pos = int(np.flatnonzero(strength == strength.max())[-1])
    if strength[pos] < 0.90 or any(
        part[:, pos].mean() < 0.70
        for part in (bright[10:45], bright[55:-100], bright[-100:-10])
    ):
        raise ValueError("unknown header")
    return 180 + pos


def sidebar_edge(frame):
    # Locate the sidebar boundary from the flat line under the chat header.
    line = frame[51, :, 0]
    edge = np.flatnonzero(line[:-30] != line[-80])
    if not len(edge) or not 180 <= edge[-1] <= len(line) - 450:
        # A pinned card can cover the right half of the header separator.
        # Require a unique flat left run aligned with the sidebar boundary.
        breaks = np.flatnonzero(np.diff(line) != 0)
        candidates = [
            int(a)
            for a, b in itertools.pairwise(breaks)
            if 180 <= a <= min(480, len(line) - 450)
            and b - a >= 240
            and 218 <= line[a + 1] <= 246
            and np.median(frame[52, a + 1 : a + 220, 0]) >= int(line[a + 1]) + 3
            and np.ptp(frame[52, a + 1 : a + 220, 0]) <= 2
        ]
        divider=vertical_edge(frame)
        if divider is not None:
            return divider
        if len(candidates) != 1:
            raise ValueError("unknown header")
        start = candidates[0]
    else:
        start = int(edge[-1])
    # A clipped message can intersect row 51. Check the full-height divider.
    if start > 480:
        # A wide bubble can reach well beyond the normal sidebar range.
        # Prefer only a unique divider spanning header, timeline and composer.
        divider = vertical_edge(frame)
        if divider is not None:
            return divider
    if 180 <= start <= 480:
        band = frame[10:-10, 180:485, 0].astype(np.int16)
        score = ((band[:, 3:] - band[:, :-3] >= 8) & (band[:, 3:] >= 245)).mean(axis=0)
        edges = np.flatnonzero(score >= 0.75)
        if len(edges) and np.ptp(edges) <= 3 and score.max() >= 0.9:
            divider = int(score.argmax()) + 182
            if divider + 12 < start and line[divider + 1] == line[-80]:
                start = divider
    return start


def title(frame):
    start = sidebar_edge(frame)
    header = frame[4:50, start + 3 : -142]
    name, members, marker = read_header(header)
    return name, start, members, marker


# Normalized 16x16 binary colour silhouettes. No chat text or image is stored.
HUNDRED = "008c0bcf3f7b7e737e733c733cf63cf66fbc630040f0cff80c0003fc3ff87800"
BADGE = "07f007f01ffc380e3006e003e003e001e000e000e000f00038001a201fe01800"


def icon_positions(mask, reference):
    target = np.unpackbits(
        np.frombuffer(bytes.fromhex(reference), dtype=np.uint8)
    ).reshape(16, 16)
    binary = mask.astype(np.uint8)
    expanded = cv2.dilate(binary, np.ones((3, 3), np.uint8))
    for contour in cv2.findContours(
        expanded, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if not (13 <= w <= 25 and 13 <= h <= 25 and abs(y + h / 2 - 23) < 6):
            continue
        pixels = binary[y + 1 : y + h - 1, x + 1 : x + w - 1]
        shape = cv2.resize(pixels, (16, 16), interpolation=cv2.INTER_NEAREST)
        if np.count_nonzero(shape & target) / np.count_nonzero(shape | target) >= 0.64:
            yield x, x + w


class HeaderUnavailable(ValueError):
    status = "uncertain_title"


class EmptyHeader(HeaderUnavailable):
    status = "empty_header"


def _title_parts(header, scale):
    return sorted(
        (x, t.strip(), c, x + w)
        for t, x, y, w, h, c in ocr(cv2.resize(header, None, fx=scale, fy=scale))
        if t.strip() and 0.24 < y + h / 2 < 0.76
    )


def _retry_title(header):
    # Keep the same geometry for badge/emoji positions. Do not expand into
    # the conversation list or use any text from a previous frame.
    gray = cv2.cvtColor(header, cv2.COLOR_BGR2GRAY)
    if np.ptp(gray) < 24:
        raise HeaderUnavailable("ambiguous title")
    enhanced = cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX)
    if np.median(enhanced) < 128:
        enhanced = 255 - enhanced
    enhanced = cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)
    candidates = []
    for image, scale in ((header, 2), (enhanced, 4)):
        parts = _title_parts(image, scale)
        if (
            not parts
            or parts[0][0] * header.shape[1] > 40
            or min(p[2] for p in parts) < 0.60
        ):
            raise HeaderUnavailable("ambiguous title")
        candidates.append(parts)
    first, second = candidates
    if [p[1].casefold() for p in first] != [p[1].casefold() for p in second] or any(
        max(abs(a[0] - b[0]), abs(a[3] - b[3])) * header.shape[1] > 10
        for a, b in zip(first, second)
    ):
        raise HeaderUnavailable("conflicting title")
    return first


def read_header(header):
    if not header.size or np.ptp(header) < 16:
        raise EmptyHeader("empty chat header")
    b, g, r = cv2.split(header.astype(np.int16))
    hundreds = sorted(icon_positions(r - g > 50, HUNDRED))
    badges = list(icon_positions(b - r > 50, BADGE))
    header = header.copy()
    for x, end in hundreds + badges:
        header[:, max(0, x - 1) : end + (5 if (x, end) in badges else 1)] = header[0, x]
    parts = _title_parts(header, 3)
    leading_icon = bool(hundreds and hundreds[0][0] <= 40)
    if (
        not parts
        or parts[0][2] < 0.3
        or (not leading_icon and parts[0][0] * header.shape[1] > 40)
    ):
        if not parts and hundreds:
            raise HeaderUnavailable("icon without title")
        parts = _retry_title(header)
    for left, end in hundreds:
        if any(
            x * header.shape[1] < left and right * header.shape[1] > end
            for x, _, _, right in parts
        ):
            raise HeaderUnavailable("OCR merged across emoji")
        parts.append((left / header.shape[1], "💯", 1, end / header.shape[1]))
    parts.sort()
    if not parts or parts[0][0] * header.shape[1] > 40 or parts[0][2] < 0.3:
        raise HeaderUnavailable("ambiguous title")
    text = " ".join(t for _, t, _, _ in parts).replace(" 💯", "💯").replace("💯 ", "💯")
    name, members, marker = parse_title(text)
    if members and marker is None:
        # Require visible blank space after the member count. A clipped or
        # unrecognized icon is insufficient evidence for an ordinary group.
        right = round(max(part[3] for part in parts) * header.shape[1])
        if any(-2 <= x - right <= 22 for x, _ in badges):
            return name, members, "likely"
        gap = header[9:37, right + 2 : right + 38]
        if not badges and gap.shape[1] == 36 and np.min(gap) > 225:
            marker = "plain"
    return name, members, marker


def parse_title(text):
    text = text.strip()
    match = re.fullmatch(
        r"(.+?)\s*[(（]\s*([1-9][0-9]{0,4})\s*[)）]\s*(0|O|o|○|企业微信|企微)?", text
    )
    name = match[1].strip() if match else text
    if not name or name.endswith(("...", "…")):
        raise HeaderUnavailable("truncated title")
    if not match:
        return name, None, None
    # A badge can be missed by OCR. Keep an earlier positive identification.
    marker = (
        "explicit"
        if match[3] in ("企业微信", "企微")
        else ("likely" if match[3] else None)
    )
    return "群聊·" + name, int(match[2]), marker


def prepare_index(db):
    db.execute("""CREATE TABLE IF NOT EXISTS conversations(
        id TEXT PRIMARY KEY,title TEXT,segments INTEGER,total INTEGER,
        mine INTEGER,extra INTEGER,updated INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS group_info(
        id TEXT PRIMARY KEY, members INTEGER, wecom TEXT)""")

    identity.prepare(db)
    db.execute("""CREATE VIEW IF NOT EXISTS group_summary AS
        SELECT c.id,substr(c.title,4) AS name, g.members,
            CASE WHEN g.wecom IN ('confirmed','explicit','likely') THEN '企业微信群'
                 WHEN g.wecom='plain' THEN '普通微信群'
                 ELSE '待确认' END AS category,
            CASE g.wecom WHEN 'confirmed' THEN '人工确认'
                 WHEN 'explicit' THEN '企微文字'
                 WHEN 'likely' THEN '标识推断'
                 WHEN 'plain' THEN '未见标识'
                 ELSE '证据不足' END AS evidence,
            c.total,c.mine FROM conversations c LEFT JOIN group_info g ON c.id=g.id
            WHERE c.title LIKE '群聊·%'""")


def show_groups(db):
    prepare_index(db)
    print("类别\t群名\t人数\t消息数\t本人发送\t依据")
    for row in db.execute(
        "SELECT category,name,members,total,mine,evidence FROM group_summary ORDER BY category,name"
    ):
        print(*row, sep="\t")


def group_info(db, digest, members, marker):
    if members is not None:
        db.execute(
            """INSERT INTO group_info VALUES(?,?,?)
            ON CONFLICT(id) DO UPDATE SET members=excluded.members,
            wecom=CASE WHEN group_info.wecom='confirmed' THEN 'confirmed'
                       WHEN excluded.wecom='confirmed' THEN 'confirmed'
                       WHEN group_info.wecom='explicit' THEN 'explicit'
                       WHEN group_info.wecom='likely' AND excluded.wecom='plain' THEN 'likely'
                       ELSE coalesce(excluded.wecom,group_info.wecom) END""",
            (digest, members, marker),
        )


def normalize_existing(db, old_title, *, verified_header=None):
    # Explicit migration only. Keep the original archive ID and all message rows.
    prepare_index(db)
    name, members, _ = verified_header or parse_title(old_title)
    if members is None:
        raise ValueError("not a group")
    rows = db.execute(
        "SELECT id FROM conversations WHERE title IN (?,?)", (name, old_title)
    ).fetchall()
    if len(rows) != 1:
        raise ValueError("missing or multiple archives")
    digest = rows[0][0]
    db.execute("UPDATE conversations SET title=? WHERE id=?", (name, digest))
    group_info(
        db, digest, members, "confirmed" if not verified_header else verified_header[2]
    )


def viewport(frame, start):
    area = frame[:, start + 5 : -14]
    # Exclude the entire composer or official account menu.
    rows = np.flatnonzero(
        (np.ptp(area[:, 90:-90, 0], axis=1) <= 2)
        & (area[:, 120, 0] < 247)
        & (area[:, 120, 0] > 180)
    )
    rows = rows[(rows > len(frame) * 0.45) & (rows < len(frame) - 25)]
    if not len(rows):
        # The last bubble can touch the input divider. Only accept a single
        # nearly uniform separator with a bright, flat margin immediately below.
        band = area[:, 90:-90, 0]
        rows = np.flatnonzero(
            (np.ptp(band, axis=1) <= 7)
            & (band.min(axis=1) >= 225)
            & (band.max(axis=1) <= 244)
        )
        rows = [
            y
            for y in rows
            if len(frame) * 0.45 < y < len(frame) - 25
            and band[y + 1 : y + 5].min() >= 247
        ]
        if len(rows) != 1:
            raise ValueError("unknown footer")
    return area[54 : rows[0] - 1].copy()


def dialog_visible(other):
    # Only inspect non-bubble text. Never match a single action word.
    labels = {
        re.sub(r"[\s?？。！!]+", "", text) for text, score in other if score >= 0.3
    }
    if any(
        re.match(r"^(微信号|WeChatID)[:：]", label, re.IGNORECASE) for label in labels
    ):
        return True
    if "取消" not in labels:
        return False
    for prompt, action in (
        ("修改群聊名称", "修改"),
        ("修改群名称", "修改"),
        ("修改群昵称", "修改"),
        ("删除该聊天", "删除"),
        ("删除聊天记录", "删除"),
        ("清空聊天记录", "清空"),
        ("退出群聊", "退出"),
        ("删除并退出", "删除并退出"),
        ("确认退出微信", "退出"),
    ):
        if labels.intersection(
            {prompt, "是否" + prompt, "确定要" + prompt, "确认" + prompt}
        ) and labels.intersection({action, "确认", "确定"}) - {prompt}:
            return True
    return False


def read_times(masked, text, live):
    """One extra pass over isolated, faint lines missed in the masked panel."""
    height, width = masked.shape[:2]
    now = message_time.datetime.now()
    labels = message_time.markers(text, height, width, live=live, now=now)
    mid = width // 2
    if mid < 140:
        return labels
    gray = cv2.cvtColor(masked, cv2.COLOR_BGR2GRAY)
    # Never crop off an unreadable date and reinterpret the remaining clock.
    ink = gray[:, mid - 140 : mid + 140] < 222
    edges = np.diff(np.r_[False, ink.any(axis=1), False].astype(np.int8))
    bands = []
    for start, stop in zip(
        np.flatnonzero(edges == 1), np.flatnonzero(edges == -1), strict=True
    ):
        if not (7 <= stop - start <= 21 and 4 <= start and stop + 4 < height):
            continue
        if ink[start - 4 : start].any() or ink[stop : stop + 4].any():
            continue
        cols = np.flatnonzero(ink[start:stop].any(axis=0))
        if (
            cols[0] < 8
            or cols[-1] > 271
            or abs(cols[0] + cols[-1] - 280) > 38
            or not 19 <= cols[-1] - cols[0] <= 232
            or gray[start:stop, mid - 140 : mid + 140].min() < 70
        ):
            continue
        if any(abs(stop - y) <= 6 and t for y, t in labels):
            continue
        if any(
            abs((y + h) * height - stop) <= 5
            and abs(x + w / 2 - 0.5) * width < 135
            and re.search(r"[昨前周星期年月日]|[a-zA-Z]{3}", word)
            for word, x, y, w, h, _ in text
        ):
            continue
        bands.append((start, stop))
    if not bands:
        return labels
    # Batch selected strips so a busy conversation still costs one OCR call.
    strips = []
    for start, stop in bands:
        strip = gray[start - 4 : stop + 4, mid - 140 : mid + 140]
        strip = cv2.normalize(strip, None, 0, 255, cv2.NORM_MINMAX)
        strips.append(
            cv2.copyMakeBorder(
                strip, 0, 36 - len(strip), 0, 0, cv2.BORDER_CONSTANT, value=255
            )
        )
    stacked = np.vstack(strips)
    retry = ocr(cv2.resize(stacked, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC))
    for i, (start, stop) in enumerate(bands):
        hits = [
            (t, x, (y * len(stacked) - 36 * i) / 36, w, h * len(stacked) / 36, c)
            for t, x, y, w, h, c in retry
            if int((y + h / 2) * len(stacked) // 36) == i
        ]
        if not hits or min(hit[-1] for hit in hits) < 0.5:
            continue
        active = np.flatnonzero(ink[start:stop].any(axis=0))
        if (
            min(hit[1] for hit in hits) * 280 > active[0] + 6
            or max(hit[1] + hit[3] for hit in hits) * 280 < active[-1] - 6
        ):
            continue
        found = message_time.markers(hits, 36, 280, live=live, now=now)
        if (
            len(found) == 1
            and found[0][1]
            and abs(found[0][0] - (stop - start + 4)) <= 6
        ):
            labels = [(y, t) for y, t in labels if t or abs(y - stop) > 5]
            labels.append((int(stop), found[0][1]))
    return sorted(labels, key=lambda pair: pair[0])


def extras(image, times=None, *, live=True):
    # Remove recognized bubbles before reading cards, captions and system text.
    masked = image.copy()
    for y, x, w, h, _ in boxes(image):
        masked[y : y + h, x : x + w] = 249
    text = ocr(cv2.resize(masked[:, 52:-50], None, fx=2, fy=2))
    if times is not None:
        times.extend(read_times(masked[:,52:-50],text,live))
    return [
        (t.strip(), c)
        for t, x, y, w, h, c in sorted(text, key=lambda row: row[2])
        if len(t.strip()) >= 2
        and c >= 0.3
        and y > 0.005
        and y + h < 0.995
        and not re.fullmatch(r"[\d\s:./年月日-]+", t.strip())
    ]


# Bound once by each passive worker, after acquiring its global lock.
capture_root = ROOT


def select_archive():
    from archive_tools.profiles import capture

    global capture_root
    capture_root = capture(ROOT)
    return capture_root


def store(
    title_text,
    rows,
    other,
    root=None,
    members=None,
    marker=None,
    prints=(),
    contact=None,
    stable_prefix=0,
):
    root = root or capture_root
    if members is not None or title_text.startswith("群聊·"):
        contact = None
    with closing(sqlite3.connect(root / "conversations.sqlite")) as index, index:
        prepare_index(index)
        digest, reason, hints = identity.resolve(
            index, root, title_text, rows, other, members, prints, contact, marker
        )
        previous = index.execute(
            "SELECT title FROM conversations WHERE id=?", (digest,)
        ).fetchone()
        display = title_text
        if (
            members
            and previous
            and (
                reason in (None, group_ocr.VERIFIED)
                or group_ocr.title_key(previous[0]) == group_ocr.title_key(title_text)
            )
        ):
            display = previous[0]
    archive = Archive(root / ("watch-" + digest))
    try:
        if rows:
            archive.add(rows, group=members is not None, stable_prefix=stable_prefix)
        with archive.db:
            archive.db.execute(
                "CREATE TABLE IF NOT EXISTS visible_text(body TEXT PRIMARY KEY,confidence REAL)"
            )
            archive.db.executemany(
                "INSERT OR IGNORE INTO visible_text VALUES(?,?)", other
            )
            count = archive.db.execute("SELECT count(*) FROM visible_text").fetchone()[
                0
            ]
        stats = archive.stats()
        with closing(sqlite3.connect(root / "conversations.sqlite")) as db, db:
            if contact:
                db.execute(
                    """INSERT INTO contact_ids VALUES(?,?,?)
                    ON CONFLICT(id) DO UPDATE SET verified_at=excluded.verified_at
                    WHERE contact_ids.token=excluded.token""",
                    (digest, contact, int(time.time())),
                )
            identity.record(db, digest, title_text, reason, hints, prints)
            group_info(db, digest, members, marker)
            db.execute(
                "INSERT OR REPLACE INTO conversations VALUES (?,?,?,?,?,?,?)",
                (digest, display, *stats, count, int(time.time())),
            )
            if members:
                key = identity.reconcile(db, root, digest, other)
                if key != digest:
                    result = db.execute(
                        "SELECT segments,total,mine,extra FROM conversations WHERE id=?",
                        (key,),
                    ).fetchone()
                    return result[:3], result[3]
        return stats, count
    finally:
        archive.db.close()


class Cadence:
    """Brief fast polling after a change, bounded backoff for idle windows."""

    def __init__(self):
        self.fast_until = 0

    def delay(self, changed, now):
        if changed:
            self.fast_until = now + 4
        return 0.45 if now < self.fast_until else 1.5


class Observer:
    def __init__(self, writable=None):
        self.writable = writable
        self.key = None
        self.pages = Pages()
        self.last = None

    def sample(self, wid, frame, contact=None, *, verification=None):
        name, start, members, marker = title(frame)
        image = viewport(frame, start)
        key = (wid, name, start, image.shape, members, marker, contact)
        if self.key != key:
            self.pages = Pages()
            self.last = None
            self.key = key
        if self.last is not None and np.array_equal(self.last, image):
            return
        # Check the header again before processing a possible chat transition.
        second_id, second = verification if verification is not None else capture()
        if second_id != wid or title(second) != (name, start, members, marker):
            raise ValueError("conversation changed")
        second_image = viewport(second, start)
        if (
            image.shape != second_image.shape
            or np.mean(cv2.absdiff(image, second_image) > 12) > 0.005
        ):
            raise ValueError("still scrolling")
        if self.writable and not self.writable():
            raise ValueError("session changed")
        # Short-lived recommendation only. A title alone cannot authorize a merge.
        try:
            temp = capture_root / "last-group.tmp"
            temp.write_text(json.dumps([name if members else "", time.time()]))
            temp.replace(capture_root / "last-group.json")
        except OSError:
            pass
        if self.save_page(name, members, marker, image, contact):
            self.last = image
            return True
        return False

    def save_page(self, name, members, marker, image, contact=None, *, live=True):
        times = []
        other = extras(image, times, live=live)
        if dialog_visible(other):
            # Prevent the overlay from being stitched onto a later clean frame.
            self.pages = Pages()
            self.last = None
            print("skipped modal", flush=True)
            return False
        rows = self.pages.read(image, group=members is not None, times=times)
        if rows is not None and (rows or other):
            if self.writable and not self.writable():
                raise ValueError("session changed")
            stats, count = store(
                name,
                rows,
                other,
                members=members,
                marker=marker,
                prints=identity.fingerprints(image),
                stable_prefix=self.pages.stable_prefix,
                contact=contact,
            )
            print("segments,total,me", stats, "extra", count, flush=True)
            return True
        return False


def import_png(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    if (
        int.from_bytes(data[16:20], "big") * int.from_bytes(data[20:24], "big")
        > 32000000
    ):
        return False
    frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        return False
    h, w = frame.shape[:2]
    for scale in (1, 2):
        if w < 800 * scale or h < 500 * scale:
            continue
        view = (
            frame
            if scale == 1
            else cv2.resize(frame, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
        )
        try:
            name, start, members, marker = title(view)
            image = viewport(view, start)
        except ValueError:
            continue
        return Observer().save_page(name, members, marker, image, live=False)
    return False


def import_next(folder, seen):
    # Import at most one stable, explicitly supplied screenshot per tick.
    for path in sorted(folder.glob("*.png")):
        if path.is_symlink() or not path.is_file():
            continue
        stat = path.stat()
        key = (path, stat.st_mtime_ns, stat.st_size)
        if key in seen or time.time() - stat.st_mtime < 2:
            continue
        if stat.st_size > 32 * 1024 * 1024:
            seen.add(key)
            print("截图超过 32 MB，已跳过", flush=True)
            continue
        data = path.read_bytes()
        if stat.st_mtime_ns != path.stat().st_mtime_ns or len(data) != stat.st_size:
            continue
        receipt = folder / ("." + hashlib.sha256(data).hexdigest() + ".done")
        if not receipt.exists():
            if import_png(data):
                receipt.touch(mode=0o600)
                print("截图已导入", flush=True)
            else:
                print("未识别到完整微信聊天页，未导入", flush=True)
        seen.add(key)
        break


def run(args):
    import fcntl

    if args.names:
        with sqlite3.connect(ROOT / "conversations.sqlite") as db:
            prepare_index(db)
            identity.show(db)
        return
    if args.groups:
        with sqlite3.connect(ROOT / "conversations.sqlite") as db:
            show_groups(db)
        return
    stop = ROOT / "passive.stop"
    if args.stop:
        stop.touch()
        return
    lock = (ROOT / "passive.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("被动采集已运行") from None
    if args.confirm or args.separate:
        with sqlite3.connect(ROOT / "conversations.sqlite") as db:
            prepare_index(db)
            identity.decide(db, ROOT, args.confirm or args.separate, bool(args.confirm))
        return
    select_archive()
    stop.unlink(missing_ok=True)
    end = time.monotonic() + args.hours * 3600

    def writable():
        return (
            not stop.exists()
            and time.monotonic() < end
            and allowed("session")
            and (args.once or allowed("visible"))
        )

    cadence = Cadence()
    retry_at = 0
    observer = Observer(writable)
    fingerprint = None
    next_idle = 0
    blank = False
    inbox = capture_root / "inbox" if getattr(args, "inbox", False) else None
    seen = set()
    if inbox:
        inbox.mkdir(mode=0o700, exist_ok=True)
    print(
        "passive started", args.hours, "idle backfill", args.idle_backfill, flush=True
    )
    while not stop.exists() and time.monotonic() < end:
        changed = False
        if inbox:
            try:
                import_next(inbox, seen)
            except (
                OSError,
                subprocess.SubprocessError,
                ValueError,
                cv2.error,
            ) as error:
                print("截图导入失败", type(error).__name__, flush=True)
        try:
            if (
                args.idle_backfill
                and not args.once
                and time.monotonic() >= next_idle
                and allowed("unattended")
                and allowed("idle")
            ):
                print("idle sweep started", flush=True)
                try:
                    idle.Sweep(
                        stop, end, contact_cards=getattr(args, "contact_cards", False)
                    ).run()
                    delay = 1800
                except (
                    idle.Paused,
                    SystemExit,
                    subprocess.SubprocessError,
                    ValueError,
                    cv2.error,
                ) as error:
                    print(
                        "idle paused",
                        str(error)
                        if isinstance(error, (idle.Paused, SystemExit, ValueError))
                        else type(error).__name__,
                        flush=True,
                    )
                    delay = 10 if not allowed("unattended") else 120
                next_idle = time.monotonic() + delay
                observer = Observer(writable)
                fingerprint = None
                continue
            if args.once or (allowed("visible") and allowed("session")):
                wid, frame = capture()
                if blank:
                    print("微信窗口画面已恢复，重新识别会话", flush=True)
                    blank = False
                current = (wid, hashlib.sha256(frame.tobytes()).digest())
                changed = current != fingerprint
                if changed or time.monotonic() >= retry_at:
                    accepted = observer.sample(wid, frame)
                    fingerprint = current
                    retry_at = (
                        time.monotonic() + 10 if accepted is False else float("inf")
                    )
                    if accepted is False:
                        observer = Observer(writable)
            else:
                observer = Observer(writable)
                fingerprint = None
        except (
            SystemExit,
            subprocess.SubprocessError,
            ValueError,
            cv2.error,
            sqlite3.Error,
        ) as error:
            if isinstance(error, BlankFrame) and not blank:
                print(error, "跳过本帧，等待画面恢复", flush=True)
                blank = True
            observer = Observer(writable)
            fingerprint = None
            if args.once:
                raise
        if args.once:
            break
        time.sleep(cadence.delay(changed, time.monotonic()))
    print("passive stopped", flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--hours", type=int, choices=range(1, 25), default=24, metavar="1..24"
    )
    decision = parser.add_mutually_exclusive_group()
    decision.add_argument("--confirm", type=int)
    decision.add_argument("--separate", type=int)
    parser.add_argument("--names", action="store_true")
    parser.add_argument("--groups", action="store_true")
    parser.add_argument("--stop", action="store_true")
    parser.add_argument(
        "--contact-cards", action="store_true", help="空闲补采时点击头像识别微信号"
    )
    parser.add_argument("--idle-backfill", action="store_true")
    parser.add_argument(
        "--inbox",
        action="store_true",
        help="导入 output/wechat/inbox 下的微信主窗口 PNG",
    )
    parser.add_argument("--once", action="store_true")
    run(parser.parse_args())
