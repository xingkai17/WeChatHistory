"""Explicit local imports. Never extract archive paths or launch attachments."""

import hashlib
import io
import re
import sqlite3
import stat
import time
import uuid
import zipfile
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import PurePosixPath

EMPTY_BODY = "[未导出正文]"
LIMIT = 64 * 1024 * 1024
HEADER = re.compile(
    r"^·([^\n]{1,160})\n(\d{4})年(\d{1,2})月(\d{1,2})日 (\d\d):(\d\d)(?::(\d\d))?\n",
    re.MULTILINE,
)
PLAIN = re.compile(
    r"^([^\n]{1,160}?)\s+(\d{4})[-/](\d{1,2})[-/](\d{1,2}) (\d\d):(\d\d)(?::(\d\d))?\n",
    re.MULTILINE,
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def parse(raw):
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").strip() + "\n"
    heads = list((HEADER if HEADER.match(text) else PLAIN).finditer(text))
    if not heads or heads[0].start() or len(heads) > 20000:
        raise ValueError
    rows = []
    for i, m in enumerate(heads):
        speaker = m[1].strip()
        at = int(datetime(*[int(x or 0) for x in m.groups()[1:]]).timestamp())
        body = text[
            m.end() : heads[i + 1].start() if i + 1 < len(heads) else None
        ].strip()
        if not speaker or len(body) > 60000 or "\0" in body:
            raise ValueError
        rows.append((speaker, at, body or EMPTY_BODY))
    return rows


def unpack(raw):
    if not raw or len(raw) > LIMIT:
        raise ValueError
    if not raw.startswith(b"PK"):
        return parse(raw), []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        entries = z.infolist()
        if len(entries) > 1000 or sum(e.file_size for e in entries) > LIMIT * 2:
            raise ValueError
        files = []
        for e in entries:
            p = PurePosixPath(e.filename.replace("\\", "/"))
            if (
                p.is_absolute()
                or ".." in p.parts
                or e.flag_bits & 1
                or stat.S_ISLNK(e.external_attr >> 16)
            ):
                raise ValueError
            if not e.is_dir() and "__MACOSX" not in p.parts:
                files.append((p.name, e))
        txt = [e for name, e in files if name == "聊天记录.txt"] or [
            e for name, e in files if name.lower().endswith(".txt")
        ]
        if len(txt) != 1 or txt[0].file_size > 8 * 1024 * 1024:
            raise ValueError
        return parse(z.read(txt[0])), [
            (name[:200], z.read(e)) for name, e in files if e != txt[0]
        ]


def preview(raw):
    return describe(raw, *unpack(raw))


def describe(raw, rows, files):
    return {
        "hash": sha(raw),
        "count": len(rows),
        "people": list(dict.fromkeys(r[0] for r in rows)),
        "first": rows[0],
        "last": rows[-1],
        "files": [name for name, _ in files],
    }


def normal(text):
    return re.sub(r"\s+", "", text).casefold()


def aligned_ocr(old, rows):
    """Align complete OCR runs anchored by an exact displayed minute.

    OCR often omits attachment bubbles and reads contact remarks instead of
    exported nicknames. Never relax sender direction or explicit timestamps.
    """
    from itertools import groupby
    from unicodedata import normalize

    text_indices = [
        i for i, r in enumerate(rows) if not r[1].startswith(("[图片] ", "[文件] "))
    ]
    positions = defaultdict(list)
    for pos, i in enumerate(text_indices):
        sender, body, _, at = rows[i]
        if body != EMPTY_BODY and len(normal(body)) >= 6:
            positions[sender, normal(body), at // 60].append(pos)
    for _, items in groupby(range(len(old)), lambda j: old[j][0]):
        group = list(items)
        if len(group) < 2 or any(old[j][6] == "import" for j in group):
            continue
        shifts = set()
        for k, j in enumerate(group):
            _, _, sender, body, _, at, source = old[j]
            if source != "wechat" or not at:
                continue
            hits = positions.get((sender, normal(body), at // 60), [])
            if len(hits) == 1:
                shifts.add(hits[0] - k)
        if len(shifts) != 1:
            continue
        shift = shifts.pop()
        pairs = []
        exact = set()
        uncertain = []
        for k, j in enumerate(group):
            if not 0 <= shift + k < len(text_indices):
                continue
            i = text_indices[shift + k]
            _, _, sender, body, _, at, source = old[j]
            if sender != rows[i][0] or (
                at and source == "wechat" and at // 60 != rows[i][3] // 60
            ):
                break
            a, b = normal(body), normal(rows[i][1])
            if a == b:
                if body != EMPTY_BODY:
                    exact.add(a)
            else:
                # A single missed OCR glyph between otherwise exact neighbors.
                short = normalize("NFKC", a)
                long = normalize("NFKC", b)
                if (
                    not 4 <= len(short) <= 80
                    or len(long) != len(short) + 1
                    or not any(
                        long[:n] + long[n + 1 :] == short for n in range(len(long))
                    )
                ):
                    break
                uncertain.append(k)
            pairs.append((i, j))
        else:
            if len(exact) < 2 or sum(map(len, exact)) < 12:
                continue
            if uncertain and (
                len(uncertain) > 1
                or len(exact) < 4
                or group[uncertain[0]] in (pairs[0][1], pairs[-1][1])
            ):
                continue
            yield pairs


def reconcile(db, rows):
    # Preserve multiplicity within a batch. Ambiguous untimed messages need
    # three adjacent, unique matches before accepting an OCR overlap.
    old = db.execute(
        "SELECT segment,seq,sender,body,nickname,message_at,time_source FROM history.messages ORDER BY segment,seq"
    ).fetchall()

    def key(r):
        return r[0], normal(r[1])

    def compatible(a, b):
        return (not a[2] or not b[2] or a[2].casefold() == b[2].casefold()) and (
            not a[3] or a[4] not in ("wechat", "import") or a[3] // 60 == b[3] // 60
        )

    exact = defaultdict(list)
    for j, r in enumerate(old):
        if r[5]:
            exact[key(r[2:]), r[5] // 60].append(j)
    matches = {}
    used = set()
    aligned = {}
    for pairs in aligned_ocr(old, rows):
        target = tuple(i for i, _ in pairs)
        source = tuple(j for _, j in pairs)
        if target in aligned:
            prior = aligned[target]
            # Remove only identical, fully aligned repeated OCR fragments.
            if (
                len(source) >= 3
                and all(
                    old[a][2:4] == old[b][2:4] and old[a][5:] == old[b][5:]
                    for a, b in zip(source, prior)
                )
                and len(source) == sum(r[0] == old[source[0]][0] for r in old)
            ):
                db.execute(
                    "CREATE TABLE IF NOT EXISTS history.ocr_duplicates AS SELECT * FROM history.messages WHERE 0"
                )
                db.execute(
                    "INSERT INTO history.ocr_duplicates SELECT * FROM history.messages WHERE segment=?",
                    (old[source[0]][0],),
                )
                db.execute(
                    "DELETE FROM history.messages WHERE segment=?", (old[source[0]][0],)
                )
                used.update(source)
        elif not any(i in matches for i in target):
            aligned[target] = source
            matches.update(pairs)
            used.update(source)
    for i, r in enumerate(rows):
        if i in matches:
            continue
        indices = exact[key(r), r[3] // 60]
        if len(indices) > 500:
            continue
        for j in indices:
            if j not in used and compatible(old[j][2:], r):
                matches[i] = j
                used.add(j)
                break

    def triples(values):
        keys = list(map(key, values))
        return list(zip(keys, keys[1:], keys[2:]))

    anchors = defaultdict(list)
    for j, t in enumerate(triples([r[2:] for r in old])):
        if old[j][0] == old[j + 2][0]:
            anchors[t].append(j)
    new = triples(rows)
    counts = Counter(new)
    for i, t in enumerate(new):
        if (
            counts[t] != 1
            or len(anchors[t]) != 1
            or len(set(t)) < 2
            or any(body == EMPTY_BODY for _, body in t)
        ):
            continue
        j = anchors[t][0]
        if all(
            compatible(old[j + k][2:], rows[i + k])
            and (
                matches.get(i + k) == j + k
                or (i + k not in matches and j + k not in used)
            )
            for k in range(3)
        ):
            for k in range(3):
                matches[i + k] = j + k
                used.add(j + k)
    segment = max((r[0] for r in old), default=0)
    seq = 0
    now = int(time.time())
    for i, (sender, body, nick, at) in enumerate(rows):
        if i in matches:
            r = old[matches[i]]
            db.execute(
                """UPDATE history.messages SET body=?,nickname=?,
            message_at=?,time_source='import' WHERE segment=? AND seq=? AND time_source!='import'""",
                (body, nick, at, *r[:2]),
            )
            seq = 0
        else:
            if not seq:
                segment += 1
            seq += 1
            db.execute(
                """INSERT INTO history.messages(segment,seq,sender,body,confidence,nickname,message_at,time_source,captured_at)
            VALUES(?,?,?,?,1,?,?,'import',?)""",
                (segment, seq, sender, body, nick, at, now),
            )
    return len(matches)


def save(root, raw, params):
    from collector.passive import prepare_index
    from collector.watch import Archive

    rows, files = unpack(raw)
    from archive_tools import review

    sig = review.signature(rows, files)
    digest = sha(raw)
    if params["hash"] != digest:
        raise ValueError
    title = params["title"].strip()
    if not 1 <= len(title) <= 150 or "\n" in title:
        raise ValueError
    if (
        not params.get("target")
        and params.get("group")
        and not title.startswith("群聊·")
    ):
        title = "群聊·" + title
    target = params.get("target")
    if target and not re.fullmatch("[a-f0-9]{16}(?:[a-f0-9]{16})?", target):
        raise ValueError
    from archive_tools.automatic import config

    if "me" in params:
        mine = {params["me"].casefold()} if params["me"] else set()
    else:
        aliases = config(root)["aliases"]
        mine = {n.casefold() for n in aliases.get(target, aliases.get("", []))}
    if params.get("me") and not mine.intersection(w.casefold() for w, _, _ in rows):
        raise ValueError
    with closing(sqlite3.connect(root / "conversations.sqlite", timeout=8)) as db, db:
        prepare_index(db)
        db.execute(
            """CREATE TABLE IF NOT EXISTS imports(hash TEXT PRIMARY KEY,chat TEXT,updated INTEGER,total INTEGER,matched INTEGER)"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS assets(batch TEXT,position INTEGER,name TEXT,digest TEXT,PRIMARY KEY(batch,position))"""
        )
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        review.prepare(db)
        prior = review.previous(db, digest, sig)
        if prior:
            return {"id": prior[0], "duplicate": True, "added": 0}
        if target:
            existing = db.execute(
                "SELECT title FROM conversations WHERE id=?", (target,)
            ).fetchone()
            if not existing or existing[0] != title:
                raise ValueError
        else:
            target = uuid.uuid4().hex[:16]
        directory = root / ("watch-" + target)
        if directory.is_symlink() or (directory / "history.sqlite").is_symlink():
            raise ValueError
        Archive(directory).db.close()
        db.execute("ATTACH DATABASE ? AS history", (str(directory / "history.sqlite"),))
        db.execute(
            "CREATE TABLE IF NOT EXISTS history.visible_text(body TEXT PRIMARY KEY,confidence REAL)"
        )
        values = [
            (
                "me" if who.casefold() in mine else "other",
                body,
                who
                if who.casefold() not in mine and title.startswith("群聊·")
                else None,
                at,
            )
            for who, at, body in rows
        ]
        before = review.state(db, target)
        matched = reconcile(db, values)
        folder = root / "assets"
        if folder.is_symlink():
            raise ValueError
        folder.mkdir(mode=0o700, exist_ok=True)
        for pos, (name, data) in enumerate(files):
            h = sha(data)
            path = folder / h
            if path.is_symlink():
                raise ValueError
            if not path.exists():
                tmp = folder / uuid.uuid4().hex
                tmp.write_bytes(data)
                tmp.replace(path)
            db.execute("INSERT INTO assets VALUES(?,?,?,?)", (digest, pos, name, h))
        now = int(time.time())
        stats = db.execute(
            """SELECT count(distinct segment),count(*),sum(sender='me'),(SELECT count(*) FROM history.visible_text) FROM history.messages"""
        ).fetchone()
        db.execute(
            "INSERT OR REPLACE INTO conversations VALUES(?,?,?,?,?,?,?)",
            (target, title, *stats, now),
        )
        db.execute(
            "INSERT INTO imports VALUES(?,?,?,?,?)",
            (digest, target, now, len(rows), matched),
        )
        reason = params.get("_reason", "手动确认")
        review.receipt(
            db,
            target,
            digest,
            sig,
            before,
            reason,
            [w for w, _, _ in rows if w.casefold() not in mine]
            if "_reason" not in params
            else [],
        )
        return {"id": target, "added": len(rows) - matched, "matched": matched}


def journal(root):
    with closing(sqlite3.connect(root / "conversations.sqlite")) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='imports'"
        ).fetchone():
            return []
        receipts = (
            dict(db.execute("SELECT batch,reason FROM receipts"))
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='receipts'"
            ).fetchone()
            else {}
        )
        latest = {
            r[0]
            for r in db.execute(
                "SELECT hash FROM imports WHERE rowid IN (SELECT max(rowid) FROM imports GROUP BY chat)"
            )
        }
        return [
            {
                "batch": batch,
                "reason": receipts.get(batch, "历史导入"),
                "undo": batch in receipts and batch in latest,
                "title": title,
                "updated": at,
                "total": n,
                "matched": m,
                "files": [
                    {"name": name, "id": h}
                    for name, h in db.execute(
                        "SELECT name,digest FROM assets WHERE batch=? ORDER BY position",
                        (batch,),
                    )
                ],
            }
            for batch, title, at, n, m in db.execute(
                "SELECT i.hash,c.title,i.updated,i.total,i.matched FROM imports i LEFT JOIN conversations c ON c.id=i.chat ORDER BY i.rowid DESC"
            )
        ]


def asset(root, h):
    if not re.fullmatch("[a-f0-9]{64}", h):
        raise ValueError
    with closing(
        sqlite3.connect((root / "conversations.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as db:
        if not db.execute("SELECT 1 FROM assets WHERE digest=?", (h,)).fetchone():
            raise ValueError
    path = root / "assets" / h
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError
    return path
