"""Local identity settings and routing for explicitly shared Mac files."""

import json
import re
import sqlite3
import time
import zipfile
import zlib
from contextlib import closing

from archive_tools import imports, profiles, review


def config(root, change=None):
    path = root / "conversations.sqlite"
    if change is None and not path.exists():
        return {"enabled": False, "since": 0, "aliases": {}}
    with closing(sqlite3.connect(path, timeout=3)) as db, db:
        if change is not None:
            enabled = change["enabled"]
            scope = change["scope"]
            names = change["names"]
            if (
                not isinstance(enabled, bool)
                or not isinstance(names, list)
                or len(names) > 40
            ):
                raise ValueError
            if (
                scope
                and not db.execute(
                    "SELECT 1 FROM conversations WHERE id=?", (scope,)
                ).fetchone()
            ):
                raise ValueError
            if not all(
                isinstance(n, str) and 1 <= len(n.strip()) <= 160 for n in names
            ):
                raise ValueError
            names = list(dict.fromkeys(n.strip() for n in names))
            db.execute(
                "CREATE TABLE IF NOT EXISTS self_aliases(scope TEXT PRIMARY KEY, names TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS auto_share(id INTEGER PRIMARY KEY,enabled INTEGER,since INTEGER)"
            )
            if scope and change.get("inherit"):
                db.execute("DELETE FROM self_aliases WHERE scope=?", (scope,))
            else:
                db.execute(
                    "INSERT OR REPLACE INTO self_aliases VALUES(?,?)",
                    (scope, json.dumps(names)),
                )
            db.execute(
                """INSERT INTO auto_share VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET
            since=CASE WHEN enabled=0 AND excluded.enabled=1 THEN excluded.since ELSE since END,
            enabled=excluded.enabled""",
                (enabled, time.time_ns()),
            )
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='auto_share'"
        ).fetchone():
            return {"enabled": False, "since": 0, "aliases": {}}
        row = db.execute("SELECT enabled,since FROM auto_share WHERE id=1").fetchone()
        aliases = {
            k: json.loads(v)
            for k, v in db.execute("SELECT scope,names FROM self_aliases")
        }
        return {
            "enabled": bool(row and row[0]),
            "since": row[1] if row else 0,
            "aliases": aliases,
        }


def identify(root, rows, aliases, reasons=None, hint=""):
    """Do not choose a destination on the basis of a title or a single name."""
    with closing(
        sqlite3.connect((root / "conversations.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='conversations'"
        ).fetchone():
            return None
        chats = db.execute("SELECT id,title FROM conversations").fetchall()
        learned = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='receipts'").fetchone():
            for k, people in db.execute(
                "SELECT chat,people FROM receipts JOIN imports ON batch=hash"
            ):
                learned.setdefault(k, []).append(set(json.loads(people)))
    timed = []
    confirmed = []
    groups = []
    competing = set()
    start = min(t for _, t, _ in rows) // 60 * 60
    end = max(t for _, t, _ in rows) // 60 * 60 + 59
    authors = {w.casefold() for w, _, body in rows if body != imports.EMPTY_BODY}
    for key, title in chats:
        if not re.fullmatch(r"[a-f0-9]{16}(?:[a-f0-9]{16})?", key):
            continue
        path = root / ("watch-" + key) / "history.sqlite"
        if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
            continue
        mine = {n.casefold() for n in aliases.get(key, aliases.get("", []))}
        others = authors - mine
        group = title.startswith("群聊·")
        if not group and len(others) > 1:
            continue
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            if not {"nickname", "message_at", "time_source"} <= {
                r[1] for r in db.execute("pragma table_info(messages)")
            }:
                continue
            if group and len(others) >= 2:
                tokens = {imports.sha(n.encode()) for n in others}
                if any(tokens <= people for people in learned.get(key, [])):
                    competing.add(key)
                    if title == hint:
                        confirmed.append((key, title))
            if group and len(others) >= 3:
                known = {
                    n.casefold()
                    for (n,) in db.execute("""SELECT DISTINCT nickname FROM messages
                  WHERE sender='other' AND time_source='import' AND nickname IS NOT NULL""")
                }
                if len(known & others) >= 2:
                    competing.add(key)
                if others <= known:
                    groups.append((key, title))
            history = db.execute(
                """SELECT body,message_at,sender,nickname,time_source FROM messages
               WHERE message_at BETWEEN ? AND ? AND time_source IN ('wechat','import','inferred')""",
                (start, end),
            )
            old = {
                (
                    imports.normal(body),
                    at // 60,
                    sender,
                    (nick or "").casefold() if src == "import" else "",
                )
                for body, at, sender, nick, src in history
            }
        if not old:
            continue
        hits = set()
        for who, at, body in rows:
            text = imports.normal(body)
            if body == imports.EMPTY_BODY or len(text) < 5:
                continue
            sender = "me" if who.casefold() in mine else "other"
            k = (text, at // 60, sender)
            if (*k, "") in old or (*k, who.casefold()) in old:
                hits.add(text)
        if len(hits) >= 2:
            timed.append((key, title))
    if len(timed) == 1 and (not groups or groups == timed):
        if reasons is not None:
            reasons.append("时间、方向和多条正文一致")
        return timed[0]
    if not timed and len(groups) == 1 and len(competing) == 1:
        if reasons is not None:
            reasons.append("至少三名群成员唯一匹配")
        return groups[0]
    if not timed and len(confirmed) == 1 and len(competing) == 1:
        if reasons is not None:
            reasons.append("近期群标题与已确认成员组合一致")
        return confirmed[0]
    return None


class Worker:
    def __init__(self):
        self.seen = {}
        self.last = ""
        self.notes = {}
        self.hints = {}

    def scan(self, root):
        from archive_tools import service

        settings = config(root)
        if not settings["enabled"] or profiles.capture(root) != root:
            return
        pending = service.inbox()
        self.hints = {k: v for k, v in self.hints.items() if k in pending}
        self.notes = {k: v for k, v in self.notes.items() if k in pending}
        self.seen = {k: v for k, v in self.seen.items() if k in pending}
        for name, path in pending.items():
            stamp = path.stat().st_mtime_ns
            if stamp < settings["since"] or self.seen.get(name) == stamp:
                continue
            try:
                raw = path.read_bytes()
                digest = imports.sha(raw)
                with closing(sqlite3.connect(root / "conversations.sqlite")) as db:
                    rows, files = imports.unpack(raw)
                    prior = review.previous(db, digest, review.signature(rows, files))
                if prior:
                    self.last = "已跳过相同文件"
                else:
                    reasons = []
                    del files
                    hint = review.hint(root, stamp / 1e9)
                    if hint:
                        self.hints[name] = (digest, hint)
                    target = identify(root, rows, settings["aliases"], reasons, hint)
                    if hint and target and hint != target[1]:
                        target = None
                    if not target:
                        self.notes[name] = "未能唯一识别会话，请手动选择"
                        self.seen[name] = stamp
                        continue
                    key, title = target
                    result = imports.save(
                        root,
                        raw,
                        {
                            "hash": digest,
                            "title": title,
                            "target": key,
                            "_reason": reasons[0],
                        },
                    )
                    self.last = f"已归入 {title} · 新增 {result['added']} 条 · 匹配 {result.get('matched', 0)} 条"
                if path.exists() and imports.sha(path.read_bytes()) == digest:
                    path.unlink()
                self.notes.pop(name, None)
            except (sqlite3.Error, OSError):
                self.notes[name] = "档案暂不可用，将自动重试"
            except (
                ValueError,
                RuntimeError,
                OverflowError,
                zipfile.BadZipFile,
                EOFError,
                zlib.error,
            ):
                self.notes[name] = "自动导入失败，请手动核对文件"
                self.seen[name] = stamp
            else:
                return

    def run(self, root):
        from archive_tools import service

        while True:
            try:
                if service.BUSY.acquire(False):
                    try:
                        self.scan(root)
                    finally:
                        service.BUSY.release()
            except (OSError, sqlite3.Error, ValueError, RuntimeError):
                self.last = "无法读取分享目录或档案，稍后重试"
            time.sleep(5)


worker = Worker()
