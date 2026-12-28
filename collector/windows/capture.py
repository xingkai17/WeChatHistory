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


class ClientStream:
    """Read only the selected client area when WGC cannot initialize."""
    def __init__(self, window):
        self.window = window
        self.closed = False

    def close(self):
        self.closed = True

    def get(self):
        import win32gui as gui
        import win32process
        import struct
        from contextlib import ExitStack
        from ctypes import wintypes as w
        hwnd = self.window.hwnd
        if self.closed or not hwnd or gui.IsIconic(hwnd) or not gui.IsWindowVisible(hwnd):
            raise ValueError("no visible client")
        if win32process.GetWindowThreadProcessId(hwnd)[1] != self.window.pid:
            raise ValueError("changed PID")
        affinity = w.DWORD()
        u = ctypes.windll.user32
        if not u.GetWindowDisplayAffinity(w.HWND(hwnd), ctypes.byref(affinity)) or affinity.value:
            raise ValueError("protected or unknown window")
        _, _, width, height = gui.GetClientRect(hwnd)
        if not 0 < width*height <= 20000000 or u.IsHungAppWindow(w.HWND(hwnd)):
            raise ValueError("invalid window")
        with ExitStack() as stack:
            handle = gui.GetDC(hwnd)
            stack.callback(gui.ReleaseDC, hwnd, handle)
            # A top-down 32-bit DIB avoids device-specific bitmap row order,
            # colour depth and padding on remote or software displays.
            gdi = ctypes.windll.gdi32
            gdi.CreateCompatibleDC.restype = w.HDC
            gdi.CreateDIBSection.restype = w.HANDLE
            gdi.SelectObject.restype = w.HANDLE
            header = struct.pack("<IiiHH6I", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
            pixels = ctypes.c_void_p()
            bitmap = gdi.CreateDIBSection(w.HDC(handle), header, 0, ctypes.byref(pixels), None, 0)
            if not bitmap:
                raise OSError("cannot create client bitmap")
            stack.callback(gdi.DeleteObject, w.HANDLE(bitmap))
            target = gdi.CreateCompatibleDC(w.HDC(handle))
            if not target:
                raise OSError("cannot create drawing context")
            stack.callback(gdi.DeleteDC, w.HDC(target))
            previous = gdi.SelectObject(w.HDC(target), w.HANDLE(bitmap))
            if not previous:
                raise OSError("cannot select bitmap")
            stack.callback(gdi.SelectObject, w.HDC(target), w.HANDLE(previous))
            if not u.PrintWindow(w.HWND(hwnd), w.HDC(target), 3):
                raise ValueError("client capture failed")
            gdi.GdiFlush()
            data = ctypes.string_at(pixels, width * height * 4)
        image = np.frombuffer(data, np.uint8).reshape(height, width, 4).copy()
        image[:, :, 3] = 255  # GDI returns BGRX, no alpha channel.
        return image


def open_stream(window):
    if not window.hwnd:
        raise ValueError("missing HWND")
    try:
        return Stream(window)
    except Exception as exc:
        # The native binding raises a plain Exception when the OS lacks WGC.
        # Do not retry a denied capture or a blank frame with a different API.
        if "Failed to convert item to `GraphicsCaptureItem`" not in str(exc):
            raise RuntimeError("Windows Graphics Capture unavailable") from exc
        print("Windows Graphics Capture 初始化失败，检查窗口保护状态后尝试客户区截图。")
        return ClientStream(window)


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
