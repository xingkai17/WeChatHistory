import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from collector.message_time import assign, markers, parse_label
from collector.passive import store
from viewer import snapshot
from collector.watch import Archive


class TimeTest(unittest.TestCase):
    now = datetime(2026, 1, 2, 18, 30)

    def test_format(self):
        for label, expected in [
            ("下午 3：05", "2026-01-02 15:05"),
            ("昨天 09:00", "2026-01-01 09:00"),
            ("星期三 12:00", "2025-12-31 12:00"),
            ("12月31日 22:03", "2025-12-31 22:03"),
            ("2024年2月29日 上午12:02", "2024-02-29 00:02"),
        ]:
            self.assertEqual(
                datetime.fromtimestamp(parse_label(label, self.now)).strftime(
                    "%Y-%m-%d %H:%M"
                ),
                expected,
            )
        for label in [
            "19:00",
            "12:68",
            "会议 14:30",
            "2025/2/29 13:00",
            "25:00",
            "刚刚",
        ]:
            self.assertIsNone(parse_label(label, self.now))
        self.assertIsNone(parse_label("昨天 16:00", self.now, live=False))
        self.assertIsNotNone(parse_label("2025/12/23 16:00", self.now, live=False))

    def test_positions(self):
        text = [
            ("10:00", 0.46, 0.10, 0.08, 0.02, 0.8),
            ("10:55", 0.1, 0.18, 0.08, 0.02, 0.8),
            ("10:57", 0.47, 0.37, 0.06, 0.02, 0.1),
        ]
        labels = markers(text, 600, 800, now=self.now)
        entries = [(y, 0, 0, 35, "me") for y in (10, 90, 160, 260)]
        self.assertEqual(
            [s for _, s in assign(entries, labels)],
            ["unknown", "wechat", "inferred", "unknown"],
        )

    def test_dates_survive_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [
                ("other", str(i), 1, "小雨", "a", None, "unknown") for i in range(4)
            ]
            with patch("collector.watch.time.time", return_value=150):
                store("群聊·测试", rows, [], root, members=8)
            fresh = [
                (*r[:5], 100, "wechat" if i == 0 else "inferred")
                for i, r in enumerate(rows)
            ]
            fresh.append(("me", "ok", 1, None, None, None, "unknown"))
            with patch("collector.watch.time.time", return_value=200):
                store("群聊·测试", fresh, [], root, members=8)
            result = snapshot(root)[0]["messages"]
            self.assertEqual([r["captured_at"] for r in result], [150] * 4 + [200])
            self.assertEqual(result[0]["message_at"], 100)
            self.assertEqual(result[1]["time_source"], "inferred")
            self.assertEqual(result[0]["nickname"], "小雨")
            self.assertEqual(result[-1]["time_source"], "unknown")

    def test_repeat_at_distinct_times(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Archive(Path(tmp))
            self.addCleanup(a.db.close)
            for t in (100, 200, 200):
                a.add([("me", "好", 1, None, None, t, "wechat")])
            self.assertEqual(a.stats(), (2, 2, 2))
