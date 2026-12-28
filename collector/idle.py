"""Bounded foreground history backfill during physical inactivity only."""

import hashlib
import subprocess
import time

import cv2
import numpy as np

from collector.history import BIN, allowed, capture, ocr, offset


class Paused(Exception):
    pass


def candidates(frame, edge):
    if not 230 <= edge <= 480 or frame.shape[0] < 500:
        return []
    side = frame[:, :edge]
    fields = ocr(cv2.resize(side, None, fx=2, fy=2))
    titles = []
    for text, x, y, w, h, c in fields:
        left = x * edge
        top = round(y * len(side))
        if 111 <= left <= 127 and 13.5 < h * len(side) < 22 and top >= 60 and c >= 0.29:
            titles.append((top, text))
    result = []
    for top, text in sorted(titles):
        # A row title is aligned with the top of a 36 point avatar.
        if top + 44 >= len(side) or text.startswith(
            (
                "订阅号消息",
                "折叠的群聊",
                "微信团队",
                "服务通知",
                "公众号",
                "聊天记录",
                "通讯录",
            )
        ):
            continue
        avatar = side[top : top + 33, 73:106]
        if avatar.std() < 6 or side[top - 9 : top - 3, 75:91].std() > 10:
            continue
        b, g, r = cv2.split(side[top - 13 : top + 10, 95:116].astype(np.int16))
        if np.count_nonzero((r > 180) & (r - g > 55) & (r - b > 40)) >= 4:
            continue
        key = hashlib.sha256(
            text.encode() + cv2.resize(avatar, (8, 8)).tobytes()
        ).digest()
        result.append((top + 16, key))
    return result


class Sweep:
    def __init__(self, stop, until, *, contact_cards=False):
        self.contact_cards = contact_cards
        self.stop = stop
        self.until = until
        self.wid = None
        self.visited = set()

    def check(self):
        if (
            self.stop.exists()
            or time.monotonic() >= self.until
            or not allowed("unattended")
            or not allowed("visible")
        ):
            raise Paused("active or unavailable")

    def frame(self):
        self.check()
        wid, frame = capture()
        self.check()
        if self.wid is not None and self.wid != wid:
            raise Paused("window changed")
        self.wid = wid
        return frame

    def act(self, frame, action, y=0, x=None):
        self.check()
        args = [
            BIN,
            "backfill",
            self.wid,
            str(frame.shape[1]),
            str(frame.shape[0]),
            action,
            str(y),
        ]
        if x is not None:
            args.append(str(x))
        if subprocess.run(args, check=False, timeout=8).returncode:
            raise Paused("input guard")
        time.sleep(0.8)

    def history(self, frame):
        from collector.contact_card import inspect
        from collector.passive import Observer, title, viewport

        observer = Observer()
        verified = None
        attempted = False
        original = title(frame)[:2]
        for page in range(30):
            self.check()
            if title(frame)[:2] != original:
                raise Paused("conversation changed")
            if self.contact_cards and not attempted:
                from collector.contact_card import avatar

                header = title(frame)
                if header[2] is None and avatar(viewport(frame, header[1]), header[1]):
                    attempted = True
                    verified = inspect(self, frame, header)
                    frame = self.frame()
                    if title(frame) != header:
                        raise Paused("contact changed")
            observer.sample(self.wid, frame, contact=verified)
            if observer.last is None:
                raise Paused("modal")
            if page == 29:
                break
            check = self.frame()
            if title(check)[:2] != original or not np.array_equal(
                viewport(check, original[1]), observer.last
            ):
                raise Paused("screen changed")
            self.act(check, "older")
            frame = self.frame()
            if title(frame)[:2] != original:
                raise Paused("conversation changed")
            if offset(viewport(frame, original[1]), observer.last) == 0:
                break
        print("idle history pages", page + 1, flush=True)

    def run(self):
        from collector.passive import title

        if self.stop.exists() or not allowed("idle") or not allowed("unattended"):
            raise Paused("not idle")
        if not allowed("visible"):
            if subprocess.run(
                ["open", "-b", "com.tencent.xinWeChat"], timeout=8, check=False
            ).returncode:
                raise Paused("activation unavailable")
            time.sleep(0.8)
        frame = self.frame()
        edge = title(frame)[1]
        if not 230 <= edge <= 480:
            raise Paused("unknown sidebar")
        for _ in range(10):
            frame = self.frame()
            if title(frame)[1] != edge:
                raise Paused("layout changed")
            targets = candidates(frame, edge)
            if not targets:
                raise Paused("no eligible rows")
            for y, key in targets:
                if key in self.visited:
                    continue
                check = self.frame()
                if title(check)[1] != edge or (y, key) not in candidates(check, edge):
                    raise Paused("sidebar changed")
                self.visited.add(key)
                self.act(check, "select", y)
                now = self.frame()
                if title(now)[1] != edge:
                    raise Paused("unexpected layout")
                # A successful selection highlights the row outside the avatar.
                if np.median(now[y - 6 : y + 6, 64:69, 1]) > 205:
                    print("idle selection unconfirmed", flush=True)
                    continue
                try:
                    self.history(now)
                except ValueError:
                    print("idle skipped uncertain frame", flush=True)
            before = self.frame()
            if title(before)[1] != edge:
                raise Paused("layout changed")
            self.act(before, "list")
            after = self.frame()
            if np.array_equal(before[55:, 70:110], after[55:, 70:110]):
                break
        print("idle completed", len(self.visited), flush=True)
