"""Strong, unambiguous group anchors for OCR variants. Keep original text."""

import re
import sqlite3
import unicodedata
from contextlib import closing


def compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def title_key(title):
    return (
        compact(title)
        .casefold()
        .replace("組", "组")
        .translate(str.maketrans("‐‑–—−", "-----"))
    )


def history(root, key):
    path = root / ("watch-" + key) / "history.sqlite"
    if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
        return {}
    groups = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        fields = {r[1] for r in db.execute("PRAGMA table_info(messages)")}
        if (
            not {"avatar_key", "nickname", "message_at", "time_source", "captured_at"}
            <= fields
        ):
            return {}
        for segment, *row in db.execute(
            "SELECT segment,sender,body,confidence,nickname,avatar_key,message_at,"
            "time_source,captured_at FROM messages ORDER BY segment,seq"
        ):
            groups.setdefault(segment, []).append(tuple(row))
    return groups


def evidence(pairs):
    exact, avatars = set(), set()
    fuzzy = 0
    for position, (a, b) in enumerate(pairs):
        if min(len(a), len(b)) < 5 or a[0] != b[0]:
            return False
        if a[3] and b[3] and a[3].casefold() != b[3].casefold():
            return False
        if min(len(a), len(b)) >= 7 and a[6] == b[6] == "wechat" and a[5] != b[5]:
            return False
        if a[4] and b[4]:
            if a[4] != b[4]:
                return False
            if (
                a[0] == "other"
                and re.fullmatch("[0-9a-f]{16}", a[4])
                and 12 <= int(a[4], 16).bit_count() <= 52
            ):
                avatars.add(a[4])
        x, y = compact(a[1]), compact(b[1])
        if x == y:
            exact.add(x)
        else:
            # A cropped first bubble may have one spurious OCR glyph.
            if (
                position
                or a[3]
                or b[3]
                or min(len(x), len(y)) < 16
                or abs(len(x) - len(y)) != 1
            ):
                return False
            longer, shorter = sorted((x, y), key=len, reverse=True)
            pos = next(
                (i for i, c in enumerate(shorter) if c != longer[i]), len(shorter)
            )
            if (
                not (a[4] and a[4] == b[4])
                or longer[pos] in "不未没否无非0123456789"
                or longer[pos + 1 :] != shorter[pos:]
            ):
                return False
            fuzzy += 1
    return (
        len(exact) >= (5 if fuzzy else 3)
        and sum(map(len, exact)) >= 28
        and len(avatars) >= 2
    )


def alignment(groups, fresh):
    if len(fresh) < 4:
        return None
    candidates = []
    for key, old in groups.items():
        if len(old) < 4:
            continue
        # The two viewports must agree throughout their entire overlap.
        for shift in range(4 - len(fresh), len(old) - 3):
            start, end = max(0, shift), min(len(old), shift + len(fresh))
            if evidence(zip(old[start:end], fresh[start - shift : end - shift])):
                candidates.append((key, shift))
                if len(candidates) > 1:
                    return None
    return candidates[0] if candidates else None


def compatible(size, kind, members, marker):
    return (
        size == members
        and bool(members)
        and not (kind and marker and (kind == "plain") != (marker == "plain"))
    )


def variants(db, title):
    return [
        (key, n, kind)
        for key, old, n, kind in db.execute(
            "SELECT id,title,members,wecom FROM conversations JOIN group_info USING(id)"
        )
        if title_key(old) == title_key(title)
    ]


def known_single(groups, row):
    if not (
        row[3]
        and row[4]
        and row[5]
        and row[6] == "wechat"
        and len(compact(row[1])) >= 10
    ):
        return False
    return (
        sum(
            old[0] == row[0]
            and old[3:7] == row[3:7]
            and compact(old[1]) == compact(row[1])
            for rows in groups.values()
            for old in rows
        )
        == 1
    )
