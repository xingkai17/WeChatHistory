import json
import runpy
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from collector.passive import store
from tests.test_group_ocr import ROWS, A, B

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "skills/wechat-duplicate-audit/scripts/audit.py"
)
audit = runpy.run_path(str(SCRIPT))["audit"]


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.index = self.root / "conversations.sqlite"
        store(A, ROWS, [], root=self.root, members=18, marker="plain")
        self.path = next(self.root.glob("watch-*/history.sqlite"))

    def test_readonly_and_display(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""INSERT INTO messages SELECT 2,seq,sender,body,confidence,nickname,
                avatar_key,message_at,time_source,captured_at FROM messages""")
        with closing(sqlite3.connect(self.index)) as db, db:
            db.execute("UPDATE conversations SET total=12,segments=2")
        before = {p: p.read_bytes() for p in self.root.rglob("*.sqlite")}
        r = audit(self.root, True)
        self.assertEqual(
            (r["raw"], r["folded"], r["visible"], r["review_spans"]), (12, 6, 6, 0)
        )
        self.assertFalse(r["errors"])
        self.assertNotIn(ROWS[0][1], json.dumps(r, ensure_ascii=False))
        self.assertEqual(
            before, {p: p.read_bytes() for p in self.root.rglob("*.sqlite")}
        )

    def test_missing_archive(self):
        self.path.unlink()
        r = audit(self.root)
        self.assertEqual((r["scanned"], len(r["errors"])), (0, 1))
        self.assertFalse(self.path.exists())

    def test_group_candidates_and_user_decision(self):
        store(B, ROWS, [], root=self.root, members=19, marker="plain")
        r = audit(self.root)
        self.assertEqual((len(r["group_pairs"]), r["strong_pairs"]), (1, 0))
        with closing(sqlite3.connect(self.index)) as db, db:
            db.execute("UPDATE group_info SET members=18")
        self.assertEqual(audit(self.root)["strong_pairs"], 1)
        with closing(sqlite3.connect(self.index)) as db, db:
            db.execute("UPDATE rename_candidates SET status='separate'")
        self.assertFalse(audit(self.root)["group_pairs"])

    def test_replay_within_segment(self):
        scan = runpy.run_path(str(SCRIPT))["within_segment"]
        self.assertEqual(list(scan(ROWS + ROWS, True)), [(0, 6, 6)])
        other = [(*r[:3], "另一个成员", *r[4:]) for r in ROWS]
        self.assertEqual(list(scan(ROWS + other, True)), [])
