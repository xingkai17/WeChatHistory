import os
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from archive_tools import automatic, imports, service
from viewer import snapshot


def transcript(lines):
    return "".join(
        f"·{name}\n2026年4月17日 11:{minute:02}\n{body}\n"
        for name, minute, body in lines
    ).encode()


BASE = [
    ("Ari", 10, "会议地点在东门"),
    ("乙", 12, "新的需求已确认"),
    ("丙", 13, "准备明天的资料"),
    ("丁", 15, "请大家按时参加"),
]


class AutoTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "incoming"
        self.folder.mkdir()
        for p in [
            patch.object(service, "INBOX", self.folder),
            patch.object(service.sys, "platform", "darwin"),
        ]:
            p.start()
            self.addCleanup(p.stop)
        self.worker = automatic.Worker()
        self.settings = {"scope": "", "names": ["ARI", "自己的别名"], "enabled": True}
        self.configure()
        self.key = self.seed(BASE, "春季组")

    def configure(self, **kwargs):
        return automatic.config(self.root, {**self.settings, **kwargs})

    def seed(self, lines, title):
        raw = transcript(lines)
        return imports.save(
            self.root, raw, {"hash": imports.sha(raw), "title": title, "group": True}
        )["id"]

    def share(self, lines):
        p = self.folder / (str(uuid.uuid4()) + ".txt")
        p.write_bytes(transcript(lines))
        self.worker.scan(self.root)
        return p

    def test_blank_messages_are_not_routing_evidence(self):
        data = transcript([("乙", 10, ""), ("丙", 11, "中间一条"), ("丁", 12, "")])
        rows = imports.parse(data)
        self.assertEqual(
            [b for _, _, b in rows],
            [imports.EMPTY_BODY, "中间一条", imports.EMPTY_BODY],
        )
        self.assertIsNone(automatic.identify(self.root, rows, {}))

    def test_overlap_and_duplicate(self):
        lines = BASE[:2] + [("自己的别名", 30, "收到"), ("ari", 31, "收到")]
        self.assertFalse(self.share(lines).exists())
        self.assertFalse(self.share(lines).exists())
        (chat,) = snapshot(self.root)
        self.assertEqual(len(chat["messages"]), 6)
        self.assertEqual(sum(m["sender"] == "me" for m in chat["messages"]), 3)
        self.assertEqual({j["matched"] for j in imports.journal(self.root)}, {0, 2})

    def test_group_members_and_ambiguity(self):
        lines = [("乙", 20, "其他内容"), ("丙", 21, "新记录"), ("丁", 22, "待办")]
        self.assertFalse(self.share(lines).exists())
        self.seed(BASE + [("丁", 16, "结束")], "另一组")
        self.assertTrue(self.share([(n, t + 5, b) for n, t, b in lines]).exists())
        self.assertTrue(self.share(BASE[:3]).exists())
        self.assertTrue(self.share([("丁", 42, "聊天")]).exists())
        self.assertEqual(len(self.worker.notes), 3)

    def test_overrides_and_manual_opt_out(self):
        self.configure(scope=self.key, names=["乙"])
        raw = transcript([("ari", 21, "新内容"), ("乙", 22, "新内容")])
        params = {"title": "群聊·春季组", "hash": imports.sha(raw), "target": self.key}
        imports.save(self.root, raw, params)
        self.assertEqual(
            [m["sender"] for m in snapshot(self.root)[0]["messages"][-2:]],
            ["other", "me"],
        )
        self.assertNotIn(
            self.key, self.configure(scope=self.key, inherit=True)["aliases"]
        )
        raw = transcript([("ari", 23, "只标记本次")])
        imports.save(self.root, raw, {**params, "hash": imports.sha(raw), "me": ""})
        self.assertEqual(snapshot(self.root)[0]["messages"][-1]["sender"], "other")

    def test_repeated_ocr_segment_and_attachment(self):
        with sqlite3.connect(
            self.root / ("watch-" + self.key) / "history.sqlite"
        ) as db:
            db.execute(
                "UPDATE messages SET time_source='wechat',nickname='别名' WHERE sender='other'"
            )
            db.execute("UPDATE messages SET time_source='wechat' WHERE sender='me'")
            db.execute(
                "INSERT INTO messages SELECT 2,seq,sender,body,confidence,nickname,avatar_key,message_at,time_source,captured_at FROM messages"
            )
        db.close()
        lines = (
            BASE[:2]
            + [("乙", 12, "[图片] 测试.jpg")]
            + BASE[2:]
            + [("ari", 16, "晚点跟进")]
        )
        self.assertFalse(self.share(lines).exists())
        (chat,) = snapshot(self.root)
        self.assertEqual(len(chat["messages"]), 6)
        self.assertEqual(sum(m["sender"] == "me" for m in chat["messages"]), 2)

    def test_disabled_and_old_items(self):
        self.configure(enabled=False)
        old = self.share(BASE)
        os.utime(old, (1, 1))
        self.configure()
        self.worker.scan(self.root)
        self.assertTrue(old.exists())
        self.assertEqual(len(imports.journal(self.root)), 1)
