import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from viewer import reader, snapshot


class ViewerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.key = "a" * 16
        with closing(sqlite3.connect(self.root / "conversations.sqlite")) as db:
            db.executescript("""
                CREATE TABLE conversations(id,title,updated);
                CREATE TABLE group_summary(id,category,members);
                CREATE TABLE contact_ids(id,token);
            """)
            db.execute("INSERT INTO conversations VALUES (?, '示例', 2)", (self.key,))
            db.execute("INSERT INTO conversations VALUES ('../bad', '旧记录', 1)")
            db.execute(
                "INSERT INTO group_summary VALUES (?, '普通微信群', 7)", (self.key,)
            )
            db.commit()

    def test_missing_archive_is_not_created(self):
        self.assertTrue(all(c["unavailable"] for c in snapshot(self.root)))
        self.assertFalse(list(self.root.glob("watch-*")))

    def test_readonly(self):
        with (
            reader(self.root / "conversations.sqlite") as db,
            self.assertRaises(sqlite3.OperationalError),
        ):
            db.execute("DELETE FROM conversations")

    def test_order_and_extra(self):
        folder = self.root / ("watch-" + self.key)
        folder.mkdir()
        with closing(sqlite3.connect(folder / "history.sqlite")) as db:
            db.executescript("""
                CREATE TABLE messages(segment,seq,sender,body);
                CREATE TABLE visible_text(body);
                INSERT INTO messages VALUES (2,1,'other','B'),(1,1,'me','A');
                INSERT INTO visible_text VALUES ('卡片');
            """)
        chat, bad = snapshot(self.root)
        self.assertEqual([m["body"] for m in chat["messages"]], ["A", "B"])
        self.assertEqual(chat["extra"], ["卡片"])
        self.assertEqual(chat["category"], "普通微信群")
        self.assertTrue(bad["unavailable"])
