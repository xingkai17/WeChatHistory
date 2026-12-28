"""Group-local display names. Only direct OCR readings teach the lookup."""

import string

_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def folded(name):
    return (name or "").translate(_LOWER)


def resolve_members(messages):
    # Rebuild for each conversation. Never persist guesses as OCR evidence.
    known = {}
    spelling = {}
    for msg in messages:
        name = msg.get("nickname")
        key = msg.get("avatar_key")
        if name and msg["sender"] == "other":
            norm = folded(name)
            spelling.setdefault(norm, name)
            if key:
                known.setdefault(key, set()).add(norm)

    variants = {}
    for msg in messages:
        key = msg.pop("avatar_key", None)
        if msg["sender"] != "other":
            continue
        name = msg.get("nickname")
        candidates = known.get(key, set())
        if not name and len(candidates) == 1:
            name = spelling[next(iter(candidates))]
            msg["avatar_match"] = True
        if name:
            norm = folded(name)
            msg["nickname"] = spelling[norm]
            if key:
                seen = variants.setdefault(norm, {})
                msg["variant"] = seen.setdefault(key, len(seen) + 1)
