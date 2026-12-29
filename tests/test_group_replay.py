import sqlite3
import tempfile
import unittest
from contextlib import closing
from itertools import permutations
from pathlib import Path

from archive_tools import quality
from collector.group_replay import plan
from collector.passive import prepare_index
from collector.watch import Archive


def row(text, stamp, source="wechat", seen=5000):
    return ("other", text, 0.5, "River", "aa" * 8, stamp, source, seen)


body = "这次的户外活动受天气影响调整时间，大家请再次确认登记信息并在出发前仔细核对集合地点。"
latest = [
    row(body, None, "unknown", 4860),
    row(
        "后续消息中说明了整个活动的安全注意事项以及出现特殊情况时应采取的措施",
        4800,
        seen=4860,
    ),
]
older = [
    row("这里是早期的讨论，请详细了解项目的背景资料（）", 1200),
    row("根据讨论的情况，请大家整理一份完整的资料清单", 1200, "inferred"),
    row("本周活动通知，下面是具体的活动安排", 2400),
    row(body, 2400, "inferred"),
]
again = [
    (r[0], r[1].replace("（", "C"), r[2], "RIVER", "ab" + "aa" * 7, *r[5:7], 5005)
    for r in older
]


class ReplayTest(unittest.TestCase):
    def test_replay_orders(self):
        for order in permutations([latest, older, again]):
            with tempfile.TemporaryDirectory() as tmp:
                a = Archive(Path(tmp))
                with closing(a.db):
                    for rows in order * 2:
                        a.add(rows, group=True)
                    for rows in order:
                        a.add([(*r[:7], r[7] + 3600) for r in rows], group=True)
                    self.assertEqual(a.stats(), (2, 5, 0))
                    self.assertEqual(
                        a.db.execute(
                            "select message_at,time_source,captured_at from messages where body=?",
                            (body,),
                        ).fetchall(),
                        [(2400, "inferred", 4860)],
                    )

    def test_conflicts(self):
        for field, value in [
            (1, "另一段同样长度但不同内容的文字"),
            (3, "Lee"),
            (4, "ff" * 8),
            (5, 2460),
            (6, "import"),
            (7, 5500),
        ]:
            changed = list(latest[0])
            changed[field] = value
            self.assertFalse(plan({1: [tuple(changed), latest[1]], 2: older}))
        self.assertFalse(plan({1: latest, 2: older, 3: latest}))
        self.assertFalse(plan({1: [latest[0], row("更早", 600)], 2: older}))
        self.assertFalse(
            plan({1: latest, 2: [*older[:2], row("另一时间", 2160), older[-1]]})
        )
        self.assertFalse(
            plan(
                {
                    1: older,
                    2: [
                        row("不要改变实际业务含义，哪怕其它三条都相同", 1200),
                        *again[1:],
                    ],
                }
            )
        )

    def test_delayed_replay_requires_distinctive_suffix(self):
        head = (*latest[0][:7], 9000)
        for tail in [row("好的", 4800), latest[1]]:
            groups = {1: older, 2: [tail], 3: [head, tail]}
            self.assertEqual(
                plan(groups, focus=3), {3: []} if tail == latest[1] else {}
            )
            self.assertFalse(plan({**groups, 4: [tail]}, focus=3))
            self.assertFalse(plan({**groups, 3: [head, row(tail[1], 4860)]}, focus=3))

    def test_atomic_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = "a" * 16
            title = "群聊·活动组"
            with closing(sqlite3.connect(root / "conversations.sqlite")) as db, db:
                prepare_index(db)
                db.execute(
                    "INSERT INTO conversations VALUES(?,?,3,10,0,0,5005)", (key, title)
                )
            a = Archive(root / ("watch-" + key))
            with closing(a.db):
                rows = [
                    (seg, i, *r)
                    for seg, view in enumerate([latest, older, again], 1)
                    for i, r in enumerate(view, 1)
                ]
                with a.db:
                    a.db.executemany(
                        "INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?)", rows
                    )
                params = {
                    "op": "reconcile_group",
                    "key": key,
                    "expected_removed": 5,
                    "version": quality.digest([title, rows]),
                }
                with self.assertRaises(ValueError):
                    quality.repair(root, {**params, "expected_removed": 6})
                self.assertEqual(a.stats()[1], 10)
                quality.repair(root, params)
                self.assertEqual(a.stats()[1], 5)
                with self.assertRaises(ValueError):
                    quality.repair(root, params)
                rec = quality.inspect(root)["undo"][0]
                quality.repair(root, dict(rec, op="undoRepair"))
                self.assertEqual(
                    a.db.execute(
                        "SELECT * FROM messages ORDER BY segment,seq"
                    ).fetchall(),
                    rows,
                )
