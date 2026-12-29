import unittest
from datetime import datetime
from unittest.mock import patch

import numpy as np

from archive_tools.evidence import enrich
from collector.message_time import markers, parse_label
from collector.passive import read_times
from collector.speaker import label


class RecoveryTest(unittest.TestCase):
    now = datetime(2026, 1, 2, 18, 30)

    def test_date_and_weekday(self):
        for t, expected in [
            ("昨天 3:08 PM", "昨天 15:08"),
            ("Yesterday 12:01 AM", "昨天 00:01"),
            ("2026年1月2日（星期五）下午3:10", "15:10"),
            ("週四 下午 2：31", "昨天 14:31"),
            ("Thu 3:01 PM", "昨天 15:01"),
        ]:
            self.assertEqual(parse_label(t, self.now), parse_label(expected, self.now))
        for text in [
            "2026年1月2日 周一 09:10",
            "昨天 23:05 PM",
            "上午9:50 AM",
            "Today 11:00 PM",
            "Meeting 08:03",
        ]:
            self.assertIsNone(parse_label(text, self.now))
        self.assertIsNone(parse_label("Yesterday 9:08 PM", self.now, live=False))

    def test_fragments(self):
        hits = [
            ("昨天", 0.40, 0.1, 0.05, 0.02, 0.9),
            ("10", 0.47, 0.1, 0.035, 0.02, 0.9),
            (":", 0.51, 0.105, 0.01, 0.01, 0.9),
            ("09", 0.52, 0.1, 0.04, 0.02, 0.9),
        ]
        self.assertEqual(
            markers(hits, 600, 800, now=self.now),
            [(72, parse_label("昨天10:09", self.now))],
        )
        hits[0] = ("不可读", 0.38, 0.1, 0.05, 0.02, 0.9)
        self.assertFalse(any(t for _, t in markers(hits, 600, 800, now=self.now)))

    def test_isolated_line(self):
        im = np.full((300, 600, 3), 249, np.uint8)
        im[40:52, 264:336] = 165
        hit = ("2025/01/02 12:00", 0.37, 4 / 36, 0.26, 12 / 36, 0.5)
        with patch("collector.passive.ocr", return_value=[hit]) as scan:
            self.assertEqual(
                read_times(im, [], False), [(52, parse_label(hit[0], self.now))]
            )
            im[40:52, 235:255] = 160
            self.assertFalse(read_times(im, [], False))
            self.assertEqual(scan.call_count, 2)

    def test_split_speaker(self):
        strip = np.zeros((22, 290), np.uint8)
        first = ("River", 0.01, 0.2, 0.15, 0.6, 0.8)
        with patch(
            "collector.speaker.ocr",
            return_value=[first, ("Chan", 0.18, 0.2, 0.1, 0.6, 0.8)],
        ):
            self.assertEqual(label(strip, 3), "River Chan")
        with patch(
            "collector.speaker.ocr",
            return_value=[first, ("Chan", 0.3, 0.2, 0.1, 0.6, 0.8)],
        ):
            self.assertIsNone(label(strip, 3))

    def test_preview_time_and_member(self):
        at = int(self.now.timestamp())
        text = "活动安排下周再讨论"
        msg = {
            "body": text,
            "segment": 1,
            "sender": "other",
            "captured_at": at,
            "time_source": "unknown",
            "message_at": None,
        }
        chat = {"id": "a", "category": "群", "messages": [msg]}
        p = {
            "body": "小林：" + text,
            "chat": "a",
            "first_seen": at,
            "stamp": "18:29",
            "sidebar": 1,
            "matched": False,
        }
        enrich([chat], [p])
        self.assertEqual(msg["speaker_hint"], "小林")
        self.assertNotIn("nickname", msg)
        self.assertIsNone(msg["message_at"])
        msg.pop("speaker_hint")
        enrich([chat], [p, dict(p, body="小李：" + text)])
        self.assertNotIn("speaker_hint", msg)
        msg["nickname"] = "小林"
        enrich([chat], [dict(p, matched=True)])
        self.assertEqual(msg["message_at"], at - 60)
        self.assertEqual(msg["time_source"], "inferred")

    def test_ambiguous_or_stale(self):
        at = int(self.now.timestamp())
        msg = {
            "body": "活动安排下周再讨论",
            "segment": 1,
            "sender": "other",
            "captured_at": at,
            "time_source": "unknown",
            "message_at": None,
        }
        p = {
            "body": msg["body"],
            "chat": "a",
            "first_seen": at,
            "stamp": "18:29",
            "sidebar": 1,
            "matched": True,
        }
        for rows, previews in [
            ([msg, msg.copy()], [p]),
            ([msg], [dict(p, stamp="16:30")]),
            ([msg], [p, dict(p, stamp="18:28")]),
        ]:
            enrich([{"id": "a", "messages": rows}], previews)
            self.assertIsNone(msg["message_at"])
