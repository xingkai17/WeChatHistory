"""Local import receipts, optimistic rollback and scoped identity review."""

import json
import re
import sqlite3
import time
import zlib
from contextlib import closing

from archive_tools import imports


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def signature(rows, files):
    return imports.sha(encode([rows, sorted((n, imports.sha(b)) for n, b in files)]))


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS receipts(
      batch TEXT PRIMARY KEY, signature TEXT, reason TEXT, original BLOB, after_hash TEXT, people TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS signature_idx ON receipts(signature)")


def previous(db, digest, sig):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='imports'").fetchone():
        return None
    prior = db.execute("SELECT chat FROM imports WHERE hash=?", (digest,)).fetchone()
    if (
        prior
        or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='receipts'"
        ).fetchone()
    ):
        return prior
    return db.execute(
        "SELECT chat FROM imports JOIN receipts ON hash=batch WHERE signature=?", (sig,)
    ).fetchone()


def state(db, key):
    return [
        db.execute("SELECT * FROM conversations WHERE id=?", (key,)).fetchone(),
        db.execute("SELECT * FROM history.messages ORDER BY segment,seq").fetchall(),
    ]


def receipt(db, key, digest, sig, before, reason, people):
    # Retain only the changed rows and the original conversation counters.
    after = state(db, key)
    current = {r[:2]: r for r in after[1]}
    delta = [row for row in before[1] if current.get(row[:2]) != row]
    limit = max((r[0] for r in before[1]), default=0)
    db.execute(
        "INSERT INTO receipts VALUES(?,?,?,?,?,?)",
        (
            digest,
            sig,
            reason,
            zlib.compress(encode([before[0], limit, delta])),
            imports.sha(encode(after)),
            json.dumps(sorted({imports.sha(n.casefold().encode()) for n in people})),
        ),
    )


def attach(root, db, key):
    if not re.fullmatch("[a-f0-9]{16}(?:[a-f0-9]{16})?", key):
        raise ValueError
    file = root / ("watch-" + key) / "history.sqlite"
    if not file.is_file() or file.is_symlink() or file.parent.is_symlink():
        raise ValueError
    db.execute("ATTACH DATABASE ? AS history", (str(file),))


def undo(root, batch):
    with closing(sqlite3.connect(root / "conversations.sqlite")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        key, backup, expected = db.execute(
            """SELECT chat,original,after_hash FROM receipts JOIN imports ON hash=batch WHERE batch=?
        AND imports.rowid=(SELECT max(i.rowid) FROM imports i WHERE i.chat=imports.chat)""",
            (batch,),
        ).fetchone() or (None, None, None)
        if not key:
            raise ValueError
        attach(root, db, key)
        if imports.sha(encode(state(db, key))) != expected:
            raise ValueError
        meta, limit, delta = json.loads(zlib.decompress(backup))
        db.execute("DELETE FROM history.messages WHERE segment>?", (limit,))
        for row in delta:
            db.execute(
                "INSERT OR REPLACE INTO history.messages VALUES("
                + ",".join("?" * len(row))
                + ")",
                row,
            )
        db.execute("DELETE FROM conversations WHERE id=?", (key,))
        if meta:
            db.execute("INSERT INTO conversations VALUES(?,?,?,?,?,?,?)", meta)
        db.execute("DELETE FROM receipts WHERE batch=?", (batch,))
        db.execute("DELETE FROM assets WHERE batch=?", (batch,))
        db.execute("DELETE FROM imports WHERE hash=?", (batch,))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='documents'").fetchone():
            db.execute(
                "DELETE FROM documents WHERE digest NOT IN (SELECT digest FROM assets)"
            )
        return {"ok": True}


def correct(root, p):
    from archive_tools.automatic import config

    key = p["scope"]
    settings = config(root)["aliases"]
    names = {s.casefold() for s in settings.get(key, settings.get("", []))}
    if not names:
        raise ValueError
    with closing(sqlite3.connect(root / "conversations.sqlite")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            "SELECT 1 FROM conversations WHERE id=? AND title LIKE '群聊·%'", (key,)
        ).fetchone():
            raise ValueError
        attach(root, db, key)
        rows = db.execute(
            "SELECT rowid,nickname,avatar_key FROM history.messages WHERE sender='other'"
        ).fetchall()
        avatars = {a for _, n, a in rows if a and n and n.casefold() in names}
        conflicts = {a for _, n, a in rows if a and n and n.casefold() not in names}
        by_name = {}
        for _, n, a in rows:
            if a and n and n.casefold() in names:
                by_name.setdefault(n.casefold(), set()).add(a)
        ambiguous = {n for n, keys in by_name.items() if len(keys) > 1}
        for n in ambiguous:
            conflicts.update(by_name[n])
        safe = avatars - conflicts
        hits = [
            (i,)
            for i, n, a in rows
            if (n and n.casefold() in names - ambiguous and a not in conflicts)
            or (not n and a in safe)
        ]
        token = imports.sha(encode([state(db, key), sorted(names)]))
        if p.get("token"):
            if token != p["token"]:
                raise ValueError
            db.executemany(
                "UPDATE history.messages SET sender='me',nickname=NULL WHERE rowid=?",
                hits,
            )
            db.execute(
                "UPDATE conversations SET mine=(SELECT count(*) FROM history.messages WHERE sender='me'),updated=? WHERE id=?",
                (int(time.time()), key),
            )
        return {
            "token": token,
            "count": len(hits),
            "avatars": len(safe),
            "conflicts": len(avatars & conflicts),
        }


def hint(root, stamp):
    try:
        title, at = json.loads((root / "last-group.json").read_text())
        if 0 <= stamp - at <= 45 and title.startswith("群聊·"):
            return title
    except (ValueError, OSError, TypeError, AttributeError):
        pass
    return ""
