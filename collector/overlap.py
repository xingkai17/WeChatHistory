"""Conservative fallback for overlapping OCR views of a single conversation."""

from collector.history import merge, message_key


def _variant(a, b):
    x, y = a[1], b[1]
    if len(x) != len(y) or max(a[2], b[2]) > 0.6:
        return False
    differences = [(left, right) for left, right in zip(x, y) if left != right]
    if len(differences) != 1:
        return False
    # A tiny unreadable bubble needs two independent, long flanking anchors.
    if {x, y} == {"0•", "00"}:
        return max(a[2], b[2]) <= 0.31
    # Only known visual confusions. Never relax arbitrary digits, amounts or
    # polarity, or use edit distance to equate unrelated messages.
    return len(x) >= 5 and set(differences[0]) == {"才", "オ"}


def _aligned(old, fresh, shift):
    start = max(0, shift)
    stop = min(len(old), shift + len(fresh))
    # Long runs can keep growing on alternate frames for several minutes.
    # Require at least one near-simultaneous observation for the wider window.
    gaps = []
    exact = set()
    variant = None
    for i in range(start, stop):
        j = i - shift
        a, b = old[i], fresh[j]
        if (
            a[0] != b[0]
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
        elif variant is None and start < i < stop - 1 and _variant(a, b):
            variant = j
        else:
            return None
    if len(exact) < 2 or sum(map(len, exact)) < 20:
        return None
    if max(gaps) > 300 and (len(exact) < 5 or min(gaps) > 60):
        return None
    if variant is not None:
        if stop - start == 3 and min(map(len, exact)) < 8:
            return None
        fresh = fresh.copy()
        row = fresh[variant]
        fresh[variant] = (row[0], old[shift + variant][1], *row[2:])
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


def recent_overlap(groups, fresh):
    """Return a unique (segment, merged rows) or leave ambiguous runs alone."""
    if len(fresh) < 2:
        return None
    found = None
    first = message_key(fresh[0])
    for key, old in groups.items():
        if len(old) < 2:
            continue
        # The first and last overlapping bubbles must both match exactly.
        for shift in range(2 - len(fresh), len(old) - 1):
            if shift >= 0:
                if message_key(old[shift]) != first:
                    continue
            elif message_key(old[0]) != message_key(fresh[-shift]):
                continue
            result = _aligned(old, fresh, shift)
            if result is not None:
                if found is not None:
                    return None
                found = key, result
    return found
