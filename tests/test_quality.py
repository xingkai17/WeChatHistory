import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from archive_tools import quality, vault
from collector.member_names import resolve_members
from collector.message_time import markers, parse_label
from collector.overlap import recent_overlap
from collector.passive import prepare_index
from collector.watch import Archive

KEY = "a" * 16


def row(body, nick="小林", at=1000):
    return ("other", body, 1.0, nick, None, None, "unknown", at)


A = row("今天上午确认第一版海报")
B = row("下周三下午布置展览现场")
C = row("请确认入口位置")


def seed(root):
    with closing(sqlite3.connect(root / "conversations.sqlite")) as db, db:
        prepare_index(db)
        db.execute(
            "INSERT INTO conversations VALUES(?,?,2,8,0,0,1000)", (KEY, "群聊·春日市集")
        )
    a = Archive(root / ("watch-" + KEY))
    with closing(a.db) as db, db:
        db.execute("CREATE TABLE visible_text(body TEXT)")
        for s, rows in enumerate(
            [
                [row(A[1], None, None), B, C],
                [row("保留开头"), (*A[:5], 960, "wechat", 900), B, C, row("保留结尾")],
            ],
            1,
        ):
            db.executemany(
                "INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?)",
                [(s, i, *r) for i, r in enumerate(rows, 1)],
            )


class QualityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        seed(self.root)
        self.archive = Archive(self.root / ("watch-" + KEY))
        self.addCleanup(self.archive.db.close)

    def rows(self):
        return self.archive.db.execute(
            "SELECT * FROM messages ORDER BY segment,seq"
        ).fetchall()

    def test_repair(self):
        before = self.rows()
        (item,) = quality.inspect(self.root)["items"]
        self.assertTrue(item["unknown"])
        for op in ["enrich", "repair"]:
            quality.repair(self.root, dict(item, op=op))
            after = self.rows()
            self.assertEqual(after[0][5:9], ("小林", None, 960, "inferred"))
            self.assertEqual(len(after), 8 if op == "enrich" else 5)
            self.assertEqual(after[-1][3], "保留结尾")
            with self.assertRaises(ValueError):
                quality.repair(self.root, dict(item, op=op))
            (undo,) = quality.inspect(self.root)["undo"]
            quality.repair(self.root, dict(undo, op="undoRepair"))
            self.assertEqual(self.rows(), before)

    def test_undo_guard(self):
        (item,) = quality.inspect(self.root)["items"]
        quality.repair(self.root, dict(item, op="repair"))
        self.archive.add([row("新消息")])
        (undo,) = quality.inspect(self.root)["undo"]
        with self.assertRaises(ValueError):
            quality.repair(self.root, dict(undo, op="undoRepair"))
        self.assertEqual(self.rows()[-1][3], "新消息")

    def test_protected(self):
        with self.archive.db as db:
            db.execute("UPDATE messages SET time_source='import' WHERE segment=2")
        (item,) = quality.inspect(self.root)["items"]
        self.assertTrue(item["reason"])
        with self.assertRaises(ValueError):
            quality.repair(self.root, dict(item, op="repair"))

    def test_short(self):
        for t in [1000, 1000, 90000]:
            self.archive.add([row("好", at=t)])
        self.assertEqual(len(self.rows()), 10)

    def test_members(self):
        key = "a" * 16
        msgs = [
            {"sender": "other", "nickname": n, "avatar_key": k}
            for n, k in [("Lee", key), ("LEE", key), (None, "b" + key[1:])]
        ]
        resolve_members(msgs)
        self.assertEqual(msgs[-1]["nickname"], "Lee")
        old = [A, row("好的。"), B]
        self.assertTrue(recent_overlap({1: old}, [A, row("好的."), B, C], group=True))
        self.assertFalse(
            recent_overlap({1: old}, [A, row("好的.", "小张"), B, C], group=True)
        )

    def test_clock(self):
        now = datetime(2026, 5, 2, 10)
        boxes = [
            ("昨天", 0.43, 0.3, 0.05, 0.02, 0.9),
            ("lO∶O5", 0.49, 0.3, 0.08, 0.02, 0.9),
        ]
        self.assertEqual(
            markers(boxes, 600, 800, now=now), [(192, parse_label("昨天10:05", now))]
        )

    @unittest.skipUnless(shutil.which("node"), "Node.js")
    def test_worker(self):
        with (
            patch.object(vault, "DEST", self.root / "temp-vault"),
            patch.object(vault, "reader", None),
        ):
            cfg = vault.manage(
                self.root,
                {
                    "op": "vaultConfig",
                    "enabled": True,
                    "scope": KEY,
                    "confirm": True,
                    "projects": ["春日市集"],
                },
            )
            self.assertTrue(cfg["enabled"], cfg)
            note = next(vault.DEST.rglob(KEY + ".md"))
            self.assertIn("[[WeChatHistory/", note.read_text())
            vault.tick(self.root)
            self.assertEqual(vault.settings(self.root)["updated"], 0)
            self.archive.add([row("新增展览入口")])
            vault.tick(self.root)
            self.assertIn("新增展览入口", note.read_text())
            note.write_text("个人批注")
            vault.tick(self.root)
            self.assertFalse(vault.settings(self.root)["enabled"])
            self.assertEqual(note.read_text(), "个人批注")
