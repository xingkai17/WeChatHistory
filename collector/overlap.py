"""Conservative fallback for overlapping OCR views of a single conversation."""

import re
import unicodedata

from collector.history import merge, message_key
from collector.member_names import folded


def repeated_group_view(old, fresh):
    """Suppress only full, recent replays with conflicting OCR names."""
    if len(old) != len(fresh) or len(fresh) < 5:
        return False
    stamps = set()
    avatars = set()
    max_gap = 0
    conflict = False
    for a, b in zip(old, fresh):
        if a[:2] != b[:2] or a[4:7] != b[4:7] or b[6] == "import":
            return False
        if not a[7] or not b[7] or abs(b[7] - a[7]) > 1800:
            return False
        max_gap = max(max_gap, abs(b[7] - a[7]))
        if b[6] == "wechat" and b[5]:
            stamps.add(b[5] // 60)
        if b[0] == "other":
            if not re.fullmatch(r"[0-9a-fA-F]{16}", b[4] or ""):
                return False
            if not 12 <= int(b[4], 16).bit_count() <= 52:
                return False
            avatars.add(b[4])
            if not a[3] and b[3]:
                return False  # Keep normal nickname enrichment available.
            if a[3] and b[3] and folded(a[3]) != folded(b[3]):
                conflict = True
    return (
        conflict
        and (max_gap <= 90 or len(avatars) >= 2)
        and len(stamps) >= 2
        and {r[0] for r in fresh} == {"other", "me"}
        and len({r[1] for r in fresh}) >= 5
        and sum(len(r[1]) for r in fresh) >= 60
    )


def compatible(a, b, *, short=False, group=False):
    if a[0] != b[0] or (a[3] and b[3] and folded(a[3]) != folded(b[3])):
        return False
    if a[4] and b[4] and a[4] != b[4]:
        return False
    if group and a[0] == "other" and not ((a[3] and b[3]) or (a[4] and b[4])):
        return False
    return compatible_time(a, b, short=short)


def compatible_time(a, b, *, short):
    if a[5] and b[5] and a[5] != b[5]:
        return False
    if short and not (a[5] and b[5]):
        return bool(
            a[7] and b[7] and abs(a[7] - b[7]) <= 300 and "import" not in (a[6], b[6])
        )
    return True


def distinct_spans(groups, rows, matches):
    """Only a disjoint, uniquely positioned bridge can join multiple segments."""
    spans = []
    for key, _ in matches:
        old = groups[key]
        positions = []
        for shift in range(2 - len(rows), len(old) - 1):
            lo, hi = max(0, shift), min(len(old), shift + len(rows))
            if all(
                message_key(old[i]) == message_key(rows[i - shift])
                for i in range(lo, hi)
            ):
                positions.append((lo - shift, hi - shift))
        if len(positions) != 1:
            return False
        start, end = positions[0]
        if any(start < right and end > left for left, right in spans):
            return False
        spans.append((start, end))
    return True


def _normalized(text):
    return re.sub(
        r"(?<=[一-鿿]) +(?=[一-鿿])",
        "",
        unicodedata.normalize("NFC", text).translate(
            str.maketrans("，。！？：；（）＠", ",.!?:;()@")
        ),
    )


def variant(a, b):
    x, y = a[1], b[1]
    if not x or not y or re.search(r"https?://|www\.", x + y, re.IGNORECASE):
        return False
    if _normalized(x) == _normalized(y):
        return True
    if len(x) != len(y) or max(a[2] or 0, b[2] or 0) > 0.6:
        return False
    differences = [(left, right) for left, right in zip(x, y) if left != right]
    if len(differences) != 1:
        return False
    # A tiny unreadable bubble needs two independent, long flanking anchors.
    if {x, y} == {"0•", "00"}:
        return max(a[2], b[2]) <= 0.31
    # Only known visual confusions. Never relax arbitrary digits, amounts or
    # polarity, or use edit distance to equate unrelated messages.
    left, right = differences[0]
    if len(x) < 5 or any(
        c.isnumeric() or c in "不无未没否非勿别" for c in (left, right)
    ):
        return False
    return any(
        left in chars and right in chars
        for chars in ("才オ", "口ロ", "工エ", "力カ", "夕タ", "日曰", "氵シ")
    )


def _aligned(old, fresh, shift, group):
    start = max(0, shift)
    stop = min(len(old), shift + len(fresh))
    # Long runs can keep growing on alternate frames for several minutes.
    # Require at least one near-simultaneous observation for the wider window.
    gaps = []
    exact = set()
    changed = None
    for i in range(start, stop):
        j = i - shift
        a, b = old[i], fresh[j]
        if (
            not compatible(a, b, group=group)
            or "import" in (a[6], b[6])
            or not a[7]
            or not b[7]
            or abs(a[7] - b[7]) > 600
            or (a[5] and b[5] and a[5] != b[5])
        ):
            return None
        gaps.append(abs(a[7] - b[7]))
        if message_key(a) == message_key(b):
            exact.add(message_key(a)[1].strip())
        elif changed is None and start < i < stop - 1 and variant(a, b):
            changed = j
        else:
            return None
    if len(exact) < 2 or sum(map(len, exact)) < 20:
        return None
    if max(gaps) > 300 and (len(exact) < 5 or min(gaps) > 60):
        return None
    if changed is not None:
        if stop - start == 3 and min(map(len, exact)) < 8:
            return None
        fresh = fresh.copy()
        row = fresh[changed]
        fresh[changed] = (row[0], old[shift + changed][1], *row[2:])
    try:
        result = merge(old, fresh, anchor=shift)
    except ValueError:
        return None
    # Separate segments may have grown alternately. Keep the first observation
    # of each bubble, even if the lower segment number saw its tail later.
    for i in range(start, stop):
        pos = i - min(shift, 0)
        row = result[pos]
        result[pos] = (*row[:7], min(row[7], fresh[i - shift][7]))
    return result


def recent_overlap(groups, fresh, *, group=False):
    """Return a unique (segment, merged rows) or leave ambiguous runs alone."""
    if len(fresh) < 2:
        return None
    found = None
    first = message_key(fresh[0])
    for key, old in groups.items():
        if len(old) < 2:
            continue
        for left, right in ((old, fresh), (fresh, old)):
            if boundary_match(left, right, group=group):
                if found is not None:
                    return None
                common = min((left[-1], right[0]), key=lambda r: r[7])
                found = key, left[:-1] + [common] + right[1:]
        # The first and last overlapping bubbles must both match exactly.
        for shift in range(2 - len(fresh), len(old) - 1):
            if shift >= 0:
                if message_key(old[shift]) != first:
                    continue
            elif message_key(old[0]) != message_key(fresh[-shift]):
                continue
            result = _aligned(old, fresh, shift, group)
            if result is not None:
                if found is not None:
                    return None
                found = key, result
    return found


def boundary_match(a, b, *, group=False):
    """Strict tail/head anchor for two views with just one shared bubble."""
    if min(len(a), len(b)) < 2:
        return False
    x, y = a[-1], b[0]
    if (
        x[:2] != y[:2]
        or len(re.findall(r"\w", x[1])) < 32
        or x[6] != "wechat"
        or y[6] != "wechat"
        or not x[5]
        or x[5] != y[5]
        or not x[7]
        or not y[7]
        or abs(x[7] - y[7]) > 300
        or not compatible(x, y, group=group)
        or (group and x[0] == "other" and not (x[3] and y[3] and x[4] and y[4]))
    ):
        return False
    if any(r[6] == "import" for r in a + b):
        return False
    if any(r[:2] == x[:2] for r in a[:-1] + b[1:]):
        return False
    return not any(r[5] and r[5] > x[5] for r in a[:-1]) and not any(
        r[5] and r[5] < x[5] for r in b[1:]
    )
