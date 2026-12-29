import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from collector.combined import PreviewLane, body_key, stable_sidebar
from collector.passive import Cadence, Observer
from collector.previews import Store, coverage


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.full((700, 1000, 3), 250, np.uint8)
        self.frame[:, :300] = 230
        self.frame[51, 300:] = 242
        self.frame[520, 300:] = 232

    def test_regions(self):
        f = self.frame
        other = f.copy()
        other[304, 100] = 65
        other[590, 430] = 121
        self.assertEqual(body_key(1, f, 300), body_key(1, other, 300))
        side = stable_sidebar(f, other, 300)
        self.assertEqual(side.shape, (700, 300, 3))
        self.assertTrue(np.all(side[:52] == 245))
        self.assertTrue(np.all(side[:, :60] == 245))
        self.assertTrue(np.all(side[250:360] == 245))
        self.assertTrue(np.all(side[400, 120:] == 230))
        self.assertIsNone(stable_sidebar(f, other[:-1], 300))
        for y in (24, 480):
            changed = other.copy()
            changed[y, 430] = 60
            self.assertNotEqual(body_key(1, f, 300), body_key(1, changed, 300))

    def test_session_guard(self):
        observer = Observer(lambda: False)
        with (
            patch("collector.passive.title", return_value=("示例", 300, None, None)),
            patch("collector.passive.capture") as capture,
            patch.object(observer, "save_page") as save,
        ):
            with self.assertRaisesRegex(ValueError, "session changed"):
                observer.sample(1, self.frame, verification=(1, self.frame))
            capture.assert_not_called()
            save.assert_not_called()

    def test_slow_sidebar_reset(self):
        store = Mock()
        lane = PreviewLane(store, lambda: True)
        self.addCleanup(lane.close)
        started = threading.Event()
        resume = threading.Event()

        def slow(*args):
            started.set()
            resume.wait(2)
            return [("演示", "海报已完成", "", "")]

        with patch("collector.combined.scan", side_effect=slow):
            lane.submit(self.frame, "first")
            self.assertTrue(started.wait(1))
            old = lane.pending
            lane.submit(self.frame, "next")
            queued = lane.pending
            lane.reset()
            resume.set()
            self.assertFalse(old.result(timeout=2))
            self.assertTrue(queued.cancelled())
            store.write.assert_not_called()
            self.assertTrue(lane.needed("first"))
            lane.submit(self.frame, "first")
            self.assertTrue(lane.pending.result(timeout=2))
            self.assertFalse(lane.needed("first"))
            store.write.assert_called_once()

    def test_retry_and_backoff(self):
        clock = Cadence()
        self.assertLess(clock.delay(True, 30), 1)
        self.assertLess(clock.delay(False, 32), 1)
        self.assertGreater(clock.delay(False, 36), 1)
        lane = PreviewLane(Mock(), lambda: True)
        self.addCleanup(lane.close)
        with (
            patch("collector.combined.scan", side_effect=RuntimeError),
            patch("collector.combined.time.monotonic", return_value=100) as now,
        ):
            lane.submit(self.frame, "A")
            self.assertFalse(lane.pending.result(timeout=2))
            self.assertFalse(lane.needed("A"))
            now.return_value = 109
            self.assertTrue(lane.needed("A"))

    def test_multiple_banners(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            store = Store(root)
            rows = [("演示", "确认时间", "", ""), ("演示", "确认地点", "", "")]
            store.write("notification", rows, now=1000)
            store.write("notification", rows[::-1], now=1005)
            self.assertEqual(len(coverage(root, [])["items"]), 2)
            store.write("notification", rows[:1], now=1040)
            self.assertEqual(len(coverage(root, [])["items"]), 3)

    def test_shared_capture_after_unlock(self):
        import os
        import time

        from collector import combined

        if os.name != "posix":
            self.skipTest("macOS event loop")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            session = iter([False, True])
            seen = []

            def allowed(mode):
                return mode == "session" and next(session, True)

            def record(source, rows, status="ok"):
                if source == "window":
                    seen.append(status)
                    if status == "background":
                        (root / "passive.stop").touch()

            store = Mock()
            store.write.side_effect = record
            observer = Mock()
            observer.sample.return_value = True
            old = os.umask(0o077)
            self.addCleanup(os.umask, old)
            with (
                patch.object(combined, "ROOT", root),
                patch.object(combined.history, "fast_fallback", False),
                patch.object(combined, "Store", return_value=store),
                patch.object(combined, "select_archive", return_value=root),
                patch.object(combined, "listen"),
                patch.object(combined, "Observer", return_value=observer),
                patch.object(combined, "PreviewLane") as lane,
                patch.object(combined, "allowed", side_effect=allowed),
                patch.object(
                    combined, "capture", return_value=("1", self.frame)
                ) as capture,
                patch.object(combined.Cadence, "delay", return_value=0.001),
            ):
                combined.run(time.time() + 5)
            self.assertEqual(seen, ["locked", "background", "stopped"])
            lane.return_value.reset.assert_called_once()
            lane.return_value.submit.assert_called_once()
            self.assertEqual(capture.call_count, 2)
            observer.sample.assert_called_once()
            self.assertIs(
                observer.sample.call_args.kwargs["verification"][1], self.frame
            )


class GroupReplayTests(unittest.TestCase):
    def test_replay_requires_full_corroboration(self):
        from collector.overlap import repeated_group_view
        from collector.watch import Archive

        avatar = "5a" * 8
        old = [
            (
                "other" if i else "me",
                f"example text {i}",
                1.0,
                "Name" if i else None,
                avatar if i else None,
                600 + i * 60,
                "wechat",
                1000,
            )
            for i in range(5)
        ]
        new = [(*r[:3], "Alias" if r[3] else None, *r[4:7], 1010) for r in old]
        with tempfile.TemporaryDirectory() as tmp:
            db = Archive(Path(tmp))
            try:
                db.add(old, group=True)
                db.add(new, group=True)
                self.assertEqual(
                    db.db.execute("SELECT COUNT(*) FROM messages").fetchone(), (5,)
                )
            finally:
                db.db.close()
        for index, value in [
            (0, "me"),
            (1, "changed"),
            (4, "ab" * 8),
            (5, 1800),
            (6, "import"),
            (7, 1091),
        ]:
            row = list(new[-1])
            row[index] = value
            self.assertFalse(repeated_group_view(old, new[:-1] + [tuple(row)]))
        single = [(*r[:5], 600, *r[6:]) for r in old + new]
        self.assertFalse(repeated_group_view(single[:5], single[5:]))
        self.assertFalse(repeated_group_view(old, new + [new[-1]]))
