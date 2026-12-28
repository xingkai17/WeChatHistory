import datetime
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from analysis.analyst import Analyst, digest, semantic_links, periods, update_skill


class FakeEncoder:
    labels = np.eye(7, 8, dtype=np.float32)
    np = np

    def __init__(self):
        self.seen = []

    def encode(self, texts):
        self.seen.extend(texts)
        return np.stack([self.labels[4]] * len(texts))


def archive(*texts):
    return [dict(id='abcdef', category='', messages=[
        dict(sender='me', body=t, segment=1, message_at=None) for t in texts])]


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('CREATE TABLE vectors(key TEXT PRIMARY KEY,data BLOB);'
                              'CREATE TABLE reports(period TEXT PRIMARY KEY,hash TEXT,summary TEXT);'
                              'CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, CODEX_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.worker = Analyst(self.root, None)
        self.worker.encoder = FakeEncoder()

    def test_reuse_and_correction(self):
        a, b, c = '收款失败请排查', '收款失败已修复', '目前还没有处理'
        self.worker.sync(self.db, archive(a, b, a))
        self.worker.sync(self.db, archive(a, b, a))
        self.assertEqual(len(self.worker.encoder.seen), 2)
        rows = self.worker.annotate(archive(a, b))[0]['messages']
        self.assertEqual(rows[0]['followup'], 1)
        self.assertNotIn('followup', self.worker.annotate(archive(a,c))[0]['messages'][0])
        self.worker.sync(self.db, archive(a, c))
        self.assertEqual(len(self.worker.encoder.seen), 3)
        self.assertNotIn(digest(b), self.worker.index[0])

    def test_no_unordered_or_negated_resolution(self):
        for text,segment in [('登录失败已修复吗',1),('登录失败已修复',2),('登录失败未解决',1)]:
            chat = archive('登录失败怎么办',text)[0]
            chat['messages'][1]['segment']=segment
            for m in chat['messages']:
                m['key']=digest(m['body'])
            semantic_links(chat, {m['key']:np.ones(1) for m in chat['messages']})
            self.assertNotIn('followup',chat['messages'][0])

    def test_skill_preserves_manual_edits(self):
        path = self.root/'SKILL.md'
        path.write_text('one')
        update_skill(path, 'one', self.db)
        update_skill(path, 'two', self.db)
        self.assertEqual(path.read_text(),'two')
        path.write_text('custom')
        update_skill(path, 'new', self.db)
        self.assertEqual(path.read_text(),'custom')

    def test_report_boundaries(self):
        day = datetime.datetime(2026,12,30,12).timestamp()
        rows = periods([[day,'c','我','测试通过'],[day,'c','我','验证码 123456']])
        self.assertEqual(set(rows),{'日报2026-12-30','周报2026-12-28'})
        self.assertTrue(all(len(v)==1 for v in rows.values()))

    def test_generated_reports_reused(self):
        def snapshot():
            data = archive('支付问题已修复')
            data[0]['messages'][0]['message_at']=1700000000
            return data
        jobs = self.worker.sync(self.db, snapshot())
        self.assertEqual(len(jobs),2)
        with patch('analysis.analyst.infer',return_value='离线摘要'):
            for job in jobs:
                self.worker.report(self.db,job)
        self.assertEqual(self.worker.sync(self.db,snapshot()),[])
