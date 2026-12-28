import io
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from archive_tools import backup, imports, service
from viewer import link_images, snapshot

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

    def test_mac_share_queue(self):
        name = "12345678-1234-1234-1234-123456789abc.zip"
        folder = self.root / "Inbox"
        folder.mkdir()
        with (
            patch.object(service, "INBOX", folder),
            patch.object(service.sys, "platform", "darwin"),
        ):
            target = ""
            for idx, data in enumerate([pack(), pack(), pack("文件/图片.png")]):
                path = folder / name
                path.write_bytes(data)
                self.assertEqual(
                    service.process(self.root, {"op": "inbox"})["pending"], [name]
                )
                info = service.process(self.root, {"op": "preview", "pending": name})
                self.assertTrue(path.exists())
                result = service.process(
                    self.root,
                    {
                        "op": "save",
                        "pending": name,
                        "hash": info["hash"],
                        "target": target,
                        "title": "群聊·市集",
                        "me": "小林",
                    },
                )
                target = result["id"]
                self.assertEqual(result["added"], 3 if idx == 0 else 0)
                self.assertFalse(path.exists())
                self.assertEqual(len(snapshot(self.root)[0]["messages"]), 3)

    def test_image_reference_must_be_unique_and_local_to_chat(self):
        key = self.add(pack())["id"]

        def images():
            chats = [
                {
                    "id": chat,
                    "messages": [{"time_source": "import", "body": "[图片] 图片.png"}],
                }
                for chat in [key, "other"]
            ]
            with closing(sqlite3.connect(self.root / "conversations.sqlite")) as db:
                link_images(db, chats)
            return [c["messages"][0].get("image_id") for c in chats]

        self.assertEqual(images(), [imports.sha(b"example"), None])
        with closing(sqlite3.connect(self.root / "conversations.sqlite")) as db, db:
            db.execute("INSERT INTO assets SELECT batch, 2, name, 'other' FROM assets")
        self.assertEqual(images(), [None, None])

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
