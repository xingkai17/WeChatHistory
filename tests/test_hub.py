"""Integration checks with synthetic shares and temporary profiles."""

import io
import json
import sqlite3
import tempfile
import time
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from archive_tools import automatic, imports, profiles, review, service
from collector import passive
from tests.test_automatic import BASE, transcript
from viewer import snapshot


class Hub(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.raw = transcript(BASE)
        self.title = "群聊·春日市集"
        self.key = self.save(self.raw)["id"]
        self.history = self.root / ("watch-" + self.key) / "history.sqlite"

    def save(self, data):
        return imports.save(
            self.root,
            data,
            {
                "title": self.title,
                "hash": imports.sha(data),
                "target": getattr(self, "key", ""),
            },
        )

    def test_rollback_and_conflicting_edit(self):
        before = snapshot(self.root)
        more = transcript(BASE + [("乙", 21, "签到")])
        self.save(more)
        with self.assertRaises(ValueError):
            review.undo(self.root, imports.sha(self.raw))
        review.undo(self.root, imports.sha(more))
        self.assertEqual(snapshot(self.root), before)
        self.save(more)
        with closing(sqlite3.connect(self.history)) as db, db:
            db.execute("UPDATE messages SET body='人工订正' WHERE seq=1")
        with self.assertRaises(ValueError):
            review.undo(self.root, imports.sha(more))

    def test_undo_new_and_duplicate(self):
        self.assertTrue(self.save(self.raw + b"\n")["duplicate"])
        review.undo(self.root, imports.sha(self.raw))
        self.assertEqual(snapshot(self.root), [])
        self.assertEqual(imports.journal(self.root), [])

    def test_identity_preview_conflicts(self):
        with closing(sqlite3.connect(self.history)) as db, db:
            db.execute(
                "UPDATE messages SET avatar_key=CASE WHEN seq<3 THEN 'a' ELSE 'b' END"
            )
            db.execute("UPDATE messages SET nickname=NULL WHERE seq=2")
        automatic.config(
            self.root, {"enabled": False, "scope": self.key, "names": ["ARI", "丙"]}
        )
        payload = {"scope": self.key}
        info = review.correct(self.root, payload)
        self.assertEqual((info["count"], info["conflicts"]), (2, 1))
        self.assertFalse(
            any(m["sender"] == "me" for m in snapshot(self.root)[0]["messages"])
        )
        review.correct(self.root, {**payload, "token": info["token"]})
        self.assertEqual(
            [m["sender"] for m in snapshot(self.root)[0]["messages"]],
            ["me", "me", "other", "other"],
        )

    def test_learned_hint(self):
        stamp = time.time()
        (self.root / "last-group.json").write_text(json.dumps([self.title, stamp]))
        self.assertFalse(review.hint(self.root, stamp + 55))
        rows = imports.parse(transcript([("乙", 21, "新话题"), ("丁", 25, "明天见")]))
        self.assertIsNone(automatic.identify(self.root, rows, {}))
        self.assertEqual(
            automatic.identify(
                self.root, rows, {}, [], review.hint(self.root, stamp + 3)
            ),
            (self.key, self.title),
        )

    def test_isolation(self):
        key = profiles.manage(self.root, {"name": "演示"})["items"][-1]["id"]
        other = profiles.resolve(self.root, key)
        with self.assertRaises(ValueError):
            profiles.resolve(self.root, "../")
        with self.assertRaises(ValueError):
            service.process(other, {"op": "inbox"})
        self.assertEqual(snapshot(other), [])
        profiles.manage(self.root, {"capture": key})
        with (
            patch.object(passive, "ROOT", self.root),
            patch.object(passive, "capture_root", self.root),
        ):
            self.assertEqual(passive.select_archive(), other)
            passive.store("示例", [("me", "签到", 1.0)], [])
        self.assertEqual(snapshot(other)[0]["title"], "示例")
        self.assertEqual(len(snapshot(self.root)), 1)
        profiles.manage(self.root, {"capture": ""})
        self.assertEqual(profiles.capture(self.root), self.root)

    def test_document_index(self):
        from openpyxl import Workbook
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        pdf = io.BytesIO()
        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=200)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        content = DecodedStreamObject()
        content.set_data(b"BT /F1 10 Tf 10 10 Td (market) Tj ET")
        page[NameObject("/Contents")] = content
        writer.write(pdf)
        sheet = io.BytesIO()
        book = Workbook()
        book.active.append(["market", 12, "=1+1"])
        book.save(sheet)
        word = io.BytesIO()
        with zipfile.ZipFile(word, "w") as z:
            z.writestr("word/document.xml", "<doc><p><t>market</t></p></doc>")
        pack = io.BytesIO()
        with zipfile.ZipFile(pack, "w") as z:
            z.writestr("聊天记录.txt", self.raw)
            for ext, file in [("docx", word), ("xlsx", sheet), ("pdf", pdf)]:
                z.writestr("test." + ext, file.getvalue())
        self.save(pack.getvalue())
        for f in imports.journal(self.root)[0]["files"]:
            data = service.process(self.root, {"op": "document", "id": f["id"]})
            self.assertIn("market", data["text"])
            self.assertNotIn("=1+1", data["text"])
        query = {"op": "docSearch", "term": "MARKET"}
        self.assertEqual(len(service.process(self.root, query)["hits"]), 3)
        review.undo(self.root, imports.sha(pack.getvalue()))
        self.assertEqual(service.process(self.root, query)["hits"], [])
