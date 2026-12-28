"""Read only the local conversation index and confirmed message tables."""

import hashlib
import heapq
import re
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime, timedelta

from collector.member_names import resolve_members

ID = re.compile(r"[a-f0-9]{16}(?:[a-f0-9]{16})?")
SECRET = re.compile(
    r"密码|验证码|密钥|口令|银行卡|身份证|微信号|私钥|银行卡号|"
    r"authorization|bearer\s+|password|api[_ -]?key|access[_ -]?token|secret|"
    r"gh[pousr]_|github_pat_|sk-[\w-]{12,}|[a-zA-Z0-9_-]{32,}",
    re.IGNORECASE,
)
CONTACT = re.compile(
    r"https?://\S+|[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:\d[ -]?){11,}[xX]?", re.IGNORECASE
)
TOPICS = {
    "commitment": re.compile(
        r"我(?:们|来|会|先|再|负责|稍后|明天|今天|下午|晚点|这边|下周|去){0,4}(?:跟进|确认|安排|处理|排查|反馈|发你|发给|回复|测试|更新|提交|整理|同步|补充|上线)"
    ),
    "todo": re.compile(
        r"待办|请你|麻烦|记得|别忘|帮忙|帮我|尽快|抓紧|待确认|待跟进|跟进下|确认下|需要.{0,15}(?:处理|测试|跟进|确认|安排|解决)"
    ),
    "decision": re.compile(r"决定|确定用|定了|就按|暂缓|评审通过|达成一致|改为|改成"),
    "issue": re.compile(r"异常|报错|失败|故障|排查|崩溃|修复|解决|恢复|回滚|问题"),
}


def clean(value, length):
    if SECRET.search(value):
        return "[疑似敏感内容已隐藏]"
    text = CONTACT.sub("[已遮盖]", value)
    return text[:length] + ("…" if len(text) > length else "")


def stamp(value):
    return (
        datetime.fromtimestamp(value, UTC).astimezone().isoformat(timespec="seconds")
        if value
        else None
    )


def bounds(start, end):
    try:
        lo = date.fromisoformat(start) if start else None
        hi = date.fromisoformat(end) if end else None
        if lo and hi and hi < lo:
            raise ValueError
        return (
            datetime.combine(lo, datetime.min.time()).timestamp() if lo else None,
            datetime.combine(hi + timedelta(days=1), datetime.min.time()).timestamp()
            if hi
            else None,
        )
    except (ValueError, OverflowError, OSError):
        raise ValueError("日期请用 YYYY-MM-DD，结束日期不得早于开始日期") from None


@contextmanager
def reader(root, path):
    if (
        root.is_symlink()
        or root.parent.is_symlink()
        or path.parent.is_symlink()
        or path.is_symlink()
        or not path.is_file()
        or not path.resolve().is_relative_to(root.resolve())
    ):
        raise sqlite3.OperationalError("archive unavailable")
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.5)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        yield db


def chats(root, chat_id=None):
    if chat_id is not None and not ID.fullmatch(chat_id):
        raise ValueError("请使用 list_chats 返回的 chat_id")
    try:
        with reader(root, root / "conversations.sqlite") as db:
            sql = """SELECT c.id, c.title, c.updated, g.category
                     FROM conversations c LEFT JOIN group_summary g ON c.id=g.id
                     WHERE (? IS NULL OR c.id=?) ORDER BY c.updated DESC,c.id"""
            result = [
                dict(row)
                for row in db.execute(sql, (chat_id, chat_id))
                if ID.fullmatch(row["id"] or "")
            ]
    except sqlite3.Error:
        raise ValueError("本地会话索引不可用，请先初始化归档或稍后重试") from None
    if chat_id and not result:
        raise ValueError("找不到会话，请重新查询会话列表")
    return result


def label(chat):
    return {
        "chat_id": chat["id"],
        "title": clean(chat["title"], 80),
        "category": chat["category"] or "单聊或公众号",
    }


def list_chats(root, keyword, limit, offset):
    rows = [
        dict(label(c), updated=stamp(c["updated"]))
        for c in chats(root)
        if keyword.casefold() in c["title"].casefold()
    ]
    return page(rows, len(rows), limit, offset)


def messages(root, chat, segment=None):
    path = root / ("watch-" + chat["id"]) / "history.sqlite"
    with reader(root, path) as db:
        fields = {r[1] for r in db.execute("PRAGMA table_info(messages)")}
        optional = [
            "nickname",
            "avatar_key",
            "message_at",
            "time_source",
            "captured_at",
        ]
        selection = [f if f in fields else "NULL AS " + f for f in optional]
        sql = "SELECT segment,seq,sender,body," + ",".join(selection) + " FROM messages"
        # Member attribution uses evidence from all segments of this group only.
        rows = [dict(r) for r in db.execute(sql + " ORDER BY segment,seq")]
    if chat["category"]:
        resolve_members(rows)
    else:
        for row in rows:
            row.pop("avatar_key", None)
            row["nickname"] = None
    return rows if segment is None else [r for r in rows if r["segment"] == segment]


def evidence(chat, row, length=320):
    digest = hashlib.sha256((row["sender"] + "\0" + row["body"]).encode()).hexdigest()[
        :16
    ]
    return {
        **label(chat),
        "ref": f"{chat['id']}:{row['segment']}:{row['seq']}:{digest}",
        "sender": row["sender"],
        "nickname": clean(row["nickname"], 60) if row["nickname"] else None,
        "avatar_match": bool(row.get("avatar_match")),
        "message_at": stamp(row["message_at"]),
        "time_source": row["time_source"] or "unknown",
        "captured_at": stamp(row["captured_at"]),
        "text": clean(row["body"], length),
    }


def context(root, ref, radius):
    match = re.fullmatch(r"([a-f0-9]{16,32}):(\d{1,15}):(\d{1,15}):([a-f0-9]{16})", ref)
    if not match:
        raise ValueError("消息引用格式无效")
    chat = chats(root, match[1])[0]
    try:
        rows = messages(root, chat, int(match[2]))
    except sqlite3.Error:
        raise ValueError("暂时无法读取会话") from None
    for i, row in enumerate(rows):
        if row["seq"] == int(match[3]) and evidence(chat, row)["ref"] == ref:
            return {
                "anchor": ref,
                "items": [
                    evidence(chat, r, 1000)
                    for r in rows[max(0, i - radius) : i + radius + 1]
                ],
            }
    raise ValueError("归档片段已变化，请重新搜索")


def page(rows, total, limit, offset):
    return {
        "items": rows[offset : offset + limit],
        "total": total,
        "next_offset": offset + limit if offset + limit < total else None,
    }


def tags(text):
    for key, pattern in TOPICS.items():
        if key == "commitment" and re.search(r"[?？吗么]\s*$", text):
            continue
        if pattern.search(text):
            yield key


def query(
    root,
    *,
    keyword="",
    chat_id=None,
    sender="all",
    nickname="",
    start=None,
    end=None,
    clock="best",
    topic="all",
    limit=10,
    offset=0,
    stats=False,
):
    lo, hi = bounds(start, end)
    count = Counter()
    topics = Counter()
    days = Counter()
    hit_chats = skipped = missing = 0
    hits = []
    for chat in chats(root, chat_id):
        try:
            rows = messages(root, chat)
        except sqlite3.Error:
            skipped += 1
            continue
        before = count["messages"]
        for row in rows:
            text = row["body"]
            if sender != "all" and row["sender"] != sender:
                continue
            if nickname and nickname.casefold() != (row["nickname"] or "").casefold():
                continue
            if keyword.casefold() not in text.casefold():
                continue
            when = {
                "message": row["message_at"],
                "capture": row["captured_at"],
                "best": row["message_at"] or row["captured_at"],
            }[clock]
            if lo is not None or hi is not None:
                if not when:
                    missing += 1
                    continue
                if (lo is not None and when < lo) or (hi is not None and when >= hi):
                    continue
            labels = list(tags(text)) if stats or topic != "all" else []
            if topic != "all" and topic not in labels:
                continue
            count["messages"] += 1
            if stats:
                count[row["sender"]] += 1
                count["characters"] += len(text)
                count["questions"] += int("?" in text or "？" in text)
                count["unknown_message_time"] += int(not row["message_at"])
                count["inferred_time"] += int(row["time_source"] == "inferred")
                topics.update(labels)
                days[stamp(when)[:10] if when else "unknown"] += 1
            else:
                item = ((when or 0, chat["id"], row["segment"], row["seq"]), chat, row)
                if len(hits) < offset + limit:
                    heapq.heappush(hits, item)
                elif item[0] > hits[0][0]:
                    heapq.heapreplace(hits, item)
        hit_chats += int(before != count["messages"])
    total = count["messages"]
    meta = {
        "clock": clock,
        "unavailable_chats": skipped,
        "excluded_undated": missing,
        "today_local": date.today().isoformat(),
    }
    if stats:
        return {
            **meta,
            "chat_count": hit_chats,
            "messages": total,
            "me": count["me"],
            "other": count["other"],
            "questions": count["questions"],
            "average_characters": round(count["characters"] / total, 1) if total else 0,
            "unknown_message_time": count["unknown_message_time"],
            "inferred_time": count["inferred_time"],
            "candidate_counts": dict(topics),
            "active_dates": len(days) - int("unknown" in days),
            "recent_days": dict(sorted(days.items(), reverse=True)[:31]),
        }
    result = page(sorted(hits, reverse=True), total, limit, offset)
    result["items"] = [evidence(c, r) for _, c, r in result["items"]]
    return {**meta, **result}
