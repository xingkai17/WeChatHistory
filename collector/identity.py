"""Conservative rename matching using only local observations."""

import re
import sqlite3
import time
import uuid
from difflib import SequenceMatcher

import cv2

from collector import group_ocr
from collector.history import boxes


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS contact_ids(
      id TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE, verified_at INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS names(
        id TEXT, title TEXT, seen INTEGER, reason TEXT, PRIMARY KEY(id,title))""")
    db.execute("""CREATE TABLE IF NOT EXISTS avatars(
        id TEXT, fingerprint TEXT, PRIMARY KEY(id,fingerprint))""")
    db.execute("""CREATE TABLE IF NOT EXISTS rename_candidates(
        source TEXT, target TEXT, reason TEXT, status TEXT DEFAULT 'pending',
        PRIMARY KEY(source,target))""")
    db.execute("""INSERT OR IGNORE INTO names
                  SELECT id,title,updated,'初始名称' FROM conversations""")


def fingerprints(image):
    # Store a coarse gradient fingerprint, never an avatar image.
    result = set()
    for y, x, _, _, sender in boxes(image):
        if sender != "other":
            continue
        crop = image[y + 3 : y + 33, x - 40 : x - 10]
        gray = cv2.resize(
            cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (9, 8), interpolation=cv2.INTER_AREA
        )
        bits = (gray[:, 1:] > gray[:, :-1]).flatten()
        if gray.std() > 14 and 12 <= bits.sum() <= 52:
            result.add(f"{int(''.join(map(str, bits.astype(int))), 2):016x}")
    return result


def segments(root, key):
    file = root / ("watch-" + key) / "history.sqlite"
    if not file.is_file():
        return []
    db = sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True)
    groups = {}
    try:
        for n, s, t in db.execute(
            "SELECT segment,sender,body FROM messages ORDER BY segment,seq"
        ):
            groups.setdefault(n, []).append((s, t))
    finally:
        db.close()
    return list(groups.values())


def overlap(groups, rows):
    new = [(row[0], row[1]) for row in rows]
    longest = []
    for old in groups:
        match = SequenceMatcher(None, old, new, autojunk=False).find_longest_match()
        if match.size > len(longest):
            longest = old[match.a : match.a + match.size]
    return longest


def resolve(db, root, title, rows, other, members, prints, contact=None, marker=None):
    if members is not None or title.startswith("群聊·"):
        contact = None
    if contact:
        matched = db.execute(
            "SELECT c.id,c.title FROM contact_ids k JOIN conversations c USING(id) WHERE token=?",
            (contact,),
        ).fetchone()
        if matched:
            return matched[0], "微信号一致" if matched[1] != title else None, {}
    current = db.execute(
        "SELECT c.id,k.token FROM conversations c LEFT JOIN contact_ids k USING(id) WHERE c.title=?",
        (title,),
    ).fetchall()
    if not current and members and title.startswith("群聊·"):
        # Only explicitly verified OCR aliases may bypass a fresh message match.
        aliases = db.execute(
            """SELECT n.id,g.members,g.wecom FROM names n
               JOIN conversations c USING(id) JOIN group_info g USING(id)
               WHERE n.title=? AND n.reason=?
               AND c.title LIKE '群聊·%'""",
            (title, group_ocr.VERIFIED),
        ).fetchall()
        if len(aliases) == 1:
            key, size, kind = aliases[0]
            if group_ocr.compatible(size, kind, members, marker):
                return key, None, {}
        candidates = group_ocr.variants(db, title)
        if len(candidates) == 1:
            key, size, kind = candidates[0]
            if group_ocr.compatible(size, kind, members, marker):
                if db.execute(
                    "SELECT 1 FROM names WHERE id=? AND title=?", (key, title)
                ).fetchone():
                    return key, None, {}
                if group_ocr.verified_views(db, root, key, title, [rows]):
                    return key, group_ocr.VERIFIED, {}
        if candidates:
            return (
                uuid.uuid4().hex,
                "独立归档",
                {key: "群名近似，证据不足" for key, _, _ in candidates},
            )
    if current:
        if len(current) == 1 and not current[0][1] and not contact:
            return current[0][0], None, {}
        # A title is never sufficient to bind an existing history to a new ID.
        supported = []
        for key, bound in current:
            if contact and bound:
                continue
            common = overlap(segments(root, key), rows) if rows else []
            seen = {
                r[0]
                for r in db.execute(
                    "SELECT fingerprint FROM avatars WHERE id=?", (key,)
                )
            }
            if (
                len(set(common)) >= 2 and sum(len(t) for _, t in set(common)) >= 12
            ) or (set(prints) & seen and (not contact or common)):
                supported.append(key)
        if len(supported) == 1:
            return supported[0], "微信号核对" if contact else None, {}
        if not contact:
            unbound = [key for key, token in current if not token]
            if len(unbound) == 1:
                return unbound[0], None, {}
        return uuid.uuid4().hex, "微信号独立归档" if contact else "同名待核对", {}
    if contact:
        return uuid.uuid4().hex, "微信号独立归档", {}
    is_group = title.startswith("群聊·")
    bare = title.removeprefix("群聊·")
    notice = any(
        re.search(
            r"(?:修改群名为|修改群聊名称为|群聊名称已修改为|将群名改为)[“「\"]?"
            + re.escape(bare)
            + r"[”」\"]?$",
            t,
        )
        for t, _ in other
    )
    hints = {}
    strong = []
    for key, old, count in db.execute(
        "SELECT id,title,members FROM conversations LEFT JOIN group_info USING(id) WHERE id NOT IN (SELECT id FROM contact_ids)"
    ):
        if old.startswith("群聊·") != is_group:
            continue
        same_size = bool(
            members and count and abs(count - members) <= max(2, count * 0.05)
        )
        similar = SequenceMatcher(None, old.removeprefix("群聊·"), bare).ratio() >= 0.75
        seen = db.execute(
            "SELECT 1 FROM names WHERE id=? AND title=?", (key, title)
        ).fetchone()
        known = [
            int(r[0], 16)
            for r in db.execute("SELECT fingerprint FROM avatars WHERE id=?", (key,))
        ]
        shared = sum(
            any((int(f, 16) ^ v).bit_count() <= 4 for v in known) for f in prints
        )
        avatar = shared >= (2 if is_group else 1)
        common = overlap(segments(root, key), rows) if rows else []
        n = len(common)
        chars = sum(len(t.strip()) for _, t in set(common))
        bilateral = {s for s, _ in common} == {"me", "other"}
        if not (
            seen
            or avatar
            or (n >= 2 and chars >= 10)
            or (similar and (not is_group or same_size))
            or (notice and same_size)
        ):
            continue
        reasons = []
        if n:
            reasons.append(f"连续匹配{n}条")
        if avatar:
            reasons.append("头像相似")
        if seen:
            reasons.append("曾用名")
        if similar:
            reasons.append("名称相似")
        if same_size:
            reasons.append("人数接近")
        if notice:
            reasons.append("疑似改名提示")
        hints[key] = "、".join(reasons)
        if (
            bilateral
            and len(set(common)) >= 3
            and chars >= 30
            and (n >= 4 or avatar or (notice and same_size))
        ):
            strong.append(key)
    if len(strong) == 1 and len(hints) == 1:
        key = strong[0]
        return key, hints[key], {}
    return uuid.uuid4().hex, "独立归档", hints


def record(db, key, title, reason, hints, prints):
    if reason:
        db.execute(
            "INSERT OR REPLACE INTO names VALUES(?,?,?,?)",
            (key, title, int(time.time()), reason),
        )
    db.executemany(
        "INSERT OR IGNORE INTO avatars VALUES(?,?)", [(key, f) for f in prints]
    )
    db.executemany(
        "INSERT OR IGNORE INTO rename_candidates(source,target,reason) VALUES(?,?,?)",
        [(key, other, why) for other, why in hints.items()],
    )


def show(db):
    print("会话编号 / 当前名称 / 曾用名")
    for row in db.execute("""SELECT c.id,c.title,group_concat(n.title,'、') FROM conversations c
            LEFT JOIN names n ON c.id=n.id AND c.title<>n.title GROUP BY c.id ORDER BY c.updated DESC"""):
        print(row[0], row[1], row[2] or "—", sep="\t")
    print("待确认编号 / 新名称 / 原名称 / 判断依据")
    for (
        row
    ) in db.execute("""SELECT r.rowid,a.title,b.title,r.reason FROM rename_candidates r
             JOIN conversations a ON a.id=r.source JOIN conversations b ON b.id=r.target
             WHERE r.status='pending'"""):
        print(*row, sep="\t")


def decide(db, root, number, accept, *, automatic=False, reason=None):
    """Merge under the collector lock. Retain the source files."""
    from collector.watch import Archive

    item = db.execute(
        """SELECT r.source,r.target,a.title,b.title FROM rename_candidates r
        JOIN conversations a ON r.source=a.id JOIN conversations b ON r.target=b.id
        WHERE r.rowid=? AND r.status='pending'""",
        (number,),
    ).fetchone()
    if not item:
        raise ValueError("找不到待确认记录")
    source, target, name, old = item
    if not accept:
        db.execute(
            "UPDATE rename_candidates SET status='separate' WHERE rowid=?", (number,)
        )
        return
    if source == target or name.startswith("群聊·") != old.startswith("群聊·"):
        raise ValueError("会话类型冲突")
    links = db.execute(
        "SELECT id FROM contact_ids WHERE id IN (?,?)", (source, target)
    ).fetchall()
    if len(links) > 1:
        raise ValueError("微信号不同，禁止合并")
    for key in (source, target):
        if not (root / ("watch-" + key) / "history.sqlite").is_file():
            raise ValueError("找不到原归档")
    archive = Archive(root / ("watch-" + target))
    try:
        archive.db.execute(
            "ATTACH DATABASE ? AS incoming",
            (str(root / ("watch-" + source) / "history.sqlite"),),
        )
        ids = archive.db.execute(
            "SELECT DISTINCT segment FROM incoming.messages ORDER BY segment"
        ).fetchall()
        fields = {
            r[1] for r in archive.db.execute("PRAGMA incoming.table_info(messages)")
        }
        speakers = (
            "nickname,avatar_key"
            if {"nickname", "avatar_key"} <= fields
            else "NULL,NULL"
        )
        times = (
            "message_at,time_source,captured_at"
            if {"message_at", "time_source", "captured_at"} <= fields
            else "NULL AS message_at,'unknown' AS time_source,NULL AS captured_at"
        )
        for (segment,) in ids:
            archive.add(
                archive.db.execute(
                    f"SELECT sender,body,confidence,{speakers},{times} FROM incoming.messages WHERE segment=? ORDER BY seq",
                    (segment,),
                ).fetchall(),
                confirmed=not automatic,
                group=name.startswith("群聊·"),
            )
        with archive.db:
            archive.db.execute(
                "INSERT OR IGNORE INTO visible_text SELECT * FROM incoming.visible_text"
            )
        archive.export()
        stats = archive.stats()
        count = archive.db.execute("SELECT count(*) FROM visible_text").fetchone()[0]
    finally:
        archive.db.close()
    db.execute(
        "INSERT OR IGNORE INTO names SELECT ?,title,seen,reason FROM names WHERE id=?",
        (target, source),
    )
    record(
        db,
        target,
        name,
        reason or ("连续改名提示" if automatic else "人工确认"),
        {},
        [],
    )
    db.execute(
        "INSERT OR IGNORE INTO avatars SELECT ?,fingerprint FROM avatars WHERE id=?",
        (target, source),
    )
    info = db.execute(
        "SELECT members,wecom FROM group_info WHERE id=?", (source,)
    ).fetchone()
    if info:
        from collector.passive import group_info

        group_info(db, target, *info)
    if automatic and (
        reason == group_ocr.VERIFIED
        or group_ocr.title_key(name) == group_ocr.title_key(old)
    ):
        name = old
    db.execute(
        "UPDATE conversations SET title=?,segments=?,total=?,mine=?,extra=?,updated=? WHERE id=?",
        (name, *stats, count, int(time.time()), target),
    )
    db.execute("UPDATE contact_ids SET id=? WHERE id=?", (target, source))
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='imports'"
    ).fetchone():
        db.execute("UPDATE imports SET chat=? WHERE chat=?", (target, source))
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='self_aliases'"
    ).fetchone():
        db.execute(
            "UPDATE OR IGNORE self_aliases SET scope=? WHERE scope=?", (target, source)
        )
        db.execute("DELETE FROM self_aliases WHERE scope=?", (source,))
    db.execute("DELETE FROM conversations WHERE id=?", (source,))
    db.execute(
        "UPDATE rename_candidates SET status='closed' WHERE (source=? OR target=?) AND status='pending'",
        (source, source),
    )
    db.execute(
        "UPDATE rename_candidates SET status=? WHERE rowid=?",
        ("automatic" if automatic else "confirmed", number),
    )


def notice_names(other):
    """Read only whole system lines. An OCR # can stand for a closing quote."""
    result = []
    for text, confidence in other:
        match = re.fullmatch(
            r'你(?:修改群名为|修改群聊名称为|将群名改为)\s*[“「"](.+?)[”」"#]',
            text.strip(),
        )
        if match and confidence >= 0.3:
            result.append("群聊·" + match[1].strip())
    return result


def reconcile(db, root, source, other):
    # A short first sighting may have created a separate group before a later
    # page supplied enough evidence. Respect rejected and ambiguous candidates.
    current = db.execute(
        "SELECT title,members,wecom FROM conversations JOIN group_info USING(id) WHERE id=?",
        (source,),
    ).fetchone()
    if current:
        title, size, kind = current
        variants = group_ocr.variants(db, title)
        if len(variants) == 2:
            target, n, marker = next(r for r in variants if r[0] != source)
            candidates = db.execute(
                """SELECT rowid,source,target,status FROM rename_candidates
                WHERE source=? OR target=?""",
                (source, source),
            ).fetchall()
            if (
                len(candidates) == 1
                and tuple(candidates[0][1:]) == (source, target, "pending")
                and group_ocr.compatible(n, marker, size, kind)
            ):
                fresh = group_ocr.history(root, source)
                if group_ocr.verified_views(db, root, target, title, fresh.values()):
                    decide(
                        db,
                        root,
                        candidates[0][0],
                        True,
                        automatic=True,
                        reason=group_ocr.VERIFIED,
                    )
                    return target
    events = notice_names(other)
    if len(events) < 2:
        return source
    old, new = events[-2:]
    if old == new or old == "群聊·群聊":
        return source
    pair = db.execute(
        """SELECT c.id,c.title,g.members,g.wecom,c.updated FROM conversations c
        JOIN group_info g USING(id) WHERE c.title IN (?,?) ORDER BY c.title=?""",
        (old, new, new),
    ).fetchall()
    if len(pair) != 2 or pair[1][0] != source or pair[0][1] != old or pair[1][1] != new:
        return source
    (target, _, n, kind, then), (_, _, size, now_kind, now) = pair
    if (
        not n
        or n != size
        or then > now
        or (kind and now_kind and (kind == "plain") != (now_kind == "plain"))
    ):
        return source
    if db.execute(
        """SELECT 1 FROM rename_candidates WHERE
           (source=? AND target=? AND status!='pending')
           OR (source=? AND target=?)
           OR (source=? AND target<>? AND status='pending')""",
        (source, target, target, source, source, target),
    ).fetchone():
        return source
    if db.execute(
        """SELECT 1 FROM names JOIN conversations USING(id)
                     WHERE names.title IN (?,?) AND id NOT IN (?,?)""",
        (old, new, source, target),
    ).fetchone():
        return source
    path = root / ("watch-" + target) / "history.sqlite"
    if not path.is_file():
        return source
    prior_db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        previous = notice_names(
            prior_db.execute("SELECT body,confidence FROM visible_text ORDER BY rowid")
        )
    finally:
        prior_db.close()
    if not previous or previous[-1] != old or new in previous:
        return source
    db.execute(
        """INSERT INTO rename_candidates(source,target,reason) VALUES(?,?,'连续改名提示')
                  ON CONFLICT(source,target) DO UPDATE SET reason=excluded.reason""",
        (source, target),
    )
    number = db.execute(
        "SELECT rowid FROM rename_candidates WHERE source=? AND target=?",
        (source, target),
    ).fetchone()[0]
    decide(db, root, number, True, automatic=True)
    return target
