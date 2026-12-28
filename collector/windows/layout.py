"""Locate separators in a light, DPI-normalized Weixin 4.x client."""
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class Layout:
    left: int
    top: int
    bottom: int

    def header(self, frame):
        # Windows caption buttons occupy the upper right, above the chat menu.
        return frame[max(2, self.top-49):self.top-2, self.left+3:-140].copy()

    def body(self, frame):
        chat = frame[self.top+2:self.bottom-2, self.left+5:-14].copy()
        # Some Windows themes put white bubbles on light grey. Map only
        # neutral fills into the palette expected by the shared bubble detector.
        neutral = np.ptp(chat, axis=2) <= 3
        shade = chat[:, :, 0]
        if np.median(shade) <= 247:
            white = neutral & (shade >= 252)
            chat[neutral & (shade >= 225)] = 249
            chat[white] = 236
        return chat


def separators(gray, start, stop):
    # Flat, thin horizontal lines with a lighter background on both sides.
    strip = gray[:, -380:-60].astype(np.int16)
    levels = np.median(strip, axis=1)
    flat = np.mean(np.abs(strip-levels[:, None]) <= 3, axis=1) > .96
    for y in range(start, stop):
        if (flat[y] and 175 <= levels[y] <= 248
                and min(levels[y-3], levels[y+3]) >= levels[y]+3):
            yield y


def locate(frame):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    if w < 700 or h < 440:
        raise ValueError("small window")
    if np.median(gray[80:-40, -370:-40]) < 218:
        raise ValueError("dark or obscured chat")
    for top in separators(gray, 43, 94):
        # Trace the header rule leftwards to its meeting point with the list.
        row = gray[top].astype(np.int16)
        limit = min(w-395, 560)
        changes = np.flatnonzero(abs(row[:limit]-np.median(row[-380:-60])) > 4)
        if not len(changes) or changes[-1] < 186:
            continue
        left = int(changes[-1])+1
        if left >= limit or w-left < 410:
            continue
        for bottom in separators(gray, max(top+165, int(h*.42)), h-68):
            band = gray[bottom, left+12:-35].astype(np.int16)
            if np.mean(abs(band-np.median(band)) < 4) < .96:
                continue
            # The input divider must start at the same sidebar, not at a
            # card or attachment in the middle of the conversation.
            if np.mean(abs(gray[bottom, left-60:left-5].astype(int)-np.median(band)) < 3) > .9:
                continue
            return Layout(left, top, bottom)
    raise ValueError("missing header or input divider")


def preview_rows(frame, layout, recognize):
    from collector.previews import sidebar
    # Crop below the search field. Normalize the list text origin and avatar
    # position using the timestamped row geometry of the Windows client.
    side = frame[:, :layout.left].copy()
    side[:layout.top] = 245
    side[:, :60] = 245
    hits = recognize(cv2.resize(side, None, fx=2, fy=2))
    return sidebar(side, hits, windows=True)
