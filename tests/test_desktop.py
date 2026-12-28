import plistlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from desktop import tray


class DesktopTests(unittest.TestCase):
    def test_login_only_opens_menu(self):
        with (
            TemporaryDirectory() as d,
            patch.object(tray, "WIN", False),
            patch.object(tray, "PLIST", Path(d) / "test.plist"),
        ):
            self.assertFalse(tray.login())
            self.assertTrue(tray.login(True))
            args = plistlib.loads(tray.PLIST.read_bytes())["ProgramArguments"]
            self.assertEqual(args[-1], "desktop.tray")
            self.assertFalse(tray.login(False))

    def test_owns_only_passive_workers(self):
        with (
            TemporaryDirectory() as d,
            patch.object(tray, "DATA", Path(d)),
            patch.object(tray, "launch") as launch,
        ):
            ctrl = tray.Controller()
            ctrl.exit()
            self.assertFalse((Path(d) / "passive.stop").exists())
            with patch.object(tray, "busy", return_value=True):
                ctrl.start()
            launch.assert_not_called()
            proc = Mock()
            proc.poll.return_value = None
            launch.return_value = proc
            ctrl.start()
            ctrl.start()
            launch.assert_called_once_with(
                "-m",
                "collector.windows" if tray.WIN else "collector.combined",
                "--hours",
                "24",
            )
            ctrl.stop()
            self.assertTrue((Path(d) / "passive.stop").exists())
