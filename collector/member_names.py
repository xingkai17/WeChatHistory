"""Group-local display names. Only direct OCR readings teach the lookup."""

import re
import string
import unicodedata
from collections import Counter

_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def folded(name):
    return (
        unicodedata.normalize("NFC", name or "").replace("\u200b", "").translate(_LOWER)
    )


def resolve_members(messages):
    # Rebuild for each conversation. Never persist guesses as OCR evidence.
    def fingerprint(key):
        if key and re.fullmatch("[0-9a-f]{16}", key):
            bits = int(key, 16)
            if 12 <= bits.bit_count() <= 52:
                return bits
        return None

    counts = Counter()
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
                counts[key] += 1

    samples = {k: fingerprint(k) for k in known}
    variants = {}
    for msg in messages:
        key = msg.pop("avatar_key", None)
        if msg["sender"] != "other":
            continue
        name = msg.get("nickname")
        candidates = known.get(key, set())
        bits = fingerprint(key)
        if not name and not candidates and bits is not None:
            near = [
                k
                for k, v in samples.items()
                if v is not None and (bits ^ v).bit_count() <= 2
            ]
            votes = set().union(*(known[k] for k in near))
            if len(votes) == 1 and sum(counts[k] for k in near) >= 2:
                # A tie between different avatar variants must not collapse
                # two members sharing a nickname.
                nearest = min(near, key=lambda k: (bits ^ samples[k]).bit_count())
                if all((samples[nearest] ^ samples[k]).bit_count() <= 2 for k in near):
                    key = nearest
                    candidates = votes
                    msg["avatar_evidence"] = sum(counts[k] for k in near)
        if not name and len(candidates) == 1:
            name = spelling[next(iter(candidates))]
            msg["avatar_match"] = True
        if name:
            norm = folded(name)
            msg["nickname"] = spelling[norm]
            if key:
                seen = variants.setdefault(norm, {})
                msg["variant"] = seen.setdefault(key, len(seen) + 1)
