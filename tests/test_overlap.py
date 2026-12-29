import tempfile
import unittest
from pathlib import Path

from collector.overlap import recent_overlap
from collector.watch import Archive


def row(text, sender="other", at=1000, score=1.0):
    return sender, text, score, None, None, None, "unknown", at


A = row("今天上午确认第一版海报")
B = row("下周三下午布置展览现场")
C = row("我来核对", "me")


class OverlapTests(unittest.TestCase):
    def test_two_bubble_extension_and_reverse(self):
        for old, new in [([C, A, B], [A, B, C]), ([A, B, C], [C, A, B])]:
            self.assertEqual(recent_overlap({1: old}, new), (1, [C, A, B, C]))

    def test_uncertain(self):
        for fresh in [
            [A, row(B[1], "me")],
            [A, row(B[1], at=1301)],
            [A, (*B[:6], "import", 1000)],
            [A, (*B[:7], None)],
            [A, A],
            [row("好"), row("收到")],
        ]:
            self.assertIsNone(recent_overlap({1: [A, B]}, fresh))
        self.assertIsNone(recent_overlap({1: [A, B], 2: [A, B]}, [A, B, C]))
        self.assertIsNone(recent_overlap({1: [A, B, A, B]}, [A, B]))

    def test_long_alternating_runs(self):
        rows = [row(f"现场活动准备第{i}步") for i in range(8)]
        fresh = [(*r[:7], 1010 if i < 4 else 1350) for i, r in enumerate(rows)]
        self.assertEqual(recent_overlap({1: rows}, fresh), (1, rows))
        distant = [(*r[:7], 1350) for r in rows]
        self.assertIsNone(recent_overlap({1: rows}, distant))

    def test_time_and_speaker_conflicts(self):
        base = (*A[:3], "甲", None, 900, "wechat", 1000)
        for conflict in [
            (*base[:5], 960, "wechat", 1000),
            (*base[:3], "乙", *base[4:]),
        ]:
            self.assertIsNone(recent_overlap({1: [base, B]}, [conflict, B, C]))

    def test_no_loose_substitution(self):
        for x, y in [("费用是20元", "费用是30元"), ("可以", "不可以"), ("00", "01")]:
            old = [A, row(x, score=0.3), B]
            new = [A, row(y, score=0.3), B]
            self.assertIsNone(recent_overlap({1: old}, new))

    def test_reject_weak_or_multiple_variants(self):
        x = row("活动结束才离场", score=0.5)
        y = row("活动结束オ离场", score=0.5)
        for old, new in [
            ([x, A, B], [y, A, B]),
            ([A, B, x], [A, B, y]),
            ([A, x, x, B], [A, y, y, B]),
            ([A, x, B], [A, row(y[1]), B]),
            ([A, x, B], [A, row(y[1], "me", score=0.5), B]),
            ([A, x, B], [A, (*y[:7], 1601), B]),
        ]:
            self.assertIsNone(recent_overlap({1: old}, new))

    def test_live_replay_and_earliest_capture(self):
        for x, y in [("原来今天才开放", "原来今天オ开放"), ("0•", "00")]:
            old = [A, row(x, "me", score=0.3), B]
            new = [A, row(y, "me", score=0.3), B, C]
            with tempfile.TemporaryDirectory() as directory:
                store = Archive(Path(directory))
                try:
                    store.add(old)
                    store.add(new)
                    store.add(new)
                    self.assertEqual(store.stats(), (1, 4, 2))
                    self.assertEqual(
                        store.db.execute(
                            "SELECT body FROM messages WHERE seq=2"
                        ).fetchone(),
                        (x,),
                    )
                finally:
                    store.db.close()
            later = old + [row(C[1], "me", at=1100)]
            self.assertEqual(recent_overlap({1: later}, new)[1][-1][7], 1000)
