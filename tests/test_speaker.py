import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from collector.history import merge
from collector.passive import store
from collector.speaker import identify
from collector.watch import Archive, Pages
from viewer import snapshot


class SpeakerTests(unittest.TestCase):
    def setUp(self):
        self.image = np.full((400, 700, 3), 249, np.uint8)
        self.image[26:37, 62:100] = 165
        self.image[29:55, 20:46] = np.random.default_rng(3).integers(
            0, 255, (26, 26, 3), dtype=np.uint8
        )
        self.hit = [("小雨", 0.02, 0.2, 0.1, 0.6, 0.5)]
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_name(self):
        with patch("collector.speaker.ocr", return_value=self.hit):
            name, key = identify(self.image, 45, 60)
            self.assertEqual(name, "小雨")
            self.assertTrue(key)
            self.assertEqual(identify(self.image, 10, 60), (None, None))
        with patch("collector.speaker.ocr", side_effect=[self.hit, [], []]):
            self.assertEqual(identify(self.image, 45, 60), (None, key))

    def test_rescue_needs_agreement(self):
        with patch("collector.speaker.ocr", side_effect=[[], self.hit, self.hit]):
            self.assertEqual(identify(self.image, 45, 60)[0], "小雨")
        conflict = [("小雪", *self.hit[0][1:])]
        with patch("collector.speaker.ocr", side_effect=[self.hit, [], conflict]):
            self.assertIsNone(identify(self.image, 45, 60)[0])

    def test_ascii_case_only(self):
        def hit(name):
            return [(name, *self.hit[0][1:])]

        with patch("collector.speaker.ocr", side_effect=[hit("rOSE"), hit("rose")]):
            self.assertEqual(identify(self.image, 45, 60)[0], "rOSE")
        with patch("collector.speaker.ocr", side_effect=[hit("rOSE"), hit("r0se")]):
            self.assertEqual(identify(self.image, 45, 60), (None, None))

    def test_avatar_inference_is_scoped_and_reversible(self):
        from collector.member_names import resolve_members

        def msg(name, key):
            return {"nickname": name, "avatar_key": key, "sender": "other"}

        rows = [
            msg(None, "a"),
            msg("rOSE", "a"),
            msg("rose", "a"),
            msg("rose", "b"),
            msg(None, None),
        ]
        resolve_members(rows)
        self.assertTrue(rows[0]["avatar_match"])
        self.assertEqual([r["nickname"] for r in rows], ["rOSE"] * 4 + [None])
        self.assertEqual([r.get("variant") for r in rows], [1, 1, 1, 2, None])
        self.assertTrue(all("avatar_key" not in r for r in rows))
        other = [msg(None, "a")]
        resolve_members(other)
        self.assertIsNone(other[0]["nickname"])
        conflict = [msg("甲", "a"), msg("乙", "a"), msg(None, "a")]
        resolve_members(conflict)
        self.assertIsNone(conflict[-1]["nickname"])

    def test_avatar_reobservation(self):
        a = Archive(self.root)
        self.addCleanup(a.db.close)
        for name in [None, "rOSE", "rose", None]:
            a.add([("other", "好", 1, name, "a")])
        self.assertEqual(a.stats(), (1, 1, 0))
        self.assertEqual(
            a.db.execute("select nickname from messages").fetchone()[0], "rOSE"
        )
        a.add([("other", "好", 1, "rose", "b")])
        self.assertEqual(a.stats(), (2, 2, 0))

    def test_identical_bubble_cache_is_not_identity(self):
        with (
            patch(
                "collector.watch.boxes",
                return_value=[(45, 60, 40, 35, "other"), (150, 60, 40, 35, "other")],
            ),
            patch("collector.watch.recognize", return_value=[("other", "好", 1)]),
            patch(
                "collector.watch.identify", side_effect=[("小雨", "a"), ("小明", "b")]
            ) as lookup,
        ):
            self.assertEqual(
                [r[3] for r in Pages().read(self.image, group=True)], ["小雨", "小明"]
            )
            Pages().read(self.image)
            self.assertEqual(lookup.call_count, 2)

    def test_old_archive_and_conflicts(self):
        with sqlite3.connect(self.root / "history.sqlite") as db:
            db.execute(
                "CREATE TABLE messages(segment,seq,sender,body,confidence,PRIMARY KEY(segment,seq))"
            )
            db.execute("INSERT INTO messages VALUES(1,1,'other','好',1)")
        a = Archive(self.root)
        self.addCleanup(a.db.close)
        r = ("other", "好", 1, "小雨", "a")
        a.add([r])
        a.add([r])
        a.add([(*r[:4], "b")])
        self.assertEqual(
            a.db.execute(
                "SELECT nickname,avatar_key FROM messages WHERE nickname IS NOT NULL ORDER BY segment"
            ).fetchall(),
            [("小雨", "a"), ("小雨", "b")],
        )

    def test_overlap(self):
        old = [("other", str(i), 1, None, None) for i in range(5)]
        fresh = [("other", str(i), 1, "小雨", "a") for i in range(2, 6)]
        self.assertEqual(merge(old, fresh), old[:2] + fresh)
        self.assertEqual(merge(fresh, old), old[:2] + fresh)

    def test_group_view(self):
        rows = [("other", "好", 1, "小雨", k) for k in "aba"] + [("me", "好", 1)]
        store("群聊·示例", rows, [], root=self.root, members=6)
        data = snapshot(self.root)[0]["messages"]
        self.assertEqual([r.get("variant") for r in data], [1, 2, 1, None])
        self.assertNotIn("avatar_key", data[0])
