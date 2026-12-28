"""Windows entry point. No input, navigation, clipboard or desktop capture APIs."""
import argparse
from contextlib import closing
import ctypes
import hashlib
import sqlite3
import sys
import time

import cv2
import numpy as np

from collector.history import boxes, ocr
from collector.passive import HeaderUnavailable, Observer, select_archive, prepare_index, read_header
from collector.previews import Store
from collector.windows.capture import open_stream, normalize, select_window
from collector.windows.layout import locate, preview_rows
from project_paths import DATA


def initialize():
    DATA.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATA / "conversations.sqlite")) as db, db:
        prepare_index(db)


def stable(stream, foreground):
    first = normalize(stream.get(), stream.window.dpi)
    layout = locate(first)
    time.sleep(.35)
    second = normalize(stream.get(), stream.window.dpi)
    if first.shape != second.shape or locate(second) != layout:
        raise ValueError("layout changed")
    if select_window(foreground)[0] != stream.window:
        raise ValueError("window changed")
    # Ignore the blinking caret. Never send the input area to OCR.
    a, b = first[:layout.bottom], second[:layout.bottom]
    if not np.array_equal(a[:layout.top], b[:layout.top]) or np.mean(cv2.absdiff(a,b)>12) > .002:
        raise ValueError("moving")
    return second, layout


class Reader:
    def __init__(self):
        self.observer = Observer()
        self.key = self.side = None

    def sample(self, frame, layout, store, check, valid):
        body = layout.body(frame)
        header = layout.header(frame)
        key = (hashlib.sha256(header).digest(), hashlib.sha256(body).digest())
        if check or self.key != key:
            name, members, marker = read_header(header)
            if check:
                print("标题可识别，文字气泡候选数", len(boxes(body)))
                return
            if not valid():
                raise ValueError("changed during OCR")
            if self.key is None or self.key[0] != key[0]:
                self.observer = Observer()
            if self.observer.save_page(name, members, marker, body):
                self.key = key
        side = hashlib.sha256(frame[layout.top:, :layout.left].tobytes()).digest()
        if self.side != side:
            rows = preview_rows(frame, layout, ocr)
            if not valid():
                raise ValueError("window changed")
            store.write("sidebar", rows)
            self.side = side


def monitor(args, store=None):
    stream = None
    reader = Reader()
    end = time.monotonic() + (15 if args.check else args.hours*3600)
    last = None
    stop_file = DATA / "passive.stop"
    try:
        while time.monotonic() < end and (args.check or not stop_file.exists()):
            window, state = select_window(args.foreground)
            if stream and (window != stream.window or stream.closed):
                stream.close()
                stream = None
                reader = Reader()
            if window:
                try:
                    if stream is None:
                        stream = open_stream(window)
                        time.sleep(.6)
                    frame, layout = stable(stream, args.foreground)
                    reader.sample(frame, layout, store, args.check,
                                  lambda: select_window(args.foreground)[0] == window)
                    if args.check:
                        return
                except HeaderUnavailable as exc:
                    reader=Reader()
                    state=exc.status
                except (ValueError, cv2.error, RuntimeError, OSError, sqlite3.Error) as exc:
                    state = "unstable"
                    if state != last:
                        print("检查浅色布局、输入区分隔线、窗口稳定性和 OCR 环境", type(exc).__name__)
            if state != last:
                print("微信窗口", state, flush=True)
                last = state
            if store:
                store.write("window", [], state)
            time.sleep(2)
        if args.check:
            raise SystemExit("自检未通过，请保持单个微信主窗口可见并打开有文字的会话。")
    finally:
        if stream:
            stream.close()
        if store:
            store.write("window", [], "stopped")


def main():
    parser = argparse.ArgumentParser(description="Windows 微信纯被动采集")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="只验证窗口和气泡，不写入档案")
    modes.add_argument("--stop", action="store_true", help="请求停止采集")
    modes.add_argument("--init", action="store_true", help="只初始化档案")
    parser.add_argument("--foreground", action="store_true", help="仅微信在前台时采集")
    parser.add_argument("--hours", type=int, default=1, choices=range(1,25))
    args = parser.parse_args()
    if sys.platform != "win32" or sys.getwindowsversion().build < 18362:
        parser.error("需要 Windows 10 1903 或更高版本")
    if args.stop:
        if DATA.is_dir():
            (DATA / "passive.stop").touch()
        return
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    if args.check:
        monitor(args)
        return
    initialize()
    if args.init:
        return
    import msvcrt
    with (DATA / "passive.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise SystemExit("被动采集已运行") from None
        (DATA / "passive.stop").unlink(missing_ok=True)
        store = Store(select_archive())
        store.write("notification", [], "unsupported")
        monitor(args, store)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
