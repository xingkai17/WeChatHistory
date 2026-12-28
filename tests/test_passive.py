import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from collector.passive import (
    BADGE,
    HUNDRED,
    EmptyHeader,
    HeaderUnavailable,
    Observer,
    dialog_visible,
    normalize_existing,
    parse_title,
    read_header,
    store,
    title,
)


class PassiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        active = patch("collector.passive.capture_root", Path(tmp.name))
        active.start()
        self.addCleanup(active.stop)

    def test_blank_and_recovery(self):
        frame = np.full((798, 1206, 3), 250, np.uint8)
        frame[:, :301] = 230
        frame[4:15, 303:] = 246
        frame[650, 301:] = 240
        observer = Observer()
        with (
            patch("collector.passive.ocr") as recognize,
            patch.object(observer, "save_page", return_value=True) as save,
            patch("collector.passive.capture", return_value=(1, frame)),
            tempfile.TemporaryDirectory() as tmp,
            patch("collector.passive.capture_root", Path(tmp)),
        ):
            with self.assertRaises(EmptyHeader):
                observer.sample(1, frame)
            recognize.assert_not_called()
            save.assert_not_called()
            frame[19:34, 320:353] = 34
            recognize.return_value = [("示例", 0.02, 0.3, 0.05, 0.35, 0.95)]
            observer.sample(1, frame)
            self.assertEqual(save.call_args.args[0], "示例")

    def test_header_retry_agreement(self):
        header = np.full((46, 400, 3), 250, np.uint8)
        header[15:32, 14:120] = 70
        good = [("示例群 (12)", 0.03, 0.3, 0.27, 0.35, 0.92)]
        with patch("collector.passive.ocr", side_effect=[[], good, good]) as read:
            self.assertEqual(read_header(header), ("群聊·示例群", 12, "plain"))
            self.assertEqual(
                [c.args[0].shape[1] for c in read.call_args_list], [1200, 800, 1600]
            )
        for result in (
            [],
            [("另一群", 0.03, 0.3, 0.27, 0.35, 0.96)],
            [("示例群 (12)", 0.03, 0.3, 0.27, 0.35, 0.35)],
        ):
            with (
                patch("collector.passive.ocr", side_effect=[[], good, result]),
                self.assertRaises(HeaderUnavailable),
            ):
                read_header(header)

    def test_color_icons(self):
        header = np.full((46, 400, 3), 249, np.uint8)
        for x, color, pattern in [
            (100, (0, 0, 255), HUNDRED),
            (162, (255, 100, 0), BADGE),
        ]:
            mask = np.unpackbits(
                np.frombuffer(bytes.fromhex(pattern), dtype=np.uint8)
            ).reshape(16, 16)
            header[14:30, x : x + 16][mask > 0] = color
        with patch(
            "collector.passive.ocr",
            return_value=[
                ("测试型", 0.02, 0.34, 0.17, 0.31, 0.9),
                ("（50）", 0.31, 0.34, 0.08, 0.31, 0.8),
            ],
        ) as ocr:
            self.assertEqual(read_header(header), ("群聊·测试型💯", 50, "likely"))
            self.assertTrue(np.all(ocr.call_args.args[0] == 249))

    def test_no_icon_no_replacement(self):
        header = np.full((46, 400, 3), 249, np.uint8)
        header[14:30, 95:111] = (0, 0, 255)
        with patch(
            "collector.passive.ocr",
            return_value=[("型号100型（12）", 0.01, 0.34, 0.35, 0.31, 0.9)],
        ):
            self.assertEqual(read_header(header), ("群聊·型号100型", 12, "plain"))

    def test_partial_header_separator(self):
        image = np.full((888, 1273, 3), 249, np.uint8)
        image[51, 301:608] = 244
        image[51, 608:1220] = 235
        image[51, 1220:] = 244
        with patch(
            "collector.passive.read_header", return_value=("群聊·测试", 9, "plain")
        ):
            self.assertEqual(title(image)[1], 300)
            image[52, 320:421] = 100
            with self.assertRaises(ValueError):
                title(image)

    def test_clipped_bubbles_at_dividers(self):
        from collector.passive import viewport

        frame = np.full((888, 1273, 3), 250, np.uint8)
        frame[:, :299] = 240
        frame[:, 299:301] = 245
        frame[51, 301:] = 244
        frame[51, 317:462] = 180
        frame[736, 301:] = 235
        frame[736, 550:980] = 241
        with patch(
            "collector.passive.read_header", return_value=("群聊·测试", 9, "plain")
        ):
            self.assertEqual(title(frame)[1], 300)
        self.assertEqual(viewport(frame, 300).shape, (681, 954, 3))
        frame[738, 550] = 160
        with self.assertRaises(ValueError):
            viewport(frame, 300)

    def test_group_size(self):
        image = np.full((700, 1000, 3), 249, np.uint8)
        image[51, 301:] = 240
        image[18:32, 319:334] = 50
        for text in ["工作群 (12)", "工作群（32）"]:
            with patch(
                "collector.passive.ocr",
                return_value=[(text, 0.01, 0.34, 0.15, 0.31, 0.5)],
            ):
                self.assertEqual(
                    title(image),
                    ("群聊·工作群", 300, 12 if "12" in text else 32, "plain"),
                )

    def test_unclear_icon(self):
        image = np.full((700, 1000, 3), 249, np.uint8)
        image[51, 301:] = 240
        image[25, 400] = 50
        with patch(
            "collector.passive.ocr",
            return_value=[("工作群 (12)", 0.01, 0.34, 0.15, 0.31, 0.5)],
        ):
            self.assertEqual(title(image)[3], None)

    def test_categories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, mark in [
                ("甲", "plain"),
                ("乙", "likely"),
                ("乙", "plain"),
                ("丙", None),
                ("丁", "plain"),
                ("丁", "explicit"),
            ]:
                store("群聊·" + name, [], [], root, members=5, marker=mark)
            store("单聊", [], [], root)
            with sqlite3.connect(root / "conversations.sqlite") as db:
                self.assertEqual(
                    dict(db.execute("SELECT name,category FROM group_summary")),
                    {
                        "甲": "普通微信群",
                        "乙": "企业微信群",
                        "丙": "待确认",
                        "丁": "企业微信群",
                    },
                )

    def test_badge(self):
        for suffix in ("0", " O", "○", "o"):
            self.assertEqual(
                parse_title("工作群2026（55）" + suffix),
                ("群聊·工作群2026", 55, "likely"),
            )
        self.assertEqual(
            parse_title("项目 (11) 企业微信"), ("群聊·项目", 11, "explicit")
        )
        for name in ("项目0", "联系人（2）01", "联系人（55）测试"):
            self.assertEqual(parse_title(name), (name, None, None))

    def test_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = "示例群（55）0"
            rows = [("me", "你好", 0.9)]
            store(old, rows, [], root)
            with sqlite3.connect(root / "conversations.sqlite") as db:
                normalize_existing(db, old)
                db.commit()
                store("群聊·示例群", rows, [], root, members=56)
                self.assertEqual(
                    db.execute(
                        "SELECT title,total,members,wecom FROM conversations JOIN group_info USING(id)"
                    ).fetchall(),
                    [("群聊·示例群", 1, 56, "confirmed")],
                )
                self.assertEqual(len(list(root.glob("watch-*"))), 1)

    def test_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [("me", "你好", 0.9)]
            store("联系人", rows, [], root)
            store("群聊·联系人", rows * 2, [], root)
            for _ in range(2):
                store("公众号", [], [("文章", 0.9)], root)
            with sqlite3.connect(root / "conversations.sqlite") as db:
                self.assertEqual(
                    sorted(db.execute("SELECT mine,extra FROM conversations")),
                    [(0, 1), (1, 0), (2, 0)],
                )

    def test_modal_requires_combination(self):
        def detect(*labels):
            return dialog_visible([(label, 1.0) for label in labels])

        self.assertTrue(detect("修改群聊名称？", "取消", "修改"))
        self.assertTrue(detect("确定要删除聊天记录?", "取消", "删除"))
        self.assertFalse(detect("修改", "取消"))
        self.assertFalse(detect("明天修改群聊名称？", "取消", "修改"))
        self.assertFalse(detect("修改群聊名称？", "修改"))

    def test_dialog_does_not_enter_history(self):
        image = np.zeros((600, 900, 3), np.uint8)
        observer = Observer()
        with (
            patch("collector.passive.title", return_value=("A", 300, 1, None)),
            patch("collector.passive.viewport", return_value=image),
            patch("collector.passive.capture", return_value=("1", image)),
            patch(
                "collector.passive.extras",
                side_effect=[
                    [("修改群聊名称？", 1.0), ("取消", 1.0), ("修改", 1.0)],
                    [],
                ],
            ),
            patch(
                "collector.passive.Pages.read", return_value=[("me", "取消", 1.0)]
            ) as read,
            patch("collector.passive.store", return_value=((1, 1, 1), 0)) as save,
        ):
            observer.sample("1", image)
            read.assert_not_called()
            save.assert_not_called()
            observer.sample("1", image)
            save.assert_called_once()
            self.assertEqual(save.call_args.args[1], [("me", "取消", 1.0)])

    def test_switch_during_capture(self):
        image = np.zeros((700, 1000, 3), np.uint8)
        with (
            patch(
                "collector.passive.title",
                side_effect=[("A", 300, None, None), ("B", 300, None, None)],
            ),
            patch("collector.passive.viewport", return_value=image),
            patch("collector.passive.capture", return_value=("1", image)),
            patch("collector.passive.store", return_value=((1, 1, 1), 0)) as save,
        ):
            with self.assertRaises(ValueError):
                Observer().sample("1", image)
            save.assert_not_called()

    def test_switch_resets_pages(self):
        image = np.zeros((700, 1000, 3), np.uint8)
        observer = Observer()
        with (
            patch(
                "collector.passive.title",
                side_effect=[("A", 300, None, None)] * 2 + [("B", 300, None, None)] * 2,
            ),
            patch("collector.passive.viewport", return_value=image),
            patch("collector.passive.capture", return_value=("1", image)),
            patch("collector.passive.Pages.read", return_value=None),
            patch("collector.passive.extras", return_value=[]),
        ):
            observer.sample("1", image)
            old = observer.pages
            observer.sample("1", image)
            self.assertIsNot(old, observer.pages)


class InboxTests(unittest.TestCase):
    def test_inbox_dedup(self):
        import os

        from collector.passive import import_next

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("collector.passive.import_png", return_value=True) as read,
        ):
            folder = Path(tmp)
            for name in ("a.png", "b.png"):
                path = folder / name
                path.write_bytes(b"same")
                os.utime(path, (1, 1))
            import_next(folder, set())
            import_next(folder, set())
            read.assert_called_once_with(b"same")
            self.assertEqual(len(list(folder.glob("*.png"))), 2)

    def test_png_scales(self):
        import cv2

        from collector.passive import import_png

        image = np.full((700, 1000, 3), 249, np.uint8)
        image[51, 301:] = 240
        image[550, 301:] = 240
        with (
            patch("collector.passive.read_header", return_value=("测试", None, None)),
            patch("collector.passive.extras", return_value=[]),
            patch("collector.passive.Pages.read", return_value=[("me", "hello", 1)]),
            patch("collector.passive.store", return_value=((1, 1, 1), 0)) as save,
            patch("collector.passive.capture", side_effect=AssertionError),
        ):
            self.assertFalse(import_png(b"bad"))
            for scale in (1, 2):
                frame = cv2.resize(
                    image, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST
                )
                self.assertTrue(import_png(cv2.imencode(".png", frame)[1].tobytes()))
            self.assertEqual(save.call_count, 2)
