"""Passive Windows Graphics Capture. Only an explicitly selected HWND is valid."""
import ctypes
from dataclasses import dataclass
from threading import Lock

import cv2
import numpy as np


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    dpi: int


def is_main(exe, title, cls, width, height):
    return (exe.casefold() in {"weixin.exe", "wechat.exe"}
            and title.strip().casefold() in {"微信", "wechat", "weixin"}
            and (cls.startswith("Qt") or cls == "WeChatMainWndForPC")
            and width >= 700 and height >= 440)


def unlocked():
    # Read the input desktop name without switching desktops or requesting input.
    from ctypes import wintypes as w
    u = ctypes.windll.user32
    u.OpenInputDesktop.restype = w.HANDLE
    handle = u.OpenInputDesktop(0, False, 1)  # DESKTOP_READOBJECTS
    if not handle:
        return False
    try:
        name = ctypes.create_unicode_buffer(256)
        needed = w.DWORD()
        ok = u.GetUserObjectInformationW(w.HANDLE(handle), 2, name, ctypes.sizeof(name),
                                         ctypes.byref(needed))
        return bool(ok and name.value.casefold() == "default")
    finally:
        u.CloseDesktop(w.HANDLE(handle))


def select_window(foreground_only=False):
    import psutil
    import win32gui as gui
    import win32process
    import pywintypes
    if not unlocked():
        return None, "locked"
    found = []
    def inspect(hwnd, _):
        try:
            if not gui.IsWindowVisible(hwnd) or gui.IsIconic(hwnd) or gui.GetWindow(hwnd, 4):
                return
            cls = gui.GetClassName(hwnd)
            if not (cls.startswith("Qt") or cls == "WeChatMainWndForPC"):
                return
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            dpi = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd))
            _, _, width, height = gui.GetClientRect(hwnd)
            if dpi and is_main(psutil.Process(pid).name(), gui.GetWindowText(hwnd),
                               cls, width*96/dpi, height*96/dpi):
                found.append(Window(hwnd, pid, dpi))
        except (psutil.Error, pywintypes.error, OSError):
            return
    gui.EnumWindows(inspect, None)
    if len(found) != 1:
        return None, "unavailable"
    active = gui.GetForegroundWindow() == found[0].hwnd
    if foreground_only and not active:
        return None, "paused"
    return found[0], "foreground" if active else "background"


class Stream:
    """Retain only the latest frame. The native buffer expires after the callback."""
    def __init__(self, window):
        from windows_capture import WindowsCapture
        if not window.hwnd:
            raise ValueError("missing HWND")
        self.window = window
        self.lock = Lock()
        self.latest = None
        self.closed = False
        # Windows 10 builds before 2004 lack the cursor setting.
        import sys
        cursor = False if sys.getwindowsversion().build >= 19041 else None
        self.source = WindowsCapture(window_hwnd=window.hwnd, cursor_capture=cursor)

        @self.source.event
        def on_frame_arrived(frame, capture_control):
            with self.lock:
                if self.closed:
                    return
                if frame.width * frame.height > 20000000:
                    self.latest = None
                    return
                self.latest = frame.frame_buffer.copy()

        @self.source.event
        def on_closed():
            with self.lock:
                self.closed = True
                self.latest = None

        self.control = self.source.start_free_threaded()

    def get(self):
        with self.lock:
            if self.closed or self.latest is None:
                raise ValueError("no frame")
            return self.latest

    def close(self):
        with self.lock:
            self.closed = True
            self.latest = None
        if not self.control.is_finished():
            self.control.stop()


def normalize(raw, dpi):
    if (raw.ndim != 3 or raw.shape[2] != 4 or not raw[:, :, 3].any()
            or not 72 <= dpi <= 480):
        raise ValueError("empty capture")
    image = cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR)
    if dpi != 96:
        image = cv2.resize(image, None, fx=96/dpi, fy=96/dpi, interpolation=cv2.INTER_AREA)
    if image.shape[0] < 440 or image.shape[1] < 700 or image.std() < 2:
        raise ValueError("invalid frame")
    return image
