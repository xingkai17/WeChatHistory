import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from archive_tools.evidence import enrich
from archive_tools.quality import candidates
from collector.overlap import recent_overlap
from collector.previews import Store, coverage


def bubble(text, seg=1, at=None, captured=1600):
    return {
        "sender": "me",
        "body": text,
        "message_at": at,
        "captured_at": captured,
        "time_source": "wechat" if at else "unknown",
        "segment": seg,
    }


class EvidenceTest(unittest.TestCase):
    def test_display_bounds_and_clock(self):
        seen = int(datetime(2026, 5, 5, 13, 12, 45).timestamp())
        msg = bubble("今天下午到现场确认方案", captured=seen)
        chat = {"id": "a", "title": "小林", "messages": [msg], "category": None}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = Store(root)
            store.write("sidebar", [("小林", msg["body"], "13:12", "")], now=seen)
            hints = coverage(root, [chat])["items"]
            self.assertTrue(hints[0]["outgoing"])
            enrich([chat], hints)
            self.assertEqual(msg["message_at"], seen - 45)
            self.assertTrue(msg["sidebar_time"])
            for changed in [
                {"notification": 1},
                {"unread": "红点"},
                {"name": "陌生人"},
            ]:
                chat["messages"] = [bubble(msg["body"], captured=seen)]
                enrich(
                    [chat],
                    [
                        dict(
                            hints[0], **changed, chat=None if "name" in changed else "a"
                        )
                    ],
                )
                self.assertIsNone(chat["messages"][0]["message_at"])
            chat["messages"] = [msg, bubble(msg["body"], captured=seen - 1200)]
            self.assertTrue(coverage(root, [chat])["items"][0]["matched"])
            chat["messages"] = [msg, msg]
            self.assertFalse(coverage(root, [chat])["items"][0]["matched"])

    def test_clipped_only_suggest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            Store(root).write("sidebar", [("春日市集…", "你好", "12:30", "")])
            chat = {
                "id": "a",
                "title": "群聊·春日市集活动",
                "messages": [],
                "category": "群",
            }
            row = coverage(root, [chat])["items"][0]
            self.assertEqual(row["suggested_chat"], "a")
            self.assertFalse(row["matched"])
            self.assertNotIn("suggested_chat", coverage(root, [chat, chat])["items"][0])

    def test_anchor(self):
        rows = [bubble("前"), bubble("锚点", at=960), bubble("后"), bubble("跨片段", 2)]
        enrich([{"id": "a", "messages": rows}], [])
        self.assertEqual(rows[0]["time_bounds"], [None, 960])
        self.assertEqual(rows[2]["time_bounds"], [960, None])
        self.assertNotIn("time_bounds", rows[3])
        self.assertIsNone(rows[0]["message_at"])

    def test_transfer_exact_only(self):
        texts = [
            "明天上午讨论具体方案",
            "今天完成详细流程设计",
            "同步一下目前的最新情况",
        ]
        rows = [bubble(t, s) for s in (1, 2) for t in texts]
        rows[1].update(message_at=1440, time_source="wechat")
        enrich([{"id": "a", "messages": rows}], [])
        self.assertTrue(rows[4]["overlap_time"])
        self.assertEqual(rows[4]["message_at"], 1440)
        rows[4] = bubble(texts[1], 2, captured=2300)
        enrich([{"id": "a", "messages": rows}], [])
        self.assertIsNone(rows[4]["message_at"])

    def test_display_replay_preserves_raw_positions_and_identity(self):
        texts = ["第一批物料明天上午到场", "第二批物料安排周五送达", "收到"]
        rows = [bubble(t, s, captured=1000+s) for s in (1, 2, 3) for t in texts]
        enrich([{"id": "a", "messages": rows}], [])
        self.assertEqual([m.get("repeat_of") for m in rows], [None]*3 + [0,1,2]*2)
        for field, value in (("variant", 2), ("nickname", "乙"), ("time_source", "import")):
            rows = [dict(bubble(t, s), sender="other", nickname="甲", variant=1)
                    for s in (1, 2) for t in texts]
            rows[4][field] = value
            enrich([{"id": "a", "category": "群", "messages": rows}], [])
            self.assertFalse(any("repeat_of" in m for m in rows))

    def test_display_keeps_short_and_conflicting_replies(self):
        for texts, times in [(["好","收到"], (None,None)),
                             (["今天我们一起出发去现场", "路上注意安全到了说一下"], (1440,1500))]:
            rows = [bubble(t, s, at=at) for s, at in enumerate(times,1) for t in texts]
            enrich([{"id":"a", "messages":rows}], [])
            self.assertFalse(any("repeat_of" in m for m in rows))

    def test_short_tail_review_only(self):
        rows = [
            (s, i, sender, text, 1, None, None, None, "unknown", s * 900)
            for s in (1, 2)
            for i, (sender, text) in enumerate(
                [("other", "收到"), ("me", "明天开会")], 1
            )
        ]
        self.assertTrue(next(candidates(rows, False))[2])
        self.assertFalse(list(candidates(rows, True)))

    def test_edge(self):
        def row(text, stamp=1440):
            return ("other", text, 1, None, None, stamp, "wechat", 1600)

        head = row("上午", 1200)
        tail = row("下午", 1500)
        common = row(
            "准备好文件，请大家明天上午带上最新的流程图和验收清单，参会之前先确认会议室"
        )
        left = [head, common]
        right = [common, tail]
        self.assertEqual(recent_overlap({1: left}, right)[1], [head, common, tail])
        self.assertIsNone(recent_overlap({1: left, 2: left}, right))
        self.assertIsNone(recent_overlap({1: left}, right, group=True))
        for bad in [
            row("短句"),
            row(common[1], 1441),
            (*common[:6], "inferred", 1600),
            (*common[:7], 2000),
        ]:
            self.assertIsNone(recent_overlap({1: left}, [bad, tail]))
        rows = [
            (s, i, *m)
            for s, seq in enumerate([left, right], 1)
            for i, m in enumerate(seq, 1)
        ]
        self.assertEqual(next(candidates(rows, False))[0], (1, 2, 1, 0, 1))
