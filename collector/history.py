import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time

import cv2
import numpy as np

from collector.member_names import folded
from project_paths import DATA as ROOT

BIN = ROOT / "vision"


fast_fallback = False
retry_vision_at = 0.0


def ocr(im):
    global retry_vision_at
    png = cv2.imencode(".png", im)[1].tobytes()
    if sys.platform == "win32":
        from collector.ocr_fallback import read

        return read(png)
    if not fast_fallback:
        return json.loads(subprocess.check_output([BIN, "ocr"], input=png))
    if time.monotonic() >= retry_vision_at:
        try:
            return json.loads(
                subprocess.check_output([BIN, "ocr"], input=png, timeout=2)
            )
        except (subprocess.SubprocessError, ValueError):
            retry_vision_at = time.monotonic() + 300
    from collector.ocr_fallback import read

    return read(png)


class BlankFrame(SystemExit):
    """No window content available for recognition or navigation."""


def capture():
    for attempt in range(2):
        try:
            return capture_once()
        except subprocess.TimeoutExpired:
            if attempt:
                raise SystemExit("微信截图超时") from None


def capture_once(*, timeout=15):
    p = subprocess.run(
        [BIN, "capture"], check=False, capture_output=True, timeout=timeout
    )
    if p.returncode:
        raise SystemExit(p.stderr.decode()[:180])
    frame = (
        cv2.imdecode(np.frombuffer(p.stdout, np.uint8), cv2.IMREAD_UNCHANGED)
        if p.stdout
        else None
    )
    if frame is None or frame.ndim != 3 or frame.shape[2] not in (3, 4):
        raise BlankFrame("微信截图解码失败")
    if frame.shape[2] == 4:
        if not frame[:, :, 3].any():
            raise BlankFrame("微信窗口截图全透明")
        frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
    if frame.min() == frame.max():
        raise BlankFrame("微信窗口截图为空白")
    return p.stderr.decode(), frame


def panel(im, name):
    header = cv2.resize(im[:52], None, fx=3, fy=3)
    hits = [
        round(x * im.shape[1])
        for t, x, y, w, h, c in ocr(header)
        if t.strip() == name and x * im.shape[1] > 240 and c >= 0.5
    ]
    if len(hits) != 1:
        raise SystemExit("单聊标题不匹配，已停止")
    left = hits[0] - 10
    a = im[:, left:-14]
    if a.shape[1] < 450:
        raise SystemExit("请加宽微信窗口")
    # Locate the top border of the composer, excluding the draft and toolbar.
    rows = np.flatnonzero(
        (np.ptp(a[:, 90:-90, 0], axis=1) <= 2)
        & (a[:, 120, 0] < 247)
        & (a[:, 120, 0] > 180)
    )
    rows = rows[(rows > len(im) * 0.45) & (rows < len(im) - 75)]
    if not len(rows):
        raise SystemExit("无法定位输入框，请使用浅色模式")
    return left, a[54 : rows[-1] - 2].copy()


def boxes(a):
    # Only accept solid bubbles on the expected side, with an adjacent avatar.
    masks = [
        ("me", (85, 180, 80), (185, 255, 185)),
        ("other", (229, 226, 226), (243, 243, 243)),
    ]
    out = []
    for who, lo, hi in masks:
        mask = cv2.inRange(a, lo, hi)
        for contour in cv2.findContours(
            mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )[0]:
            x, y, w, h = cv2.boundingRect(contour)
            margin = a.shape[1] - x - w if who == "me" else x
            if not (
                43 <= margin <= 79 and w >= 28 and h >= 31 and y > 0 and y + h < len(a)
            ):
                continue
            if cv2.contourArea(contour) < w * h * 0.78:
                continue
            avatar = (
                a[y : y + 34, x + w + 10 : x + w + 40]
                if who == "me"
                else a[y : y + 34, x - 40 : x - 10]
            )
            if avatar.std() < 4:
                continue
            out.append((y, x, w, h, who))
    return sorted(out)


def offset(new, old):
    # Match a textured strip, then verify every row shared by both views.
    height = len(old)
    gray = [cv2.cvtColor(v[:, 8:-8], cv2.COLOR_BGR2GRAY) for v in (new, old)]
    cut = height // 4
    strip = gray[1][:cut]
    if strip.std() < 2:
        raise ValueError("重叠区没有足够的特征")
    scores = cv2.matchTemplate(gray[0], strip, cv2.TM_CCOEFF_NORMED).ravel()
    for d in np.flatnonzero(scores > 0.94):
        diff = cv2.absdiff(gray[0][d:], gray[1][: height - d])
        if np.mean(diff > 12) < 0.009:
            return int(d)
    raise ValueError("翻页重叠不足，停止以避免漏页")


def recognize(a, entries):
    # Separate OCR requests keep tall messages from crowding out short ones.
    result = []
    for y, x, w, h, who in entries:
        crop = cv2.cvtColor(a[y : y + h, x : x + w], cv2.COLOR_BGR2GRAY)
        crop = cv2.normalize(crop, None, 0, 255, cv2.NORM_MINMAX)
        image = cv2.copyMakeBorder(crop, 12, 12, 12, 18, cv2.BORDER_CONSTANT, value=255)
        lines = ocr(cv2.resize(image, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC))
        words = sorted(
            (round((top + height / 2) * (h + 24) / 9), left, text, c)
            for text, left, top, _, height, c in lines
            if 0 < top + height / 2 < 1
        )
        if words:
            result.append(
                (
                    who,
                    "".join(t for _, _, t, _ in words),
                    min(c for _, _, _, c in words),
                )
            )
    return result


def message_key(row):
    # Vision alternates between full-width and ASCII mentions. Preserve the text.
    return row[0], row[1].replace("＠", "@")


def merge(previous, fresh, *, confirmed=False, anchor=None):
    if not previous or not fresh:
        return previous or fresh
    # Require an unambiguous ordered overlap. Never deduplicate by text alone.
    old = [
        message_key(row) if anchor is not None else tuple(row[:2]) for row in previous
    ]
    new = [message_key(row) if anchor is not None else tuple(row[:2]) for row in fresh]

    def enrich(shift):
        merged = list(previous)
        aliases = {}
        for i in range(max(0, shift), min(len(old), shift + len(new))):
            a, b = previous[i], fresh[i - shift]
            if len(a) < 5 or len(b) < 5:
                continue
            same_label = a[3] and b[3] and folded(a[3]) == folded(b[3])
            different_keys = a[4] and b[4] and a[4] != b[4]
            # Resizing the same view may flip a few bits. Never relax avatar
            # comparisons without both a matching name and a unique text span.
            if (
                different_keys
                and anchor is not None
                and same_label
                and all(
                    len(k) == 16 and all(c in "0123456789abcdef" for c in k)
                    for k in (a[4], b[4])
                )
            ):
                different_keys = (int(a[4], 16) ^ int(b[4], 16)).bit_count() > 4
                if not different_keys:
                    aliases.setdefault((folded(b[3]), b[4]), set()).add(a[4])
            if (a[3] and b[3] and not same_label) or different_keys:
                raise ValueError("发言人冲突，保留独立片段")
            merged[i] = (*a[:3], a[3] or b[3], a[4] or b[4], *a[5:])
            if len(a) == len(b) == 8:
                # Import timestamps have seconds, the on-screen label only minutes.
                # Preserve import precision, and never equate two distinct imports.
                minute_match = (
                    {a[6], b[6]} == {"import", "wechat"}
                    and a[5]
                    and b[5]
                    and a[5] // 60 == b[5] // 60
                    and len(set(old[max(0, shift) : min(len(old), shift + len(new))]))
                    >= 3
                )
                if (
                    a[5]
                    and b[5]
                    and a[5] != b[5]
                    and "inferred" not in (a[6], b[6])
                    and not minute_match
                ):
                    raise ValueError("微信时间冲突，保留独立片段")
                if b[5] and (
                    not a[5]
                    or (a[6] == "inferred" and b[6] == "wechat")
                    or (minute_match and b[6] == "import")
                ):
                    merged[i] = (*merged[i][:5], b[5], b[6], a[7])

        def align(row):
            if len(row) >= 5 and row[3] and row[4]:
                matches = aliases.get((folded(row[3]), row[4]), set())
                if len(matches) == 1:
                    return (*row[:4], next(iter(matches)), *row[5:])
            return row

        for i, original in enumerate(previous):
            if len(original) >= 5 and not original[4]:
                merged[i] = align(merged[i])
        return (
            [align(r) for r in fresh[: max(0, -shift)]]
            + merged
            + [align(r) for r in fresh[len(previous) - shift :]]
        )

    if old == new:
        if (
            anchor != 0
            and len(set(old)) < 3
            and any(
                len(a) == len(b) >= 5
                and bool(a[3]) != bool(b[3])
                and not (a[4] and a[4] == b[4])
                for a, b in zip(previous, fresh)
            )
        ):
            raise ValueError("短片段无法确认历史发言人")
        return enrich(0)
    candidates = []
    minimum = 2 if confirmed or anchor is not None else 3
    for shift in range(minimum - len(new), len(old) - minimum + 1):
        if anchor is not None and shift != anchor:
            continue
        start = max(0, shift)
        end = min(len(old), shift + len(new))
        common = old[start:end]
        if (
            confirmed
            and len(common) == 2
            and sum(len(t.strip()) for _, t in common) < 20
        ):
            continue
        if len(set(common)) >= minimum and common == new[start - shift : end - shift]:
            candidates.append(shift)
    if len(candidates) != 1:
        raise ValueError("没有唯一的连续重叠，未覆盖断点")
    shift = candidates[0]
    return enrich(shift)


def checkpoint(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)


def allowed(mode):
    status = subprocess.run([BIN, "ready", mode], check=False, timeout=5)
    if status.returncode not in (0, 75):
        raise SystemExit("无法确认微信状态")
    return status.returncode == 0


def collect(name, limit, pages, mode="background", path=None, wait=0):
    previous = json.loads(path.read_text()) if path and path.exists() else []
    deadline = time.monotonic() + wait

    def wait_ready():
        while not allowed(mode):
            if time.monotonic() >= deadline:
                raise SystemExit("已暂停，微信正在使用或电脑未空闲")
            time.sleep(2)

    wait_ready()
    wid, im = capture()
    left, last = panel(im, name)
    history = last
    cache = {}
    data = []
    i = 0
    while i < pages:
        entries = boxes(history)[-limit:]
        todo = [b for b in entries if len(history) - b[0] not in cache]
        for b in todo:
            cache[len(history) - b[0]] = recognize(history, [b])
        fresh = [r for b in entries for r in cache[len(history) - b[0]]]
        if fresh:
            try:
                data = merge(previous, fresh)
            except ValueError:
                # Keep scanning until a new batch overlaps a prior run.
                data = fresh
            else:
                if path:
                    checkpoint(path, data)
        print(f"page={i + 1} text={len(fresh)} aligned={i}", flush=True)
        if len(fresh) >= limit or i + 1 == pages:
            break
        try:
            wait_ready()
            check_id, check_im = capture()
            pos, check = panel(check_im, name)
            if (
                check_id != wid
                or pos != left
                or check.shape != last.shape
                or offset(check, last) != 0
            ):
                raise SystemExit("暂停期间画面已变化")
            action = subprocess.run(
                [BIN, "target", wid, str(min(300, len(last) // 2)), mode],
                check=False,
                timeout=10,
            )
            if action.returncode:
                raise SystemExit("当前操作已暂停")
            time.sleep(0.65)
            current, frame = capture()
            pos, new = panel(frame, name)
            if current != wid or pos != left or new.shape != last.shape:
                raise SystemExit("窗口发生变化")
            d = offset(new, last)
            if not d and mode == "background" and time.monotonic() < deadline:
                mode = "idle"
                print("微信未滚动，切换为空闲模式，仅再试一次", flush=True)
                continue
            if not d:
                print("画面未移动，可能已到顶或微信不响应定向滚动")
                break
        except (SystemExit, subprocess.SubprocessError, ValueError) as exc:
            print(f"停止滚动，仅保存已验证页面：{exc}")
            break
        history = np.vstack((new[:d], history))
        i += 1
        last = new
    if previous and fresh:
        try:
            return merge(previous, fresh)
        except ValueError as exc:
            print(exc, "本次结果单独保存")
    return data


def save(data):
    if not data:
        raise SystemExit("没有识别到文字")
    run = ROOT / str(time.time_ns())
    run.mkdir(mode=0o700)
    with sqlite3.connect(run / "chat.sqlite") as db:
        db.execute(
            "CREATE TABLE messages(seq INTEGER PRIMARY KEY, sender TEXT, body TEXT, confidence REAL)"
        )
        db.executemany(
            "INSERT INTO messages(sender,body,confidence) VALUES (?,?,?)", data
        )
    with (run / "mine.jsonl").open("w") as f:
        for i, (who, t, c) in enumerate(data, 1):
            if who == "me":
                print(
                    json.dumps(
                        {"seq": i, "text": t, "confidence": c}, ensure_ascii=False
                    ),
                    file=f,
                )
    print(run)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument(
        "--limit", type=int, default=100, choices=range(1, 501), metavar="1..500"
    )
    parser.add_argument(
        "--pages", type=int, default=60, choices=range(1, 101), metavar="1..100"
    )
    parser.add_argument("--mode", choices=["background", "idle"], default="background")
    parser.add_argument("--wait", type=int, default=0, help="允许等待的秒数")
    parser.add_argument("--resume", action="store_true", help="接续同一会话历史")
    args = parser.parse_args()
    path = None
    if args.resume:
        key = hashlib.sha256(args.name.encode()).hexdigest()
        path = ROOT / (key + ".json")
    save(collect(args.name, args.limit, args.pages, args.mode, path, args.wait))
