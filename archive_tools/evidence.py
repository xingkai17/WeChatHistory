"""View-only hints from the same conversation. Never persist or cascade guesses."""

import itertools
import re
from collections import defaultdict
from datetime import datetime

from archive_tools.quality import candidates
from collector.member_names import folded
from collector.message_time import parse_label
from collector.previews import clipped, norm, outgoing


def incoming(row, chat):
    """Require a unique whole bubble, not a nickname or a prefix alone."""
    if not row.get("sidebar") or clipped(row["body"]):
        return None, None
    body = row["body"]
    speaker = None
    if chat.get("category"):
        parts = re.split("[:：]", body, maxsplit=1)
        if len(parts) != 2:
            return None, None
        speaker, body = parts[0].strip(), parts[1]
        if (
            not 1 <= len(speaker) <= 48
            or speaker.startswith(("@", "[", "【"))
            or speaker in ("我", "未知群成员")
        ):
            return None, None
    text = norm(body)
    if len(text) < (8 if speaker else 6) or re.fullmatch(r"\[.*\]", text):
        return None, None
    hits = [m for m in chat["messages"] if norm(m["body"]) == text]
    if len(hits) != 1:
        return None, None
    m = hits[0]
    if (
        m["sender"] != "other"
        or not m.get("captured_at")
        or m["time_source"] == "import"
        or not -120 <= m["captured_at"] - row["first_seen"] <= 600
        or (speaker and m.get("nickname") and folded(speaker) != folded(m["nickname"]))
    ):
        return None, None
    return m, speaker


def enrich(chats, previews):
    by_id = {c["id"]: c for c in chats}
    clocks = defaultdict(set)
    speakers = defaultdict(dict)
    for row in previews:
        chat = by_id.get(row.get("chat"))
        if not chat:
            continue
        if row.get("outgoing"):
            m, speaker = outgoing(row, chat), None
        else:
            m, speaker = incoming(row, chat)
        if not m or not re.fullmatch(
            r"(?:昨天|今天)?\s*\d{1,2}[:：]\d{2}", row["stamp"] or ""
        ):
            continue
        seen = row["first_seen"]
        t = parse_label(row["stamp"], datetime.fromtimestamp(seen))
        if not t or not 0 <= seen - t <= 900 or t > m["captured_at"]:
            continue
        if speaker and not m.get("nickname"):
            if not m.get("message_at") or m["message_at"] // 60 == t // 60:
                speakers[id(m)][folded(speaker), t] = speaker
            # An unconfirmed speaker is not independent clock evidence.
            continue
        if row.get("matched") or row.get("outgoing"):
            clocks[id(m)].add(t)

    for chat in chats:
        segments = defaultdict(list)
        for m in chat["messages"]:
            segments[m["segment"]].append(m)
        for rows in segments.values():
            bounds(rows, clocks)
        align(chat["messages"], bool(chat.get("category")))
        for m in chat["messages"]:
            options = speakers.get(id(m), {})
            if len(options) != 1:
                continue
            (_, t), name = next(iter(options.items()))
            start, end = m.get("time_bounds", (None, None))
            if (
                (not start or t >= start)
                and (not end or t <= end)
                and (not m.get("message_at") or t // 60 == m["message_at"] // 60)
            ):
                m["speaker_hint"] = name


def bounds(rows, clocks):
    anchors = [
        (i, m["message_at"])
        for i, m in enumerate(rows)
        if m.get("message_at") and m["time_source"] in ("wechat", "import")
    ]
    if any(a[1] > b[1] for a, b in itertools.pairwise(anchors)):
        return
    markers = [(-1, None), *anchors, (len(rows), None)]
    for (i, start), (j, end) in itertools.pairwise(markers):
        for m in rows[i + 1 : j]:
            if m.get("message_at"):
                continue
            if start or end:
                m["time_bounds"] = [start, end]
            options = clocks.get(id(m), set())
            if len(options) == 1:
                t = next(iter(options))
                if (not start or t >= start) and (not end or t <= end):
                    m.update(message_at=t, time_source="inferred", sidebar_time=True)


def replay(pairs, group, left, right):
    """Display hint only. Never identify a repeated message by body alone."""
    texts = {x[1].strip() for x, _ in pairs}
    size = sum(map(len, texts))
    if len(texts) < 2 or any(x[1] != y[1] for x, y in pairs):
        return False
    if group and any(
        x["sender"] == "other" and (
            not x.get("nickname") or not y.get("nickname")
            or not x.get("variant") or x["variant"] != y.get("variant")
        ) for x, y in zip(left, right)
    ):
        return False
    dated = all(x[5] and x[5] == y[5] and x[6] == y[6] == "wechat" for x, y in pairs)
    if dated and (size >= 20 or len(texts) >= 3):
        return True
    if any(not x[7] or not y[7] for x, y in pairs):
        return False
    gap = max(abs(x[7] - y[7]) for x, y in pairs)
    if gap <= 300 and size >= 20:
        return True
    return gap <= 14400 and len(texts) >= 4 and size >= 45


def align(rows, group):
    # Reuse the same ambiguity and conflict checks as manual quality review.
    segments = defaultdict(list)
    data = []
    for m in rows:
        segment = m["segment"]
        segments[segment].append(m)
        data.append(
            (
                segment,
                len(segments[segment]),
                m["sender"],
                m["body"],
                1,
                m.get("nickname"),
                None,
                m.get("message_at"),
                m["time_source"],
                m.get("captured_at"),
            )
        )
    votes = defaultdict(set)
    indices = {id(m): idx for idx, m in enumerate(rows)}
    repeats = defaultdict(set)
    for (a, b, i, j, n), pairs, reason, fuzzy in candidates(data, group):
        left_run, right_run = segments[a][i:i+n], segments[b][j:j+n]
        if not reason and not fuzzy and n >= 2 and replay(pairs, group, left_run, right_run):
            for old, new in zip(left_run, right_run):
                repeats[indices[id(new)]].add(indices[id(old)])
        if reason or fuzzy or n < 3 or any(x[1] != y[1] for x, y in pairs):
            continue
        # Older archives may lack capture times. Require longer exact context.
        if any(not x[7] or not y[7] for x, y in pairs) and (
            sum(len(x[1]) for x, _ in pairs) < 45 or len({x[1] for x, _ in pairs}) < 3
        ):
            continue
        if any(x[7] and y[7] and abs(x[7] - y[7]) > 300 for x, y in pairs):
            continue
        for k in range(n):
            left, right = segments[a][i + k], segments[b][j + k]
            for x, y in ((left, right), (right, left)):
                if (
                    x["time_source"] == "wechat"
                    and x.get("message_at")
                    and not y.get("message_at")
                ):
                    votes[id(y)].add(x["message_at"])
    # Keep references in the original list so search, tasks and exports retain
    # their ordinals. A chain must lead to one compatible earlier observation.
    for idx in sorted(repeats):
        roots = {rows[k].get("repeat_of", k) for k in repeats[idx]}
        if len(roots) != 1:
            continue
        root = roots.pop()
        x, y = rows[root], rows[idx]
        if x.get("message_at") and y.get("message_at") and x["message_at"] != y["message_at"]:
            continue
        y["repeat_of"] = root
    for m in rows:
        if len(votes.get(id(m), ())) == 1:
            t = next(iter(votes[id(m)]))
            start, end = m.get("time_bounds", (None, None))
            if (
                (not start or t >= start)
                and (not end or t <= end)
                and (not m.get("captured_at") or t <= m["captured_at"])
            ):
                m.update(message_at=t, time_source="inferred", overlap_time=True)
