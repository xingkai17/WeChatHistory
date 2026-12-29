"""Read the active index only. No collector, UI, model or repair calls."""

import argparse
import json
import re
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT))
from archive_tools import evidence, quality
from collector import group_ocr
from collector.member_names import resolve_members
from collector.message_time import bracket_times
from collector.previews import coverage
from project_paths import DATA


def reader(path):
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError("档案缺失或路径异常")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
    db.execute("PRAGMA query_only=ON")
    return closing(db)


def read_chat(root, chat):
    key = chat["id"]
    if not re.fullmatch(r"[a-f0-9]{16}(?:[a-f0-9]{16})?", key):
        raise ValueError("无效会话编号")
    with reader(root / ("watch-" + key) / "history.sqlite") as db:
        rows = db.execute(
            f"SELECT {quality.FIELDS} FROM messages ORDER BY segment,seq"
        ).fetchall()
    groups = defaultdict(list)
    messages = []
    for segment, _, *r in rows:
        groups[segment].append(tuple(r))
        messages.append(
            {
                "segment": segment,
                "sender": r[0],
                "body": r[1],
                "nickname": r[3] if chat["category"] else None,
                "avatar_key": r[4] if chat["category"] else None,
                "message_at": r[5],
                "time_source": r[6],
                "captured_at": r[7],
            }
        )
    resolve_members(messages)
    bracket_times(messages)
    chat.update(messages=messages, groups=groups, rows=rows)


def within_segment(rows, group):
    """Locate repeated runs without counting each overlapping triple again."""
    keys = [(m[0], m[1]) for m in rows]
    seen = {}
    end = 0
    for j in range(len(rows) - 2):
        pattern = tuple(keys[j : j + 3])
        i = seen.setdefault(pattern, j)
        if (
            j < end
            or j - i < 3
            or len(set(pattern)) < 3
            or sum(len(x[1]) for x in pattern) < 24
        ):
            continue
        n = 0
        while i + n < j and j + n < len(rows) and keys[i + n] == keys[j + n]:
            a, b = rows[i + n], rows[j + n]
            if "import" in (a[6], b[6]) or not quality.compatible(a, b, group=group):
                break
            n += 1
        if n >= 3:
            end = j + n
            yield i, j, n


def message_report(chat):
    messages = chat["messages"]
    folded = {i for i, m in enumerate(messages) if "repeat_of" in m}
    offsets = defaultdict(list)
    for idx, m in enumerate(messages):
        offsets[m["segment"]].append(idx)
    review = []
    for (a, b, i, j, n), pairs, reason, fuzzy in quality.candidates(
        chat["rows"], bool(chat["category"])
    ):
        left = offsets[a][i : i + n]
        right = offsets[b][j : j + n]
        if all(
            messages[x].get("repeat_of", x) == messages[y].get("repeat_of", y)
            for x, y in zip(left, right)
        ):
            continue
        review.append(
            {
                "segments": [a, b],
                "starts": [i + 1, j + 1],
                "length": n,
                "reason": reason or ("OCR 字形差异" if fuzzy else "跨片段重叠，需核对"),
            }
        )
    for segment, rows in chat["groups"].items():
        for i, j, n in within_segment(rows, bool(chat["category"])):
            if all(k in folded for k in offsets[segment][j : j + n]):
                continue
            review.append(
                {
                    "segments": [segment, segment],
                    "starts": [i + 1, j + 1],
                    "length": n,
                    "reason": "片段内连续重复，需排除真实复读",
                }
            )
    return {"chat": chat["id"][:10], "folded": len(folded), "review": review}


def compare(a, b, status):
    x, y = (group_ocr.title_key(c["title"].removeprefix("群聊·")) for c in (a, b))
    same = x == y
    related = group_ocr.related(a["title"], b["title"])
    similar = SequenceMatcher(None, x, y, autojunk=False).ratio() >= 0.75
    compatible = group_ocr.compatible(a["members"], a["kind"], b["members"], b["kind"])
    # Require independent evidence for renamed groups, even without a pending pair.
    common = a["anchors"] & b["anchors"]
    if not (related or similar or status == "pending" or len(common) >= 3):
        return None
    matched = any(
        group_ocr.alignment(old["groups"], rows, allow_bridge=same)
        for old, new in ((a, b), (b, a))
        for rows in new["groups"].values()
        if all(r[6] != "import" for r in rows)
    )
    strong = bool(
        related
        and compatible
        and matched
        and all(
            c["kind"] in {"plain", "explicit", "likely", "confirmed"} for c in (a, b)
        )
    )
    return {
        "groups": [
            {
                "id": c["id"][:10],
                "title": c["title"],
                "members": c["members"],
                "category": c["category"],
            }
            for c in (a, b)
        ],
        "verdict": "高度疑似" if strong else "待核对",
        "same_title": same,
        "compatible": compatible,
        "aligned": matched,
        "shared_texts": len(common),
        "pending": status == "pending",
    }


def audit(root, details=False):
    with reader(root / "conversations.sqlite") as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        chats = [
            dict(r)
            for r in db.execute("""SELECT c.id,c.title,c.total,g.category,
            g.members,i.wecom AS kind FROM conversations c LEFT JOIN group_summary g USING(id)
            LEFT JOIN group_info i USING(id) ORDER BY c.id""")
        ]
        decisions = defaultdict(set)
        for x, y, status in db.execute(
            "SELECT source,target,status FROM rename_candidates"
        ):
            decisions[frozenset((x, y))].add(status)
    errors = []
    valid = []
    for c in chats:
        try:
            read_chat(root, c)
        except (ValueError, sqlite3.Error, OSError):
            errors.append([c["id"][:10], "会话读取失败"])
            continue
        if len(c["rows"]) != c["total"]:
            errors.append([c["id"][:10], "索引与消息数不一致"])
        valid.append(c)
    try:
        if (root / "previews.sqlite").is_symlink():
            raise ValueError
        previews = coverage(root, valid)["items"]
    except (ValueError, sqlite3.Error, OSError):
        previews = []
        errors.append(["coverage", "无法核对侧栏时间"])
    evidence.enrich(valid, previews)
    reports = [message_report(c) for c in valid]
    groups = [c for c in valid if c["category"]]
    for c in groups:
        c["anchors"] = {group_ocr.compact(r[3]) for r in c["rows"] if len(r[3]) >= 8}
    pairs = []
    excluded = 0
    for a, b in combinations(groups, 2):
        status = decisions[frozenset((a["id"], b["id"]))]
        if "separate" in status:
            excluded += 1
            continue
        pair = compare(a, b, "pending" if "pending" in status else None)
        if pair:
            pairs.append(pair)
    total = sum(len(c["rows"]) for c in valid)
    folded = sum(r["folded"] for r in reports)
    result = {
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "indexed": len(chats),
        "scanned": len(valid),
        "groups": len(groups),
        "raw": total,
        "folded": folded,
        "visible": total - folded,
        "review_spans": sum(len(r["review"]) for r in reports),
        "review_chats": sum(bool(r["review"]) for r in reports),
        "strong_pairs": sum(p["verdict"] == "高度疑似" for p in pairs),
        "excluded_pairs": excluded,
        "group_pairs": pairs,
        "errors": errors,
    }
    if details:
        result["messages"] = [r for r in reports if r["folded"] or r["review"]]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=DATA)
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args()
    try:
        result = audit(args.root.expanduser().absolute(), args.details)
    except (sqlite3.Error, OSError, ValueError) as exc:
        sys.exit("无法完整读取档案，请检查路径或数据库结构。" + type(exc).__name__)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(2 if result["errors"] else 0)
