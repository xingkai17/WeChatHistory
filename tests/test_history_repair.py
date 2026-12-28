import tempfile
import unittest
from pathlib import Path

from collector.watch import Archive


def bubble(text, name=None, key=None, clock=None):
    return ("other", text, 1.0, name, key, clock, "wechat" if clock else "unknown", 100)


class RepairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a = Archive(Path(tmp.name))
        self.addCleanup(self.a.db.close)
        self.first = bubble("@someone first long message")
        self.second = bubble("the other message", "Tom", "ab")
        self.named = bubble("＠someone first long message", "Lee", "cd", 50)

    def test_unique_pair_preserves_body_time_and_replay(self):
        self.a.add([self.first, self.second], group=True)
        for _ in range(2):
            self.a.add([self.named, self.second], group=True)
        self.assertEqual(self.a.stats(), (1, 2, 0))
        self.assertEqual(
            self.a.db.execute(
                "select nickname,body,message_at,captured_at from messages where seq=1"
            ).fetchone(),
            ("Lee", self.first[1], 50, 100),
        )

    def test_ambiguous_pair_never_relabels_old(self):
        self.a.add(
            [self.first, self.second, bubble("中间"), self.first, self.second],
            group=True,
        )
        self.a.add([self.named, self.second], group=True)
        self.assertEqual(
            self.a.db.execute(
                "select count(*) from messages where segment=1 and nickname='Lee'"
            ).fetchone()[0],
            0,
        )

    def test_same_words_conflicting_speaker(self):
        self.a.add([self.first, self.second], group=True)
        self.a.add([self.named, bubble(self.second[1], "Jane", "ab")], group=True)
        self.assertEqual(self.a.stats(), (2, 4, 0))
        self.assertIsNone(
            self.a.db.execute(
                "select nickname from messages where segment=1 and seq=1"
            ).fetchone()[0]
        )

    def test_gap_preserves_unseen_and_adds_new_tail_once(self):
        third = bubble("third")
        self.a.add([self.first, self.second, third, bubble("unseen")], group=True)
        for _ in range(2):
            self.a.add([self.named, self.second, third, bubble("later")], group=True)
        self.assertEqual(self.a.stats(), (2, 5, 0))
        self.assertEqual(
            self.a.db.execute(
                "select count(*) from messages where nickname='Lee'"
            ).fetchone()[0],
            1,
        )

    def test_verified_overlap_reuses_same_label_fingerprint(self):
        a, b = "000006072b180000", "000006273f180000"
        self.a.add([self.first, bubble("verified overlap", "Lee", a)], group=True)
        self.a.add(
            [
                bubble("another", "Lee", b),
                self.first,
                bubble("verified overlap", "Lee", b),
            ],
            group=True,
        )
        self.assertEqual(
            self.a.db.execute(
                "SELECT DISTINCT avatar_key FROM messages WHERE nickname='Lee'"
            ).fetchall(),
            [(a,)],
        )

    def test_short_repeated_replies_do_not_match(self):
        self.a.add([bubble("好"), bubble("嗯")], group=True)
        self.a.add([bubble("好", "Lee"), bubble("嗯")], group=True)
        self.assertEqual(self.a.stats(), (2, 4, 0))
