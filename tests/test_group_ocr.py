import sqlite3
import tempfile
import unittest
from pathlib import Path

from collector import group_ocr
from collector.identity import decide
from collector.passive import store

A = "群聊·测试SaaS项目组-技术"
B = "群聊·测试 Saas项目組－技术"
ROWS = [
    (
        "other",
        f"合成消息编号{i}，本周复核需求",
        1.0,
        "成员" + str(i % 2),
        ["55aa55aa55aa55aa", "123456789abcdef0"][i % 2],
        100 + i,
        "wechat",
        200 + i,
    )
    for i in range(6)
]


class GroupOCRTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = sqlite3.connect(self.root / "conversations.sqlite")
        self.addCleanup(self.db.close)
        self.save(A, ROWS)

    def save(self, title, rows, n=18, kind="plain"):
        store(title, rows, [], root=self.root, members=n, marker=kind)

    def groups(self):
        return self.db.execute(
            "SELECT title,total FROM conversations ORDER BY title"
        ).fetchall()

    def test_alias_and_repeat(self):
        rows = [(r[0], r[1].replace("，", ", "), *r[2:]) for r in ROWS]
        self.save(B, rows)
        self.save(B, rows[-1:])
        self.assertEqual(self.groups(), [(A, 6)])
        self.assertEqual(self.db.execute("SELECT count(*) FROM names").fetchone()[0], 2)

    def test_later_evidence(self):
        self.save(B, ROWS[:2])
        self.assertEqual(len(self.groups()), 2)
        self.save(B, ROWS)
        self.assertEqual(self.groups(), [(A, 6)])

    def test_no_override(self):
        self.save(B, ROWS[:2])
        with self.db:
            decide(self.db, self.root, 1, False)
        self.save(B, ROWS)
        self.assertEqual(len(self.groups()), 2)

    def test_type_and_size(self):
        self.save(B, ROWS, kind="likely")
        self.assertEqual(len(self.groups()), 2)
        self.save("群聊·测试 SAAS项目组-技术", ROWS, n=32)
        self.assertEqual(len(self.groups()), 3)

    def test_size_only(self):
        self.save(B, ROWS, n=80)
        self.assertEqual(len(self.groups()), 2)

    def test_conflicts(self):
        for index, value in [(3, "不同成员"), (4, "1122334455667788"), (5, 800)]:
            r = list(ROWS[1])
            r[index] = value
            self.assertIsNone(
                group_ocr.alignment({1: ROWS}, [ROWS[0], tuple(r), *ROWS[2:]])
            )
        self.assertIsNone(group_ocr.alignment({1: ROWS, 2: ROWS}, ROWS))
        self.assertIsNone(group_ocr.alignment({1: ROWS}, ROWS[:3]))

    def test_repeat_different_time(self):
        row = list(ROWS[-1])
        row[5] += 60
        self.save(A, [tuple(row)])
        self.assertEqual(self.groups(), [(A, 7)])

    def test_clipped_first(self):
        rows = [
            (
                "other",
                "这是一条用于测试裁切后识别差异的长消息内容",
                1,
                None,
                "7777111177771111",
            ),
            *ROWS,
        ]
        fresh = [
            (
                "other",
                "这是一条用于测试裁切后识别多差异的长消息内容",
                1,
                None,
                "7777111177771111",
            ),
            *ROWS,
        ]
        self.assertEqual(group_ocr.alignment({1: rows}, fresh), (1, 0))
        fresh[0] = (
            "other",
            "这是一条用于测试裁切后识别不差异的长消息内容",
            1,
            None,
            "7777111177771111",
        )
        self.assertIsNone(group_ocr.alignment({1: rows}, fresh))

    def test_boundary_with_two_speakers_and_avatar_drift(self):
        def changed(row):
            return (
                row[0],
                row[1].replace("，", ","),
                row[2],
                row[3],
                f"{int(row[4], 16) ^ 15:016x}",
                *row[5:],
            )

        fresh = [changed(r) for r in ROWS[-3:]] + [
            (*ROWS[0][:1], "另一条独立消息", *ROWS[0][2:])
        ]
        self.assertEqual(group_ocr.alignment({1: ROWS}, fresh), (1, 3))
        self.assertIsNone(group_ocr.alignment({1: ROWS}, fresh, allow_bridge=False))
        self.assertIsNone(group_ocr.alignment({1: ROWS, 2: ROWS}, fresh))
        for field, value in [
            (1, "不同正文"),
            (3, "其他人"),
            (4, "aaaaaaaaaaaaaaaa"),
            (5, 900),
            (6, "import"),
        ]:
            bad = list(fresh[0])
            bad[field] = value
            self.assertIsNone(group_ocr.alignment({1: ROWS}, [tuple(bad), *fresh[1:]]))
        self.save(B, fresh)
        self.assertEqual(self.groups(), [(A, 7)])

    def test_last_character_requires_full_evidence(self):
        alias = A[:-1] + "木"
        self.save(alias, ROWS)
        self.assertEqual(self.groups(), [(A, 6)])
        self.save(alias, ROWS[-1:])
        self.assertEqual(self.groups(), [(A, 6)])
        self.assertFalse(
            group_ocr.related("群聊·社区服务中心第1", "群聊·社区服务中心第2")
        )

    def test_last_character_weak_then_strong(self):
        alias = A[:-1] + "木"
        self.save(alias, ROWS[:2])
        self.assertEqual(len(self.groups()), 2)
        self.save(alias, ROWS)
        self.assertEqual(self.groups(), [(A, 6)])
        self.save(alias, ROWS[-1:])
        self.assertEqual(self.groups(), [(A, 6)])

    def test_delayed_full_replay_needs_two_avatars_and_distinct_times(self):
        from collector.overlap import repeated_group_view

        old = [*ROWS, ("me", "我来确认本周的计划", 1, None, None, 240, "wechat", 300)]
        later = [(*r[:7], r[7] + 1100) for r in old]
        later[1] = (*later[1][:3], "True", *later[1][4:])
        self.assertTrue(repeated_group_view(old, later))
        later[-1] = (*later[-1][:7], 2101)
        self.assertFalse(repeated_group_view(old, later))
