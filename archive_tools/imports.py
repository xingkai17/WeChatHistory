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
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").strip()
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
        if not speaker or not body or len(body) > 60000 or "\0" in body:
            raise ValueError
        rows.append((speaker, at, body))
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
    rows, files = unpack(raw)
    return {
        "hash": sha(raw),
        "count": len(rows),
        "people": list(dict.fromkeys(r[0] for r in rows)),
        "first": rows[0],
        "last": rows[-1],
        "files": [name for name, _ in files],
    }


def reconcile(db, rows):
    # Preserve multiplicity within a batch. Ambiguous untimed messages need
    # three adjacent, unique matches before accepting an OCR overlap.
    old = db.execute(
        "SELECT segment,seq,sender,body,nickname,message_at,time_source FROM history.messages ORDER BY segment,seq"
    ).fetchall()

    def key(r):
        return r[0], re.sub(r"\s+", "", r[1]).casefold()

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
    for i, r in enumerate(rows):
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
        if counts[t] != 1 or len(anchors[t]) != 1 or len(set(t)) < 2:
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
                """UPDATE history.messages SET nickname=coalesce(nickname,?),
            message_at=?,time_source='import' WHERE segment=? AND seq=? AND time_source!='import'""",
                (nick, at, *r[:2]),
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
    me = params.get("me", "")
    if me and me not in {r[0] for r in rows}:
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
        prior = db.execute(
            "SELECT chat FROM imports WHERE hash=?", (digest,)
        ).fetchone()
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
                "me" if who == me else "other",
                body,
                who if who != me and title.startswith("群聊·") else None,
                at,
            )
            for who, at, body in rows
        ]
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
        return {"id": target, "added": len(rows) - matched, "matched": matched}


def journal(root):
    with closing(sqlite3.connect(root / "conversations.sqlite")) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='imports'"
        ).fetchone():
            return []
        return [
            {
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
    path = root / "assets" / h
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError
    return path
