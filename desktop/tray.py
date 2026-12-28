"""User-controlled desktop launcher. Login starts only the menu."""

import os
import plistlib
import sqlite3
import subprocess
import sys
import time
import webbrowser
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

from project_paths import DATA, PROJECT

WIN = sys.platform == "win32"
LABEL = "local.wechathistory.tray"
PLIST = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
URL = "http://127.0.0.1:18765/"


def login(enabled=None):
    if WIN:
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
        ) as key:
            command = subprocess.list2cmdline(
                [
                    str(Path(sys.executable).with_name("pythonw.exe")),
                    "-E",
                    "-s",
                    str(PROJECT / "desktop" / "start.py"),
                ]
            )
            if enabled:
                winreg.SetValueEx(key, LABEL, 0, winreg.REG_SZ, command)
            try:
                current = winreg.QueryValueEx(key, LABEL)[0]
                if enabled is False:
                    winreg.DeleteValue(key, LABEL)
                    return False
                return current == command
            except FileNotFoundError:
                return False
    if enabled:
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        PLIST.write_bytes(
            plistlib.dumps(
                {
                    "Label": LABEL,
                    "RunAtLoad": True,
                    "WorkingDirectory": str(PROJECT),
                    "ProgramArguments": [sys.executable, "-E", "-s", "-m", "desktop.tray"],
                }
            )
        )
    elif enabled is False:
        PLIST.unlink(missing_ok=True)
    return PLIST.is_file()


def busy(path):
    with path.open("a+b") as f:
        try:
            if WIN:
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        return False


def viewer_ready():
    with closing(HTTPConnection("127.0.0.1", 18765, timeout=0.6)) as conn:
        try:
            conn.request("GET", "/")
            res = conn.getresponse()
            return res.status == 200 and b"WeChatHistory" in res.read(4096)
        except OSError:
            return False


def launch(*args):
    return subprocess.Popen(
        [sys.executable, "-X", "utf8", "-u", *args],
        cwd=PROJECT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if WIN else 0,
    )


class Controller:
    def __init__(self):
        self.worker = self.viewer = None
        self.notice = "只管理本托盘启动的进程"

    @staticmethod
    def alive(proc):
        return proc is not None and proc.poll() is None

    def start(self):
        if self.alive(self.worker) or busy(DATA / "passive.lock"):
            self.notice = "已有采集器运行，未重复启动"
            return
        self.worker = launch(
            "-m", "collector.windows" if WIN else "collector.combined", "--hours", "24"
        )
        self.notice = "采集最长 24 小时，查看覆盖页确认入库"

    def stop(self):
        if self.alive(self.worker):
            (DATA / "passive.stop").touch()
            self.notice = "已请求停止，等待当前识别结束"

    def open(self, fragment=""):
        if not viewer_ready() and not self.alive(self.viewer):
            self.viewer = launch("viewer.py")
        for _ in range(25):
            if viewer_ready():
                webbrowser.open(URL + fragment)
                return
            time.sleep(0.15)
        self.notice = "查看服务不可用，请检查端口 18765"

    def exit(self):
        self.stop()
        if self.alive(self.viewer):
            self.viewer.terminate()


def main():
    import pystray
    from PIL import Image, ImageDraw

    from collector.passive import prepare_index

    os.umask(0o077)
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATA / "conversations.sqlite")) as db, db:
        prepare_index(db)
    if "--check" in sys.argv:
        print("Desktop ready")
        return
    lock = (DATA / "desktop.lock").open("a+b")
    try:
        if WIN:
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    c = Controller()

    def action(fn):
        def run(icon, item):
            try:
                fn()
            except OSError:
                c.notice = "操作失败，请检查路径和权限"
            icon.update_menu()

        return run

    def quit_tray(icon, item):
        c.exit()
        icon.stop()

    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((2, 2, 62, 62), 15, fill="#097861")
    draw.line([(14, 18), (23, 46), (32, 27), (41, 46), (50, 18)], fill="white", width=6)
    M = pystray.MenuItem
    icon = pystray.Icon(
        "WeChatHistory",
        image,
        "WeChatHistory",
        pystray.Menu(
            M(
                lambda _: "被动采集中" if busy(DATA / "passive.lock") else "采集未运行",
                None,
                enabled=False,
            ),
            M(lambda _: c.notice, None, enabled=False),
            M("查看历史记录", action(c.open), default=True),
            M("采集覆盖", action(lambda: c.open("#coverage"))),
            M(
                "开始纯被动采集",
                action(c.start),
                enabled=lambda _: not busy(DATA / "passive.lock"),
            ),
            M("停止本次采集", action(c.stop), enabled=lambda _: c.alive(c.worker)),
            M(
                "登录时启动托盘",
                action(lambda: login(not login())),
                checked=lambda _: login(),
            ),
            M("退出并停止本托盘服务", quit_tray),
        ),
    )
    icon.run()


if __name__ == "__main__":
    main()
