import io
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

from archive_tools import backup, imports
from viewer import snapshot

ROW = "·小林\n2026年4月17日 11:20\n入口在东门\n请签到\n"
TEXT = (ROW + "·阿青\n2026年4月17日 11:21\n收到\n" * 2).encode()


def pack(path="附件/图片.png"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("分享/聊天记录.txt", TEXT)
        z.writestr(path, b"example")
    return buf.getvalue()


class Library(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name) / "wechat"
        self.root.mkdir()

    def add(self, data, target=""):
        return imports.save(
            self.root,
            data,
            {
                "title": "群聊·市集",
                "group": True,
                "me": "小林",
                "hash": imports.sha(data),
                "target": target,
            },
        )

    def test_roundtrip(self):
        data = pack()
        self.assertEqual(imports.preview(data)["count"], 3)
        key = self.add(data)["id"]
        self.assertTrue(self.add(data)["duplicate"])
        self.assertEqual(self.add(TEXT, key)["matched"], 3)
        chat = snapshot(self.root)[0]
        self.assertEqual(len(chat["messages"]), 3)
        self.assertEqual(chat["messages"][0]["body"], "入口在东门\n请签到")
        self.assertEqual(chat["messages"][0]["sender"], "me")
        h = imports.journal(self.root)[1]["files"][0]["id"]
        self.assertEqual(imports.asset(self.root, h).read_bytes(), b"example")
        password = "test archive only"
        enc = backup.export(self.root, password, {"wechat.learn": "false"})
        self.assertNotIn(b"example", enc)
        for word, blob in [(password + "x", enc), (password, enc[:-2] + b"xx")]:
            with self.assertRaises(ValueError):
                backup.restore(self.root, word, blob)
        result = backup.restore(self.root, password, enc)
        folder = self.root.parent / result["folder"]
        self.assertNotEqual(folder, self.root)
        self.assertEqual(snapshot(folder), snapshot(self.root))
        self.assertEqual(result["settings"]["wechat.learn"], "false")
        self.assertEqual(imports.asset(folder, h).read_bytes(), b"example")

    def test_ocr(self):
        text = "".join(ROW.replace("入口在东门", f"入口{i}") for i in range(4))
        key = self.add(text.encode())["id"]
        with (
            closing(
                sqlite3.connect(self.root / ("watch-" + key) / "history.sqlite")
            ) as db,
            db,
        ):
            db.execute("UPDATE messages SET message_at=NULL,time_source='unknown'")
        diff = self.add((text + ROW).encode(), key)
        self.assertEqual((diff["matched"], diff["added"]), (4, 1))
        self.assertTrue(
            all(r["message_at"] for r in snapshot(self.root)[0]["messages"])
        )
        self.assertEqual(
            self.add(ROW.replace("11:20", "11:22").encode(), key)["added"], 1
        )

    def test_reject(self):
        for data in [
            b"bad",
            pack("../unsafe"),
            pack("C:\\..\\bad"),
            ROW.replace("11:20", "25:66").encode(),
        ]:
            with self.assertRaises(ValueError):
                imports.preview(data)
        with self.assertRaises(ValueError):
            self.add(TEXT, "../other")
        with self.assertRaises(ValueError):
            imports.asset(self.root, "../x")
        self.assertFalse((self.root.parent / "unsafe").exists())
