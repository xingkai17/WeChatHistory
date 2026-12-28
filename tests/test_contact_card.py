import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from collector.contact_card import identifier, inspect, read_card
from collector.identity import decide
from collector.passive import store


def field(text):
    return (text, 0.1, 0.2, 0.7, 0.1, 0.9)


class ContactTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = sqlite3.connect(self.root / "conversations.sqlite")
        self.addCleanup(self.db.close)

    def test_fields(self):
        self.assertEqual(identifier([field("微信号：abc_123")]), "abc_123")
        self.assertEqual(
            identifier(
                [
                    ("微信号:", 0.1, 0.21, 0.2, 0.1, 0.9),
                    ("abc_123", 0.32, 0.2, 0.45, 0.1, 0.8),
                ]
            ),
            "abc_123",
        )
        for value in (
            "备注：abc_123",
            "微信号: 13512345678",
            "微信号:wx***12",
            "我的微信号：abc_123",
        ):
            self.assertIsNone(identifier([field(value)]))

    def test_two_ocr(self):
        card = np.full((200, 400, 3), 255, np.uint8)
        with patch(
            "collector.contact_card.ocr",
            side_effect=[[field("微信号:sample1")], [field("微信号:samplel")]],
        ):
            self.assertIsNone(read_card(card, card))
        cv2.putText(
            card,
            "WeChat ID: testuser",
            (15, 75),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.85,
            (10, 10, 10),
            2,
        )
        token = read_card(card, card)
        self.assertTrue(token)
        self.assertNotIn("testuser", token)

    def test_same_name_and_rename(self):
        for name, k in [("测试", "a"), ("测试", "b"), ("改名", "a")]:
            store(name, [("me", "同一条消息", 1.0)], [], self.root, contact=k)
        self.assertEqual(
            dict(
                self.db.execute(
                    "select token,title from conversations join contact_ids using(id)"
                )
            ),
            {"a": "改名", "b": "测试"},
        )
        self.assertEqual(self.db.execute("select count(*) from names").fetchone()[0], 3)

    def test_no_member_binding(self):
        sweep = Mock()
        self.assertIsNone(inspect(sweep, None, ("群聊·班级", 300, 34, "plain")))
        sweep.act.assert_not_called()
        store("群聊·班级", [], [], self.root, members=34, contact="member")
        self.assertEqual(
            self.db.execute("select count(*) from contact_ids").fetchone()[0], 0
        )

    def test_block_merge(self):
        for value in ["a", "b"]:
            store("测试", [], [], self.root, contact=value)
        a, b = [row[0] for row in self.db.execute("select id from conversations")]
        self.db.execute(
            "insert into rename_candidates(source,target) values (?,?)", (a, b)
        )
        with self.assertRaises(ValueError):
            decide(self.db, self.root, 1, True)

    def test_bind_existing(self):
        rows = [
            ("me", "这是一条较长的测试记录", 1.0),
            ("other", "这是另一条测试记录", 0.8),
        ]
        store("甲", rows, [], self.root)
        store("甲", rows, [], self.root, contact="a")
        self.assertEqual(
            self.db.execute("select count(*) from conversations").fetchone()[0], 1
        )

    def test_profile_lifecycle(self):
        frame = np.zeros((750, 1100, 3), np.uint8)
        card = np.zeros((250, 350, 3), np.uint8)
        sweep = Mock()
        sweep.frame.return_value = frame
        header = ("示例", 300, None, None)
        with (
            patch("collector.passive.title", return_value=header),
            patch("collector.passive.viewport", return_value=frame),
            patch("collector.passive.extras", return_value=[]),
            patch("collector.contact_card.boxes", return_value=[(50, 60, 80, 37, "other")]),
            patch("collector.contact_card.popups", side_effect=[set(), {1}, set()]),
            patch("collector.contact_card.snapshot", return_value=card),
            patch("collector.contact_card.ocr", return_value=[field("微信号：sample_123")]),
        ):
            self.assertIsNotNone(inspect(sweep, frame, header))
            self.assertEqual(
                [call.args[1] for call in sweep.act.call_args_list],
                ["avatar", "dismiss"],
            )
