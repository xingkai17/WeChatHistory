"""Read only the label directly above a received group bubble."""

import re

import cv2
import numpy as np

from collector.history import ocr
from collector.member_names import folded


def label(strip, scale):
    hits = ocr(
        cv2.resize(strip, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    )
    if len(hits) != 1:
        return None
    text, x, y, w, h, score = hits[0]
    text = text.strip()
    if (
        score < 0.3
        or x * strip.shape[1] > 14
        or x + w > 0.98
        or not 0.28 < y + h / 2 < 0.75
        or not 0.27 < h < 0.94
        or not 1 <= len(text) <= 48
        or text.endswith(("…", "..."))
        or re.fullmatch(r"(?:上午|下午|昨天|今天)?\s*\d{1,2}[:：]\d{2}", text)
    ):
        return None
    return text


def identify(image, y, x):
    if y < 16 or x < 41:
        return None, None
    avatar = image[y - 16 : y + 10, x - 40 : x - 14]
    if avatar.std() < 5:
        return None, None
    tiny = cv2.resize(
        cv2.cvtColor(avatar, cv2.COLOR_BGR2GRAY), (9, 8), interpolation=cv2.INTER_AREA
    )
    bits = tiny[:, 1:] > tiny[:, :-1]
    fingerprint = (
        np.packbits(bits).tobytes().hex()
        if tiny.std() > 10 and 8 <= bits.sum() <= 56
        else None
    )
    if y < 25:
        return None, fingerprint
    gray = cv2.cvtColor(image[y - 25 : y - 3, x - 2 : x + 290], cv2.COLOR_BGR2GRAY)
    # A left-aligned, muted label with space below it, never a preceding bubble.
    if gray[:, :20].min() > 218 or gray.min() < 75 or gray[-2:].min() < 215:
        return None, fingerprint
    strip = cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX)
    name = label(strip, 3)
    other = label(strip, 4)
    if name and other and folded(name) != folded(other):
        return None, None
    if not name or not other:
        # Rescue a single missing read, never arbitrate two conflicting names.
        single = name or other
        if single and len(single) >= 2:
            retry = label(cv2.equalizeHist(strip), 5)
            if retry and folded(single) == folded(retry):
                return single, fingerprint
        return None, fingerprint
    return name, fingerprint
