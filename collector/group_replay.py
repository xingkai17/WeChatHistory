"""Conservative group-only reconciliation. Operate on original OCR evidence only."""

import re
from collections import defaultdict

from collector.member_names import folded
from collector.overlap import variant


def same_person(a, b):
    if a[0] != b[0]:
        return False
    if a[0] == "me":
        return True
    if not a[3] or folded(a[3]) != folded(b[3]):
        return False
    if not all(k and re.fullmatch("[0-9a-f]{16}", k) for k in (a[4], b[4])):
        return False
    x, y = int(a[4], 16), int(b[4], 16)
    return (
        12 <= x.bit_count() <= 52
        and 12 <= y.bit_count() <= 52
        and (x ^ y).bit_count() <= 2
    )


def repeated_run(left, right):
    if len(left) != len(right) or len(left) < 4:
        return False
    stamps = set()
    exact = set()
    fuzzy = 0
    for a, b in zip(left, right):
        if (
            not same_person(a, b)
            or not a[7]
            or not b[7]
            or a[5:7] != b[5:7]
            or a[6] == "import"
        ):
            return False
        if a[6] == "wechat" and a[5]:
            stamps.add(a[5])
        if a[1] == b[1]:
            exact.add(a[1])
            continue
        fuzzy += 1
        # A low-confidence open parenthesis may be read as C in an empty pair.
        if not variant(a, b) and not (
            max(a[2] or 0, b[2] or 0) <= 0.6
            and min(len(a[1]), len(b[1])) >= 16
            and re.sub(r"C(?=[）)])", "（", a[1]) == re.sub(r"C(?=[）)])", "（", b[1])
            and sum(x != y for x, y in zip(a[1], b[1])) == 1
        ):
            return False
    return (
        fuzzy <= 1
        and len(stamps) >= 2
        and len(exact) >= 3
        and sum(map(len, exact)) >= 48
    )


def known_suffix(groups, focus, tail):
    """After a previous repair the next dated bubble survives in its own segment."""
    if (
        not tail
        or tail[0][6] != "wechat"
        or not tail[0][5]
        or len(tail[0][1]) < 32
        or any(m[6] == "import" for m in tail)
    ):
        return False
    hits = []
    for key, rows in groups.items():
        if key == focus:
            continue
        for i, m in enumerate(rows):
            if m[:2] == tail[0][:2] and m[5:7] == tail[0][5:7]:
                hits.append((i, rows))
    if len(hits) != 1:
        return False
    i, rows = hits[0]
    return (
        i == 0
        and len(rows) >= len(tail)
        and all(
            a[:2] == b[:2] and a[5:7] == b[5:7] and same_person(a, b)
            for a, b in zip(rows, tail)
        )
    )


def plan(groups, focus=None):
    """Return only changed segments. Never stitch across a possible history gap."""
    changed = {}
    confirmed = set()
    buckets = defaultdict(list)
    for k, rows in groups.items():
        if len(rows) >= 4:
            stamps = tuple(r[5] for r in rows if r[6] == "wechat" and r[5])
            if len(set(stamps)) >= 2:
                buckets[len(rows), stamps].append(k)
    # Collapse only an unambiguous pair of complete views.
    for ids in buckets.values():
        if len(ids) != 2 or (focus is not None and focus not in ids):
            continue
        first, second = ids
        if repeated_run(groups[first], groups[second]):
            # Keep the earlier OCR run even when the views arrive out of order.
            if groups[second][0][7] < groups[first][0][7]:
                changed[first] = groups[second]
            changed[second] = []
            confirmed.add(first)
    remaining = {
        k: changed.get(k, rs) for k, rs in groups.items() if changed.get(k, rs)
    }
    occurrences = defaultdict(list)
    for k, rows in remaining.items():
        for i, r in enumerate(rows):
            if r[0] == "other" and len(re.findall(r"\w", r[1])) >= 32:
                occurrences[r[1]].append((k, i, r))
    for hits in occurrences.values():
        if len(hits) != 2:
            continue
        for (k, i, a), (j, pos, b) in (hits, hits[::-1]):
            if k == j or i or pos < 1 or pos != len(remaining[j]) - 1:
                continue
            if focus is not None and focus not in (k, j) and j not in confirmed:
                continue
            known = remaining[j]
            target = remaining[k]
            if (
                len(target) < 2
                or a[5]
                or a[6] != "unknown"
                or not b[5]
                or b[6] != "inferred"
            ):
                continue
            if not same_person(a, b) or not a[7] or not b[7]:
                continue
            replay = k == focus and known_suffix(remaining, focus, target[1:])
            if abs(a[7] - b[7]) > 300 and not replay:
                continue
            # A small avatar shift alone is insufficient for one bubble.
            if a[4] != b[4] and j not in confirmed and not replay:
                continue
            anchor = known[-2]
            if (
                anchor[6] != "wechat"
                or anchor[5] != b[5]
                or not anchor[7]
                or abs(anchor[7] - b[7]) > 300
                or not same_person(anchor, b)
                or b[5] > min(a[7], b[7])
                or any(r[6] == "import" for r in known + target)
                or any(r[5] and r[5] > b[5] for r in known)
                or any(r[5] and r[5] < b[5] for r in target)
                or not any(r[5] and r[6] == "wechat" for r in target[1:])
            ):
                continue
            if k in changed or (j in changed and j not in confirmed):
                continue
            # Keep the inferred source next to its direct label, and retain
            # the earliest observation. Never turn inference into a direct time.
            if replay:
                changed[k] = []
                continue
            changed[k] = target[1:]
            changed[j] = known[:-1] + [(*b[:7], min(a[7], b[7]))]
    return changed


def replace_segments(db, changes, *, attached=False):
    table = "history.messages" if attached else "messages"
    for segment, rows in changes.items():
        db.execute(f"DELETE FROM {table} WHERE segment=?", (segment,))
        db.executemany(
            f"""INSERT INTO {table}
          (segment,seq,sender,body,confidence,nickname,avatar_key,message_at,time_source,captured_at)
          VALUES(?,?,?,?,?,?,?,?,?,?)""",
            [(segment, i, *r) for i, r in enumerate(rows, 1)],
        )
