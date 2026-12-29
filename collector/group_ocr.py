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
        .translate(str.maketrans("組側業樓棟項運營", "组侧业楼栋项运营"))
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


VERIFIED = "已核实群名识别差异"


def related(a, b):
    """Only look for evidence, never equate groups on spelling alone."""
    a, b = (title_key(s.removeprefix("群聊·")) for s in (a, b))
    return a == b or (
        len(a) == len(b) >= 8
        and a[:-1] == b[:-1]
        and all(
            "一" <= s[-1] <= "鿿" and s[-1] not in "一二三四五六七八九十"
            for s in (a, b)
        )
    )


def bridge(left, right):
    """Three boundary messages need two independently corroborated speakers."""
    people = {}
    texts = set()
    for a, b in zip(left, right):
        if min(len(a), len(b)) < 7 or a[0] != b[0] or "import" in (a[6], b[6]):
            return False
        if a[5] and b[5] and a[5] != b[5]:
            return False
        text = unicodedata.normalize("NFC", a[1]).translate(_PUNCT)
        if text != unicodedata.normalize("NFC", b[1]).translate(_PUNCT):
            return False
        texts.add(text.strip())
        if a[0] == "me":
            continue
        if not a[3] or a[3].casefold() != (b[3] or "").casefold():
            return False
        if not all(
            k and re.fullmatch("[0-9a-f]{16}", k) and 12 <= int(k, 16).bit_count() <= 52
            for k in (a[4], b[4])
        ):
            return False
        if (int(a[4], 16) ^ int(b[4], 16)).bit_count() > 4:
            return False
        if people.setdefault(a[3].casefold(), (a[4], b[4])) != (a[4], b[4]):
            return False
    return (
        len(texts) == 3
        and sum(map(len, texts)) >= 24
        and sum(len(t) >= 8 for t in texts) >= 2
        and len(people) >= 2
        and all(len(set(keys)) == len(people) for keys in zip(*people.values()))
    )


_PUNCT = str.maketrans("，。！？：；（）＠", ",.!?:;()@")


def unique_span(rows, span):
    def key(row):
        return row[0], unicodedata.normalize("NFC", row[1]).translate(_PUNCT)

    pattern = list(map(key, span))
    keys = list(map(key, rows))
    return sum(keys[i : i + 3] == pattern for i in range(len(keys) - 2)) == 1


def alignment(groups, fresh, *, allow_bridge=True):
    if len(fresh) < 4:
        return None
    candidates = []
    for key, old in groups.items():
        if len(old) < 4:
            continue
        if allow_bridge:
            for shift in (len(old) - 3, 3 - len(fresh)):
                left = old[max(0, shift) :][:3]
                right = fresh[max(0, -shift) :][:3]
                if (
                    bridge(left, right)
                    and unique_span(old, left)
                    and unique_span(fresh, right)
                ):
                    candidates.append((key, shift))
                    if len(candidates) > 1:
                        return None
        # The two viewports must agree throughout their entire overlap.
        for shift in range(4 - len(fresh), len(old) - 3):
            start, end = max(0, shift), min(len(old), shift + len(fresh))
            if evidence(zip(old[start:end], fresh[start - shift : end - shift])):
                candidates.append((key, shift))
                if len(candidates) > 1:
                    return None
    return candidates[0] if candidates else None


def verified_views(db, root, target, title, views):
    """Same evidence policy on first sighting and later reconciliation."""
    canonical = db.execute(
        "SELECT title FROM conversations WHERE id=?", (target,)
    ).fetchone()[0]
    same = title_key(canonical) == title_key(title)
    old = history(root, target)
    return bool(views) and all(
        not any(len(r) >= 7 and r[6] == "import" for r in rows)
        and alignment(old, rows, allow_bridge=same)
        for rows in views
    )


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
        if old.startswith("群聊·") and related(old, title)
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
