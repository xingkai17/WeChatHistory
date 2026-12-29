import unittest
from unittest.mock import patch

import numpy as np

from archive_tools.quality import linked
from collector.history import merge
from collector.member_names import resolve_members
from collector.message_time import bracket_times
from collector.passive import sidebar_edge
from collector.watch import Pages


class Upgrades(unittest.TestCase):
    def test_divider(self):
        for x in (224, 300, 430):
            frame = np.full((798, 1206, 3), 250, np.uint8)
            frame[:, : x - 1] = 232
            frame[:, x - 1 : x + 1] = 245
            frame[51, 300:952] = 238
            self.assertEqual(sidebar_edge(frame), x)
            frame[:, 461:464] = 220
            with self.assertRaises(ValueError):
                sidebar_edge(frame)
        with self.assertRaises(ValueError):
            sidebar_edge(np.full((798, 1206, 3), 250, np.uint8))

    def test_wide_header_obstruction(self):
        frame = np.full((798, 1206, 3), 250, np.uint8)
        frame[:, :299] = 232
        frame[:, 299:301] = 245
        frame[51, 301:] = 244
        frame[51, 317:617] = 180
        self.assertEqual(sidebar_edge(frame), 300)
        frame[:, 461:464] = 220
        with self.assertRaises(ValueError):
            sidebar_edge(frame)

    def test_import_minutes(self):
        rows = [("other", t, 1, None, None, 961, "import", 1000) for t in "甲乙丙"]
        live = [(*r[:5], 960, "wechat", 1010) for r in rows]
        self.assertEqual(merge(rows, live), rows)
        for new in [rows[:2], rows]:
            with self.assertRaises(ValueError):
                merge(new, [(*r[:5], 962, *r[6:]) for r in new])
        with self.assertRaises(ValueError):
            merge(rows[:2], live[:2])

    def test_links(self):
        def item(a, b, start):
            return {"key": "a", "span": [a, b, 0, start, 3], "reason": "", "pairs": []}

        items = [item(1, 3, 0), item(2, 3, 1), item(3, 4, 0)]
        self.assertEqual(linked(items), {"distinct": 7, "shared": 2, "unverified": 3})
        self.assertEqual([i["related"] for i in items], [2, 2, 2])

    def test_brackets(self):
        for seg, end, source, expected in [
            (1, 960, "wechat", 960),
            (1, 1020, "wechat", None),
            (2, 960, "wechat", None),
            (1, 960, "inferred", None),
        ]:
            rows = [
                {"segment": 1, "message_at": 960, "time_source": "wechat"},
                {"segment": 1},
                {"segment": seg, "message_at": end, "time_source": source},
            ]
            bracket_times(rows)
            self.assertEqual(rows[1].get("message_at"), expected)

    def test_scroll_label(self):
        pages = Pages()
        image = np.ones((400, 600, 3), np.uint8)
        with (
            patch(
                "collector.watch.boxes",
                return_value=[(66, 50, 75, 23, "other"), (100, 50, 85, 23, "other")],
            ),
            patch("collector.watch.recognize", return_value=[("other", "消息", 1)]),
            patch("collector.watch.offset", side_effect=[ValueError(), 80]),
        ):
            pages.read(image, times=[(50, 960)])
            second = pages.read(image * 2, times=[])
            self.assertEqual(second[-1][-2:], (960, "inferred"))

    def test_vote(self):
        for name in ("Lee", "张"):
            rows = [
                {"sender": "other", "avatar_key": k + "a" * 15, "nickname": n}
                for k, n in [("b", "LEE"), ("e", name), ("a", None)]
            ]
            resolve_members(rows)
            self.assertEqual(rows[-1]["nickname"], "LEE" if name == "Lee" else None)
