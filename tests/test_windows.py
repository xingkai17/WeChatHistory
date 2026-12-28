"""Synthetic Windows frames only. Never access a user's chat window in tests."""
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from collector.history import boxes
from collector.windows.capture import is_main, normalize, Window
from collector.windows.layout import locate, preview_rows
from collector.windows.__main__ import Reader, stable


def example():
    im = np.full((720, 1120, 3), 245, np.uint8)
    im[:, :310] = 237
    im[62, 310:] = im[532, 310:] = 217
    im[532:, 310:] = 255
    im[532, 310:] = 217
    im[130:166, 375:540] = 255
    im[230:266, 875:1040] = (109, 235, 149)
    im[128:160, 330:351] = 66
    im[228:260, 1052:1073] = 66
    cv2.putText(im, 'Hello', (388,155), 0, .7, (30,30,30), 2)
    cv2.putText(im, 'Thanks', (894,255), 0, .7, (30,30,30), 2)
    return im


class WindowsTests(unittest.TestCase):
    def test_window_allowlist(self):
        self.assertTrue(is_main("Weixin.exe","微信","Qt51514QWindowIcon",1000,650))
        for exe,title,cls in [('other.exe','微信','Qt'),('WeChat.exe','设置','Qt'),
                              ('Weixin.exe','微信','Chrome_WidgetWin_1')]:
            self.assertFalse(is_main(exe,title,cls,1000,650))

    def test_dpi_and_draft_exclusion(self):
        frame = cv2.cvtColor(example(), cv2.COLOR_BGR2BGRA)
        frame[580:610, 350:660] = (0,0,255,255)
        for dpi in (96,120,144,192):
            raw = cv2.resize(frame, None, fx=dpi/96, fy=dpi/96, interpolation=cv2.INTER_NEAREST)
            image = normalize(raw,dpi)
            layout = locate(image)
            chat = layout.body(image)
            self.assertFalse(np.any(chat[:,:,2] == 255))
            self.assertEqual([b[-1] for b in boxes(chat)], ['other','me'])

    def test_fail_closed(self):
        with self.assertRaises(ValueError):
            normalize(np.zeros((700,900,4),np.uint8),96)
        im = example()
        im[532,310:] = 245
        with self.assertRaises(ValueError):
            locate(im)
        with self.assertRaises(ValueError):
            locate(255-example())

    def test_sidebar(self):
        im = example()
        im[95:113,98:125] = 30
        rows = [('示例',138/310,95/720,.1,16/720,.9),('11:32',.81,95/720,.14,.02,.9),
                ('测试消息',138/310,115/720,.24,.02,.95)]
        self.assertEqual(preview_rows(im,locate(im),lambda _: rows),[('示例','测试消息','11:32','')])
        rows[2]=('[草稿]未发送',*rows[2][1:])
        self.assertEqual(preview_rows(im,locate(im),lambda _: rows),[])

    def test_session_change(self):
        from unittest.mock import Mock
        source = Mock(window=Window(1,2,96))
        source.get.return_value = cv2.cvtColor(example(),cv2.COLOR_BGR2BGRA)
        with patch('collector.windows.__main__.select_window',return_value=(None,'locked')):
            with self.assertRaises(ValueError):
                stable(source,False)

    def test_read_only_check(self):
        frame = example()
        with patch('collector.windows.__main__.read_header',return_value=('示例',None,None)), \
             patch('collector.passive.store') as store:
            Reader().sample(frame,locate(frame),None,True,lambda: True)
            store.assert_not_called()

    def test_archive_roundtrip(self):
        from collector.passive import store
        from viewer import snapshot
        frame = example()
        reader = Reader()
        with TemporaryDirectory() as tmp, \
             patch('collector.windows.__main__.read_header',return_value=('示例',None,None)), \
             patch('collector.windows.__main__.preview_rows',return_value=[]), \
             patch('collector.passive.ocr',return_value=[]), \
             patch('collector.history.ocr',return_value=[('示例文字',.1,.2,.5,.35,.9)]), \
             patch('collector.passive.store',side_effect=lambda *a,**kw:store(*a,root=Path(tmp),**kw)) as save:
            from collector.previews import Store
            for _ in range(2):
                reader.sample(frame,locate(frame),Store(Path(tmp)),False,lambda:True)
            self.assertEqual(save.call_count,1)
            self.assertEqual(len(snapshot(Path(tmp))[0]['messages']),2)

    @unittest.skipUnless(sys.platform=='win32','Windows native dependencies')
    def test_native_imports_and_ocr(self):
        from collector.windows.capture import unlocked
        from collector.history import ocr
        self.assertIsInstance(unlocked(),bool)
        self.assertTrue(ocr(cv2.resize(example()[130:166,375:540],None,fx=3,fy=3)))

    @unittest.skipUnless(sys.platform == "win32" and os.getenv("GITHUB_ACTIONS") == "true",
                         "synthetic HWND on disposable Windows runner only")
    def test_native_frame(self):
        import time
        import tkinter as tk
        import win32gui
        from collector.windows.capture import open_stream, select_window
        # CI owns this test window. No desktop or WeChat session is used.
        select_window()
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.overrideredirect(True)
        root.configure(background="white")
        root.geometry("1120x720")
        ok, data = cv2.imencode(".png", example())
        self.assertTrue(ok)
        picture = tk.PhotoImage(data=data.tobytes())
        tk.Label(root, image=picture, bd=0, padx=0, pady=0, highlightthickness=0).pack()
        root.update()
        hwnd = win32gui.GetAncestor(root.winfo_id(), 2)
        self.assertEqual(win32gui.GetClientRect(hwnd), (0,0,1120,720))
        stream = open_stream(Window(hwnd, os.getpid(), 96))
        self.addCleanup(stream.close)
        for _ in range(60):
            root.update()
            time.sleep(.1)
            try:
                frame = normalize(stream.get(),96)
                print("Synthetic frame",frame.shape,"mean difference",cv2.absdiff(example(),frame).mean(),
                      "header/footer",frame[[60,62,64,530,532,534],830,0].tolist())
                layout = locate(frame)
            except ValueError:
                continue
            self.assertEqual(len(boxes(layout.body(frame))),2)
            return
        self.fail("No synthetic frame delivered")
