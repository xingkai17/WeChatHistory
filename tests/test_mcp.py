import hashlib
import importlib.util
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from wechat_mcp import archive


class Fixture:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / "demo"
        self.root = Path(tmp.name) / "output" / "wechat"
        self.root.mkdir(parents=True)
        self.ids = ["a" * 16, "b" * 32]
        with closing(sqlite3.connect(self.root / "conversations.sqlite")) as db, db:
            db.executescript("""
                CREATE TABLE conversations(id,title,updated);
                CREATE TABLE group_summary(id,category);
            """)
            db.executemany(
                "INSERT INTO conversations VALUES(?,?,1)",
                zip(self.ids, ["测试项目", "测试伙伴"]),
            )
            db.execute(
                "INSERT INTO group_summary VALUES(?, '普通微信群')", (self.ids[0],)
            )
        for i, key in enumerate(self.ids):
            folder = self.root / ("watch-" + key)
            folder.mkdir()
            with closing(sqlite3.connect(folder / "history.sqlite")) as db, db:
                if i:
                    db.executescript("""CREATE TABLE messages(segment,seq,sender,body);
                        INSERT INTO messages VALUES(1,1,'other','另一会话 Test');""")
                else:
                    db.executescript("""
                    CREATE TABLE messages(segment,seq,sender,body,nickname,avatar_key,
                        message_at,captured_at,time_source);
                    INSERT INTO messages VALUES
                      (1,1,'other','Test 排查问题','Alice','avatar-secret',1720000000,1720000002,'wechat'),
                      (1,2,'me','我明天跟进 Test',NULL,NULL,1720000000,1720000003,'inferred'),
                      (1,3,'other','请你确认 00000000000 demo@example.org',NULL,'avatar-secret',NULL,1720000004,'unknown'),
                      (2,1,'me','验证码 123456',NULL,NULL,NULL,NULL,'unknown');
                    """)


class ArchiveTests(Fixture, unittest.TestCase):
    def test_search_scope_and_order(self):
        first = archive.query(self.root, keyword="TeST", limit=1)
        self.assertEqual(first["total"], 3)
        self.assertEqual(first["next_offset"], 1)
        self.assertEqual(first["items"][0]["time_source"], "inferred")
        self.assertEqual(
            archive.query(self.root, keyword="Test", offset=2)["items"][0]["title"],
            "测试伙伴",
        )
        self.assertEqual(
            archive.query(self.root, topic="commitment", sender="me")["total"], 1
        )
        self.assertEqual(archive.query(self.root, chat_id=self.ids[1])["total"], 1)
        self.assertEqual(archive.query(self.root, nickname="ALICE")["total"], 2)
        self.assertEqual(archive.query(self.root, keyword="%")["total"], 0)

    def test_redaction_context_and_mutation(self):
        hits = archive.query(self.root, chat_id=self.ids[0])
        for secret in ("avatar-secret", "00000000000", "demo@example.org", "123456"):
            self.assertNotIn(secret, str(hits))
        row = hits["items"][0]
        self.assertTrue(row["avatar_match"])
        self.assertEqual(len(archive.context(self.root, row["ref"], 8)["items"]), 3)
        with self.assertRaises(ValueError):
            archive.context(self.root, row["ref"][:-1] + "zz", 1)
        with (
            closing(
                sqlite3.connect(self.root / ("watch-" + self.ids[0]) / "history.sqlite")
            ) as db,
            db,
        ):
            db.execute("UPDATE messages SET body='新消息'")
        with self.assertRaises(ValueError):
            archive.context(self.root, row["ref"], 1)

    def test_dates_stats(self):
        day = archive.stamp(1720000000)[:10]
        stats = archive.query(
            self.root, start=day, end=day, clock="message", stats=True
        )
        self.assertEqual(
            (stats["messages"], stats["me"], stats["excluded_undated"]), (2, 1, 3)
        )
        self.assertEqual(stats["candidate_counts"]["commitment"], 1)
        self.assertNotIn("Alice", str(stats))
        self.assertEqual(
            archive.query(self.root, start=day, clock="capture")["total"], 3
        )
        with self.assertRaises(ValueError):
            archive.query(self.root, start="2026-12-31", end="2026-01-01")

    def test_no_write_or_path_escape(self):
        with self.assertRaises(ValueError):
            archive.query(self.root, chat_id="../secret")
        with (
            self.assertRaises(sqlite3.OperationalError),
            archive.reader(self.root, self.root / "conversations.sqlite") as db,
        ):
            db.execute("DELETE FROM conversations")
        file = self.root / ("watch-" + self.ids[0]) / "history.sqlite"
        file.unlink()
        self.assertEqual(archive.query(self.root)["unavailable_chats"], 1)
        self.assertFalse(file.exists())
        try:
            file.symlink_to(self.root / ("watch-" + self.ids[1]) / "history.sqlite")
        except OSError:
            self.skipTest("symlink unavailable")
        self.assertEqual(archive.query(self.root)["unavailable_chats"], 1)


@unittest.skipUnless(importlib.util.find_spec("mcp"), "install requirements-mcp.txt")
class ProtocolTest(Fixture, unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        base = Path(__file__).resolve().parents[1]
        files = [
            "project_paths.py",
            "collector/__init__.py",
            "collector/member_names.py",
            "wechat_mcp/__init__.py",
            "wechat_mcp/archive.py",
            "wechat_mcp/server.py",
        ]
        for file in files:
            dest = self.project / file
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(base / file, dest)

        def digest():
            return {
                p: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.root.rglob("*")
                if p.is_file()
            }

        before = digest()
        config = StdioServerParameters(
            command=sys.executable,
            args=["-I", "-B", str(self.project / "wechat_mcp/server.py")],
        )
        async with (
            stdio_client(config) as (source, sink),
            ClientSession(source, sink) as client,
        ):
            await client.initialize()
            tools = (await client.list_tools()).tools
            self.assertEqual(len(tools), 4)
            self.assertTrue(all(t.annotations.readOnlyHint for t in tools))

            async def query(name, **args):
                result = await client.call_tool(name, args)
                self.assertFalse(result.isError, str(result.content)[:300])
                return result.structuredContent

            chat = (await query("list_chats", keyword="项目"))["items"][0]
            results = await query(
                "search_messages",
                chat_id=chat["chat_id"],
                sender="me",
                topic="commitment",
            )
            ref = results["items"][0]["ref"]
            self.assertEqual(len((await query("read_context", ref=ref))["items"]), 3)
            self.assertEqual((await query("analyze_activity"))["messages"], 5)
            for invalid in [
                {"limit": 31},
                {"chat_id": "../../x"},
                {"sender": "invalid"},
            ]:
                self.assertTrue(
                    (await client.call_tool("search_messages", invalid)).isError
                )
        self.assertEqual(before, digest())
