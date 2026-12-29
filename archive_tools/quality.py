"""Review historical overlaps. Only server-recomputed, unchanged spans may be edited."""

import difflib
import hashlib
import sqlite3
import time
from collections import defaultdict
from contextlib import closing

from archive_tools import review
from collector import group_replay
from collector.history import message_key
from collector.overlap import boundary_match, compatible, variant
from collector.watch import Archive

FIELDS = "segment,seq,sender,body,confidence,nickname,avatar_key,message_at,time_source,captured_at"


def digest(data):
    return hashlib.sha256(review.encode(data)).hexdigest()


def read(db):
    return db.execute(
        f"SELECT {FIELDS} FROM history.messages ORDER BY segment,seq"
    ).fetchall()


def fill(a, b):
    # Copy a time only from the corresponding bubble, never its capture time.
    row = list(a)
    if a[0] == "other" and not a[3] and b[3]:
        row[3] = b[3]
        row[4] = a[4] or b[4]
    if not a[5] and b[5] and b[6] == "wechat":
        row[5:7] = [b[5], "inferred"]
    if b[7] and (not a[7] or b[7] < a[7]):
        row[7] = b[7]
    return tuple(row)


def candidates(rows, group):
    groups = defaultdict(list)
    for segment, _, *m in rows:
        groups[segment].append(tuple(m))
    keys = {s: list(map(message_key, seq)) for s, seq in groups.items()}
    # Only compare segments sharing at least two distinct message keys.
    by_message = defaultdict(set)
    for segment, sequence in keys.items():
        for key in sequence:
            by_message[key].add(segment)
    for left in groups:
        counts = defaultdict(int)
        for key in set(keys[left]):
            for right in by_message[key]:
                if right > left:
                    counts[right] += 1
        for right in sorted(counts):
            if counts[right] == 1:
                a, b = groups[left], groups[right]
                if boundary_match(a, b, group=group):
                    i, j = len(a) - 1, 0
                elif boundary_match(b, a, group=group):
                    i, j = 0, len(b) - 1
                else:
                    continue
                yield (left, right, i, j, 1), [(a[i], b[j])], "", False
            if counts[right] >= 2:
                yield from compare(groups, keys, left, right, group)


def compare(groups, keys, left, right, group):
    a, b = groups[left], groups[right]
    blocks = difflib.SequenceMatcher(
        None, keys[left], keys[right], autojunk=False
    ).get_matching_blocks()
    pos = 0
    while pos < len(blocks) - 1:
        i, j, n = blocks[pos]
        pos += 1
        x, y, length = blocks[pos]
        fuzzy = False
        if length and x == i + n + 1 and y == j + n + 1 and variant(a[i + n], b[j + n]):
            n += 1 + length
            pos += 1
            fuzzy = True
        span = keys[left][i : i + n]
        short = n == 2 and sum(len(t) for _, t in span) < 20
        if n < 2 or len(set(span)) < 2:
            continue
        pairs = list(zip(a[i : i + n], b[j : j + n]))
        if not all(compatible(l, r) for l, r in pairs):
            continue
        if short:
            # Short replies may genuinely recur. Only surface an exact view
            # repeated at the tail, never offer an automatic or manual merge.
            if (
                not group
                and not fuzzy
                and len(b) == 2
                and i + n == len(a)
                and {x[0] for x, _ in pairs} == {"me", "other"}
                and all(
                    x[:2] == y[:2] and "import" not in (x[6], y[6]) for x, y in pairs
                )
                and a[-1][7]
                and b[-1][7]
                and abs(a[-1][7] - b[-1][7]) <= 1800
            ):
                yield (
                    (left, right, i, j, n),
                    pairs,
                    "短句尾部重复，可能是再次发送，仅供核对",
                    False,
                )
            continue
        reason = ""
        if any(m[6] == "import" for m in a + b):
            reason = "含导入记录，保留导入凭据"
        elif group and any(
            l[0] == "other" and not (l[3] or r[3] or (l[4] and l[4] == r[4]))
            for l, r in pairs
        ):
            reason = "群成员身份依据不足"
        elif any(
            sum(
                seq[k : k + n] == seq[start : start + n]
                for k in range(len(seq) - n + 1)
            )
            != 1
            for seq, start in ((keys[left], i), (keys[right], j))
        ):
            reason = "同一片段内有多个匹配位置"
        elif fuzzy and (n < 4 or len(set(span)) < 3):
            reason = "字形差异缺少足够上下文"
        yield (left, right, i, j, n), pairs, reason, fuzzy


def inspect(root):
    result = {"items": [], "failed": 0, "undo": [], "removed": 0, "scanned": 0}
    with closing(
        sqlite3.connect((root / "conversations.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as index:
        titles = dict(index.execute("SELECT id,title FROM conversations"))
        if index.execute("SELECT 1 FROM sqlite_master WHERE name='repairs'").fetchone():
            for key, number, stamp, receipt in index.execute(
                "SELECT chat,sum(removed),max(stamp),max(id) FROM repairs GROUP BY chat"
            ):
                result["undo"].append(
                    {
                        "key": key,
                        "title": titles.get(key, "原会话"),
                        "stamp": stamp,
                        "receipt": receipt,
                    }
                )
                result["removed"] += number
    for key, title in titles.items():
        try:
            with closing(sqlite3.connect(":memory:")) as db:
                review.attach(root, db, key)
                db.execute("PRAGMA query_only=ON")
                rows = read(db)
        except (ValueError, sqlite3.Error):
            result["failed"] += 1
            continue
        result["scanned"] += 1
        version = digest([title, rows])
        for span, pairs, reason, fuzzy in candidates(rows, title.startswith("群聊·")):

            def describe(m):
                return {
                    "who": "我" if m[0] == "me" else m[3] or "对方",
                    "text": m[1],
                    "time": m[5],
                    "source": m[6],
                    "captured": m[7],
                }

            result["items"].append(
                {
                    "key": key,
                    "title": title,
                    "version": version,
                    "span": list(span),
                    "reason": reason,
                    "fuzzy": fuzzy,
                    "unknown": any(not l[7] or not r[7] for l, r in pairs),
                    "times": sum(
                        bool(not l[5] and r[5] and r[6] == "wechat") for l, r in pairs
                    ),
                    "names": sum(bool(not l[3] and r[3]) for l, r in pairs),
                    "pairs": [[describe(l), describe(r)] for l, r in pairs],
                }
            )
    result["overlaps"] = linked(result["items"])
    return result


def linked(items):
    # Message identities are local to one snapshot. Link either side of any
    # shared span, but count only distinct right-side rows for review.
    owners = defaultdict(set)
    targets = defaultdict(int)
    for index, item in enumerate(items):
        item["timed"] = any(
            a["time"]
            and a["time"] == b["time"]
            and a["source"] == b["source"] == "wechat"
            for a, b in item["pairs"]
        )
        item["related"] = 0
        if item["reason"]:
            continue
        a, b, i, j, n = item["span"]
        for k in range(n):
            owners[item["key"], a, i + k].add(index)
            owners[item["key"], b, j + k].add(index)
            targets[item["key"], b, j + k] += 1
    adjacent = defaultdict(set)
    for group in owners.values():
        for index in group:
            adjacent[index].update(group)
    for idx, group in adjacent.items():
        items[idx]["related"] = len(group) - 1
    return {
        "distinct": len(targets),
        "shared": sum(v > 1 for v in targets.values()),
        "unverified": sum(not item["timed"] and not item["reason"] for item in items),
    }


def repair(root, p):
    key = p["key"]
    with closing(sqlite3.connect(root / "conversations.sqlite", timeout=3)) as db, db:
        review.attach(root, db, key)
        db.execute("BEGIN IMMEDIATE")
        record = db.execute(
            "SELECT title FROM conversations WHERE id=?", (key,)
        ).fetchone()
        if not record:
            raise ValueError
        title = record[0]
        db.execute("""CREATE TABLE IF NOT EXISTS repairs(
          id INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, stamp INTEGER, removed INTEGER,
          original TEXT, expected TEXT)""")
        rows = read(db)
        if p["op"] == "undoRepair":
            rec = db.execute(
                "SELECT id,original,expected FROM repairs WHERE chat=? ORDER BY id DESC LIMIT 1",
                (key,),
            ).fetchone()
            if not rec or rec[2] != digest([title, rows]) or p["receipt"] != rec[0]:
                raise ValueError
            import json

            restored = json.loads(rec[1])
            db.execute("DELETE FROM history.messages")
            db.executemany(
                f"INSERT INTO history.messages({FIELDS}) VALUES(?,?,?,?,?,?,?,?,?,?)",
                restored,
            )
            db.execute("DELETE FROM repairs WHERE id=?", (rec[0],))
        else:
            if p["version"] != digest([title, rows]):
                raise ValueError
            if p["op"] == "reconcile_group":
                if not title.startswith("群聊·"):
                    raise ValueError
                groups = defaultdict(list)
                for segment, _, *msg in rows:
                    groups[segment].append(tuple(msg))
                changes = group_replay.plan(groups)
                removed = sum(len(groups[k]) - len(v) for k, v in changes.items())
                if not removed or removed != p["expected_removed"]:
                    raise ValueError
                group_replay.replace_segments(db, changes, attached=True)
            else:
                removed = _repair_span(db, rows, title, p)
            after = read(db)
            if after == rows or len(after) != len(rows) - removed:
                raise ValueError
            db.execute(
                "INSERT INTO repairs(chat,stamp,removed,original,expected) VALUES(?,?,?,?,?)",
                (
                    key,
                    int(time.time()),
                    removed,
                    review.encode(rows).decode(),
                    digest([title, after]),
                ),
            )
        db.execute(
            """UPDATE conversations SET (segments,total,mine)=(SELECT count(distinct segment),count(*),
         count(case when sender='me' then 1 end) FROM history.messages) WHERE id=?""",
            (key,),
        )
    archive = Archive(root / ("watch-" + key))
    try:
        archive.export()
    finally:
        archive.db.close()
    return {"ok": True}


def _repair_span(db, rows, title, p):
    match = next(
        (
            c
            for c in candidates(rows, title.startswith("群聊·"))
            if list(c[0]) == p["span"]
        ),
        None,
    )
    if not match or match[2]:
        raise ValueError
    (left, right, i, j, n), pairs, _, _ = match
    a = [r for r in rows if r[0] == left]
    b = [r for r in rows if r[0] == right]
    for off, (l, r) in enumerate(pairs):
        merged = fill(l, r) if p["op"] == "repair" else (*fill(l, r)[:7], l[7])
        db.execute(
            "UPDATE history.messages SET nickname=?,avatar_key=?,message_at=?,time_source=?,captured_at=? WHERE segment=? AND seq=?",
            (*merged[3:], left, a[i + off][1]),
        )
    removed = 0
    if p["op"] == "repair":
        # Never invent continuity between two remaining sides of a gap.
        db.execute("DELETE FROM history.messages WHERE segment=?", (right,))
        for seg, part in [
            (right, b[:j]),
            (max(x[0] for x in rows) + 1 if j else right, b[j + n :]),
        ]:
            db.executemany(
                f"INSERT INTO history.messages({FIELDS}) VALUES(?,?,?,?,?,?,?,?,?,?)",
                [(seg, k, *r[2:]) for k, r in enumerate(part, 1)],
            )
        removed = n
    return removed
