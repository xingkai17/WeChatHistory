import sqlite3
import tempfile
import unittest
from pathlib import Path

from collector.identity import decide
from collector.passive import store

ROWS = [
    ("me" if n % 2 else "other", f"这是合成测试对话中的第{n}条消息", 1.0)
    for n in range(6)
]


class IdentityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.db = sqlite3.connect(self.root / "conversations.sqlite")
        self.addCleanup(self.db.close)

    def save(self, name, rows, **kwargs):
        store(name, rows, [], root=self.root, **kwargs)
        return self.db.execute(
            "SELECT id FROM conversations WHERE title=?", (name,)
        ).fetchone()[0]

    def test_same_id(self):
        old = self.save("旧称", ROWS[:5])
        self.assertEqual(self.save("改名", ROWS[1:]), old)
        self.assertEqual(
            self.db.execute("SELECT total FROM conversations").fetchall(), [(6,)]
        )
        self.assertEqual(self.save("旧称", ROWS), old)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM names").fetchone()[0], 2)

    def test_common_phrases_not_merged(self):
        rows = [("me", "好", 1.0), ("other", "好的", 1.0)] * 4
        self.assertNotEqual(self.save("A", rows), self.save("B", rows))

    def test_ambiguous(self):
        for name, rows in [("甲", ROWS[:3]), ("乙", ROWS[2:5]), ("丙", ROWS)]:
            self.save(name, rows)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0], 3
        )

    def test_group_notice(self):
        key = self.save("群聊·旧", ROWS[:3], members=25)
        store("群聊·新", ROWS, [("管理员修改群名为“新”", 1.0)], self.root, members=26)
        self.assertEqual(
            self.db.execute("SELECT id,members FROM group_info").fetchall(), [(key, 26)]
        )
        self.assertNotEqual(self.save("新", ROWS), key)

    def test_group_rename_preserves_speakers(self):
        event = ("你修改群名为“项目甲”", 0.5)
        renamed = ("你修改群名为“项目乙#", 0.3)
        store("群聊·项目甲", [], [event], self.root, members=4)
        incoming = [("other", "进度如何", 1.0, "小雨", "aa")]
        store("群聊·项目乙", incoming, [event, renamed], self.root, members=4)
        from viewer import snapshot

        groups = snapshot(self.root)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["messages"][0]["nickname"], "小雨")

    def test_avatar(self):
        p = ["ffff1111ffff1111"]
        self.assertEqual(
            self.save("甲", ROWS[:3], prints=p), self.save("乙", ROWS, prints=p)
        )

    def test_verified_group_alias_keeps_title(self):
        name = "群聊·测试群新"
        alias = "群聊·测试群市"
        key = self.save(name, ROWS[:2], members=162, marker="likely")
        with self.db:
            self.db.execute("INSERT INTO names VALUES(?,?,1,'已核实群名识别差异')", (key, alias))
        store(alias, ROWS[2:4], [], root=self.root, members=162, marker="likely")
        self.assertEqual(self.db.execute("SELECT id,title FROM conversations").fetchall(), [(key,name)])
        self.assertNotEqual(self.save(alias, ROWS[4:], members=163, marker="likely"),key)

    def test_confirm(self):
        key = self.save("甲", ROWS[:4])
        new = self.save("乙", ROWS[2:])
        self.assertNotEqual(key, new)
        with self.db:
            decide(self.db, self.root, 1, True)
        self.assertEqual(
            self.db.execute("SELECT id,title,total FROM conversations").fetchall(),
            [(key, "乙", 6)],
        )
        self.assertTrue((self.root / ("watch-" + new) / "history.sqlite").exists())

    def test_separate(self):
        self.save("甲", ROWS[:4])
        self.save("乙", ROWS[2:])
        with self.db:
            decide(self.db, self.root, 1, False)
        self.assertEqual(
            self.db.execute("SELECT status FROM rename_candidates").fetchone()[0],
            "separate",
        )
        with self.assertRaises(ValueError):
            decide(self.db, self.root, 1, True)

    def test_notice_chain(self):
        event = ("你修改群名为“项目甲”", 0.5)
        renamed = ("你修改群名为“项目乙#", 0.3)
        store("群聊·项目甲", [], [event], self.root, members=1)
        key = self.db.execute("SELECT id FROM conversations").fetchone()[0]
        store("群聊·项目乙", [], [event, renamed], self.root, members=1)
        store("群聊·项目乙", [], [event, renamed], self.root, members=1)
        self.assertEqual(
            self.db.execute("SELECT id,title,extra FROM conversations").fetchall(),
            [(key, "群聊·项目乙", 2)],
        )
        self.assertEqual(
            self.db.execute("SELECT status FROM rename_candidates").fetchone()[0],
            "automatic",
        )

    def test_late_notice(self):
        event = ("你修改群名为“旧名”", 0.9)
        new = ("你修改群名为“新名”", 0.9)
        store("群聊·旧名", ROWS[:1], [event], self.root, members=2)
        store("群聊·新名", ROWS[2:3], [new], self.root, members=2)
        store("群聊·新名", [], [event, new], self.root, members=2)
        self.assertEqual(
            self.db.execute("SELECT title,total FROM conversations").fetchall(),
            [("群聊·新名", 2)],
        )

    def test_notice_guards(self):
        event = ("你修改群名为“测试甲”", 1.0)
        new = ("你修改群名为“测试乙”", 1.0)
        store("群聊·测试甲", [], [event], self.root, members=1)
        for other, count in [
            ([new], 1),
            ([new, event], 1),
            ([event, new], 7),
            ([event, ("转发：" + new[0], 1.0)], 1),
        ]:
            store("群聊·测试乙", [], other, self.root, members=count)
            self.assertEqual(
                self.db.execute("SELECT count(*) FROM conversations").fetchone()[0], 2
            )

    def test_respect_separate_decision(self):
        old = ("你修改群名为“同学群甲”", 1.0)
        new = ("你修改群名为“同学群乙”", 1.0)
        store("群聊·同学群甲", [], [old], self.root, members=1)
        store("群聊·同学群乙", [], [new], self.root, members=1)
        with self.db:
            decide(self.db, self.root, 1, False)
        store("群聊·同学群乙", [], [old, new], self.root, members=1)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM conversations").fetchone()[0], 2
        )
