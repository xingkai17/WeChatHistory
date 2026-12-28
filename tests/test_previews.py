import tempfile
import unittest
from pathlib import Path
import numpy as np

from collector.previews import Store, coverage, sidebar, banner


class PreviewTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=Store(self.root)

    def test_sidebar(self):
        im=np.full((600,300,3),224,np.uint8)
        im[60:80,75:105]=50
        im[55:63,103:111]=(0,0,255)
        row=[('项目群',117/300,.10,.2,16/600,.9),('19:10',.86,.10,.1,.02,.9)]
        def scan(text):
            return sidebar(im,row+[(text,116/300,80/600,.45,.02,.95)])
        self.assertEqual(scan('[12条] 小王：明天开会'),[('项目群','小王：明天开会','19:10','12')])
        self.assertEqual(scan('你好')[0][-1],'红点')
        self.assertEqual(scan('[草稿]还没发送'),[])
        self.assertEqual(sidebar(im,row),[])

    def test_notification(self):
        self.assertIsNone(banner(['微信']))
        self.assertIsNone(banner(['联系人','你收到了一条新消息']))
        self.assertIsNone(banner(['联系人','内容已隐藏']))
        self.assertEqual(banner(['联系人','有空么']),('联系人','有空么','',''))

    def test_merge_and_match(self):
        side=('项目群','小王：今天的进度...','10:00','红点')
        self.store.write('sidebar',[side],now=1000)
        self.store.write('notification',[('项目群','小王：今天的进度怎么样','','')],now=1010)
        self.store.write('sidebar',[side],now=1020)
        chat=dict(id='1',title='群聊·项目群',category='普通微信群',messages=[
            dict(body='今天的进度怎么样',sender='other',nickname='小王',captured_at=1100)])
        rows=coverage(self.root,[chat])['items']
        self.assertEqual(len(rows),1)
        self.assertTrue(rows[0]['matched'] and rows[0]['notification'] and rows[0]['sidebar'])
        self.assertFalse(coverage(self.root,[chat,chat])['items'][0]['matched'])
        chat['messages'][0]['nickname']='另一人'
        self.assertFalse(coverage(self.root,[chat])['items'][0]['matched'])
        self.store.write('sidebar',[(side[0],side[1],'10:01','')],now=1060)
        self.assertEqual(len(coverage(self.root,[])['items']),2)

    def test_do_not_invent_match(self):
        for t in [1000,1040]:
            self.store.write('notification',[('同名','好','','')],now=t)
        chat=dict(id='1',title='同名',category=None,messages=[dict(body='好',sender='other',captured_at=1050)])
        rows=coverage(self.root,[chat])['items']
        self.assertEqual(len(rows),2)
        self.assertFalse(any(r['matched'] for r in rows))
