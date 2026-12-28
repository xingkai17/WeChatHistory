"""Read a newly opened contact card only during authorized idle traversal."""

import hashlib
import json
import re
import subprocess

import cv2
import numpy as np

from collector.history import BIN, boxes, ocr


def identifier(lines):
    # Trust only the labelled field, not nicknames, mobile numbers or arbitrary IDs.
    found = set()
    for text, x, y, w, h, c in lines:
        if c < 0.3:
            continue
        field = re.fullmatch(
            r"(?:微\s*信\s*号|WeChat\s*ID)\s*[:：]\s*(.*)", text.strip(), re.IGNORECASE
        )
        if not field:
            continue
        value = field[1]
        if not value:
            aligned = [
                t.strip()
                for t, l, top, _, height, score in lines
                if score >= 0.3
                and x + w - 0.01 <= l <= x + w + 0.12
                and abs(top + height / 2 - y - h / 2) < min(height, h) * 0.55
            ]
            if len(aligned) != 1:
                continue
            value = aligned[0]
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{5,19}", value):
            found.add(value)
    return found.pop() if len(found) == 1 else None


def read_card(first, second):
    values = [
        identifier(
            ocr(cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC))
        )
        for img, k in [(first, 2), (second, 3)]
    ]
    if not values[0] or values[0] != values[1]:
        return None
    return hashlib.sha256(("wechat-contact:" + values[0]).encode()).hexdigest()


def popups():
    return {
        n for n, _, _ in json.loads(subprocess.check_output([BIN, "popups"], timeout=8))
    }


def snapshot(number):
    data = subprocess.check_output([BIN, "card", str(number)], timeout=10)
    return cv2.imdecode(np.frombuffer(data, np.uint8), 1)


def avatar(image, left):
    for y, x, _, _, sender in boxes(image):
        if sender == "other" and 52 <= x <= 71:
            return left + 5 + x - 28, 54 + y + 17
    return None


def inspect(sweep, frame, header):
    from collector.idle import Paused
    from collector.passive import dialog_visible, extras, title, viewport

    if header[2] is not None or header[0].startswith("群聊·"):
        return None
    image = viewport(frame, header[1])
    point = avatar(image, header[1])
    if not point or dialog_visible(extras(image)):
        return None
    before = popups()
    if before:
        raise Paused("another profile window visible")
    check = sweep.frame()
    if title(check) != header or not np.array_equal(viewport(check, header[1]), image):
        raise Paused("avatar changed")
    sweep.act(check, "avatar", point[1], point[0])
    sweep.check()
    opened = popups() - before
    if len(opened) > 1:
        raise Paused("ambiguous profile windows")
    if not opened:
        now = sweep.frame()
        if title(now) != header:
            raise Paused("unexpected profile")
        changed = np.max(cv2.absdiff(frame, now), axis=2) > 20
        x, y, w, h = cv2.boundingRect(changed.astype(np.uint8))
        if w < 10 and h < 10:
            print("profile not opened", flush=True)
            return None
        if not (
            210 <= w <= 500
            and 115 <= h <= 680
            and x <= point[0] + 80
            and y <= point[1] + 80
        ):
            raise Paused("unrecognized overlay")
        again = sweep.frame()
        if not np.array_equal(now[y : y + h, x : x + w], again[y : y + h, x : x + w]):
            raise Paused("unstable overlay")
        token = read_card(now[y : y + h, x : x + w], again[y : y + h, x : x + w])
    else:
        number = opened.pop()
        token = read_card(snapshot(number), snapshot(number))
    sweep.act(frame, "dismiss")
    after = sweep.frame()
    if (
        popups() - before
        or title(after) != header
        or not np.array_equal(viewport(after, header[1]), image)
    ):
        raise Paused("profile not cleared")
    print("profile verified" if token else "profile unavailable", flush=True)
    return token
