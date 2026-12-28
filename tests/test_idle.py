import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from collector.idle import Paused, Sweep, candidates


class IdleTests(unittest.TestCase):
    def sweep(self):
        return Sweep(Path("/nonexistent/stop"), time.monotonic() + 30)

    def test_history_skips_profile_by_default(self):
        sweep = self.sweep()
        frame = np.zeros((700, 1100, 3), np.uint8)
        with (
            patch.object(sweep, "check"),
            patch("collector.passive.title", return_value=("测试", 300, None, None)),
            patch("collector.contact_card.avatar") as avatar,
            patch("collector.contact_card.inspect") as inspect,
            patch("collector.passive.Observer") as observer,
        ):
            observer.return_value.last = None
            with self.assertRaisesRegex(Paused, "modal"):
                sweep.history(frame)
            observer.return_value.sample.assert_called_once_with(
                None, frame, contact=None
            )
            avatar.assert_not_called()
            inspect.assert_not_called()

    def test_candidates(self):
        frame = np.full((700, 1100, 3), 225, np.uint8)
        frame[66:101, 72:108] = [10, 80, 180]
        fields = [("测试", 117 / 300, 67 / 700, 30 / 300, 16 / 700, 0.5)]
        with patch("collector.idle.ocr", return_value=fields):
            self.assertEqual(len(candidates(frame, 300)), 1)
            frame[59:67, 102:110] = [0, 0, 235]
            self.assertFalse(candidates(frame, 300))
            self.assertFalse(candidates(frame, 120))

    def test_user_returns(self):
        with (
            patch("collector.idle.allowed", return_value=False),
            patch("collector.idle.subprocess.run") as command,
        ):
            with self.assertRaises(Paused):
                self.sweep().run()
            with self.assertRaises(Paused):
                self.sweep().act(np.zeros((700, 1000, 3)), "select", 80)
            command.assert_not_called()

    def test_changed_sidebar(self):
        frame = np.zeros((700, 1100, 3), np.uint8)
        with (
            patch("collector.idle.allowed", return_value=True),
            patch("collector.idle.capture", return_value=("1", frame)),
            patch("collector.passive.title", return_value=("A", 300, None, None)),
            patch("collector.idle.candidates", side_effect=[[(80, "a")], [(80, "b")]]),
            patch("collector.idle.subprocess.run") as command,
        ):
            with self.assertRaises(Paused):
                self.sweep().run()
            command.assert_not_called()

    def test_user_returns_during_capture(self):
        with (
            patch("collector.idle.allowed", side_effect=[True, True, False]),
            patch("collector.idle.capture", return_value=("1", None)),
            self.assertRaises(Paused),
        ):
            self.sweep().frame()

    def test_complete_then_stop_at_bottom(self):
        frame = np.zeros((700, 1100, 3), np.uint8)
        with (
            patch("collector.idle.allowed", return_value=True),
            patch("collector.idle.capture", return_value=("1", frame)),
            patch("collector.passive.title", return_value=("A", 300, None, None)),
            patch("collector.idle.candidates", return_value=[(80, "a"), (145, "b")]),
            patch.object(Sweep, "history") as read,
            patch.object(Sweep, "act") as act,
        ):
            self.sweep().run()
            self.assertEqual(read.call_count, 2)
            self.assertEqual(
                [c.args[1] for c in act.call_args_list], ["select", "select", "list"]
            )
