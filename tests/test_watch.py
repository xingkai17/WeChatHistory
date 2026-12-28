import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from collector.watch import Archive, Pages, backfill


class WatchTests(unittest.TestCase):
    def test_stationary_short_replies(self):
        frame = np.full((580, 880, 3), 250, np.uint8)
        pages = Pages()
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("collector.watch.recognize", return_value=[("other", "OK", 1.0)]),
        ):
            archive = Archive(Path(folder))
            self.addCleanup(archive.db.close)
            for i in range(4):
                y = 40 + 70 * i
                frame[y : y + 36, 60:115] = 235
                frame[y + 6 : y + 27, 24:44] = 40
                rows = pages.read(frame.copy())
                self.assertEqual(pages.stable_prefix, i)
                archive.add(rows, stable_prefix=pages.stable_prefix)
                self.assertEqual(archive.stats(), (1, i + 1, 0))
                self.assertIsNone(pages.read(frame.copy()))
            archive.db.close()

    def test_bridge_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Archive(Path(folder))
            rows = [("me", str(i), 1.0) for i in range(15)]
            store.add(rows[:6])
            store.add(rows[9:])
            self.assertEqual(store.stats(), (2, 12, 12))
            store.add(rows[3:12])
            store.db.close()
            store = Archive(Path(folder))
            store.add(rows[3:5])
            self.assertEqual(store.stats(), (1, 15, 15))
            self.assertEqual(
                len((Path(folder) / "mine.jsonl").read_text().splitlines()), 15
            )
            store.db.close()

    def test_manual_both_directions(self):
        image = np.random.default_rng(8).integers(
            0, 255, (1100, 600, 3), dtype=np.uint8
        )
        p = Pages()
        with patch("collector.watch.boxes", return_value=[]):
            p.read(image[300:900])
            self.assertIsNone(p.read(image[300:900]))
            p.read(image[100:700])
            self.assertTrue(np.array_equal(p.strip, image[100:900]))
            p.read(image[450:1050])
            self.assertTrue(np.array_equal(p.strip, image[100:1050]))

    def test_active_no_event(self):
        with (
            patch("collector.watch.allowed", return_value=False),
            patch("collector.watch.subprocess.run") as send,
        ):
            self.assertFalse(backfill("test", "1", 300, None))
            send.assert_not_called()

    def test_changed_window_no_event(self):
        frame = np.ones((500, 600, 3), np.uint8)
        with (
            patch("collector.watch.allowed", return_value=True),
            patch("collector.watch.capture", return_value=("2", frame)),
            patch("collector.watch.panel", return_value=(300, frame)),
            patch("collector.watch.subprocess.run") as send,
        ):
            self.assertFalse(backfill("test", "1", 300, frame))
            send.assert_not_called()
