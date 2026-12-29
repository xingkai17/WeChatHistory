"""View-only hints from the same conversation. Never persist or cascade guesses."""

import itertools
import re
from collections import defaultdict
from datetime import datetime

from archive_tools.quality import candidates
from collector.message_time import parse_label
from collector.previews import outgoing


def enrich(chats, previews):
    by_id = {c["id"]: c for c in chats}
    clocks = defaultdict(set)
    for row in previews:
        chat = by_id.get(row.get("chat"))
        if not chat or not row.get("outgoing"):
            continue
        m = outgoing(row, chat)
        if m and re.fullmatch(r"\d{1,2}[:：]\d{2}", row["stamp"] or ""):
            seen = row["first_seen"]
            t = parse_label(row["stamp"], datetime.fromtimestamp(seen))
            if t and 0 <= seen - t <= 900 and t <= m["captured_at"]:
                clocks[id(m)].add(t)

    for chat in chats:
        segments = defaultdict(list)
        for m in chat["messages"]:
            segments[m["segment"]].append(m)
        for rows in segments.values():
            bounds(rows, clocks)
        align(chat["messages"], bool(chat.get("category")))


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
    for (a, b, i, j, n), pairs, reason, fuzzy in candidates(data, group):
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
