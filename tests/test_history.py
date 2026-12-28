import subprocess
import unittest
from unittest.mock import patch

from collector.history import (
    BlankFrame,
    boxes,
    capture,
    collect,
    cv2,
    merge,
    np,
    offset,
    panel,
    recognize,
)


class Tests(unittest.TestCase):
    @patch("collector.history.subprocess.run")
    def test_blank_then_restored(self, run):
        def reply(data):
            run.return_value = subprocess.CompletedProcess([], 0, data, b"42")

        image = np.zeros((40, 80, 4), np.uint8)
        image[0, 1, 0] = 250
        for data in (
            b"",
            b"bad",
            cv2.imencode(".png", image)[1].tobytes(),
            cv2.imencode(".png", np.full((40, 80, 3), 255, np.uint8))[1].tobytes(),
        ):
            reply(data)
            with self.assertRaises(BlankFrame):
                capture()
        image[:, :, 3] = 255
        reply(cv2.imencode(".png", image)[1].tobytes())
        wid, frame = capture()
        self.assertEqual(wid, "42")
        np.testing.assert_array_equal(frame, image[:, :, :3])

    def test_overlap(self):
        rng = np.random.default_rng(5)
        image = rng.integers(0, 255, (820, 500, 3), dtype=np.uint8)
        self.assertEqual(offset(image[:600], image[220:]), 220)
        self.assertEqual(offset(image[:600], image[:600]), 0)
        with self.assertRaises(ValueError):
            offset(image[:600], image[:600, ::-1])

    def test_title(self):
        with (
            patch("collector.history.ocr", return_value=[("other", 0.45, 0.2, 0.1, 0.4, 1)]),
            self.assertRaises(SystemExit),
        ):
            panel(np.zeros((700, 1000, 3), np.uint8), "target")

    def test_capture_retry(self):
        timeout = subprocess.TimeoutExpired("capture", 15)
        with patch("collector.history.capture_once", side_effect=[timeout, "ok"]) as fn:
            self.assertEqual(capture(), "ok")
            self.assertEqual(fn.call_count, 2)

    def test_stop_before_unverified_page(self):
        a = np.zeros((610, 900, 3), np.uint8)
        with (
            patch("collector.history.capture", return_value=("1", a)),
            patch(
                "collector.history.panel",
                side_effect=[(300, a), SystemExit("wrong title")],
            ),
            patch("collector.history.time.sleep"),
            patch("collector.history.allowed", return_value=True),
            patch("collector.history.subprocess.run") as action,
            patch("collector.history.recognize", return_value=[]) as recognize_mock,
        ):
            self.assertEqual(collect("target", 100, 5), [])
            recognize_mock.assert_not_called()
            action.assert_not_called()

    def test_paused(self):
        with (
            patch("collector.history.allowed", return_value=False),
            patch("collector.history.capture") as cap,
            self.assertRaises(SystemExit),
        ):
            collect("target", 100, 3)
        cap.assert_not_called()

    def test_incremental(self):
        rows = [("me", str(i), 1) for i in range(8)]
        self.assertEqual(merge(rows[2:], rows[:5]), rows)
        self.assertEqual(merge(rows[:6], rows[2:]), rows)
        self.assertEqual(merge(rows, rows[1:5]), rows)
        with self.assertRaises(ValueError):
            merge(rows[:4], rows[4:])
        with self.assertRaises(ValueError):
            merge(rows + rows, rows[:4])

    def test_target_only(self):
        image = np.random.default_rng(33).integers(
            0, 255, (750, 900, 3), dtype=np.uint8
        )
        a, b = image[150:], image[:600]
        with (
            patch("collector.history.allowed", return_value=True),
            patch("collector.history.capture", return_value=("1", a)),
            patch("collector.history.panel", side_effect=[(300, a), (300, a), (300, b)]),
            patch("collector.history.boxes", return_value=[]),
            patch("collector.history.time.sleep"),
            patch(
                "collector.history.subprocess.run",
                return_value=subprocess.CompletedProcess([], 0),
            ) as action,
        ):
            collect("target", 10, 2)
            self.assertEqual(action.call_count, 1)
            self.assertEqual(
                action.call_args.args[0][1:], ["target", "1", "300", "background"]
            )

    def test_idle_fallback(self):
        image = np.random.default_rng(33).integers(
            0, 255, (600, 900, 3), dtype=np.uint8
        )
        with (
            patch("collector.history.allowed", return_value=True),
            patch("collector.history.capture", return_value=("1", image)),
            patch("collector.history.panel", return_value=(300, image)),
            patch("collector.history.boxes", return_value=[]),
            patch("collector.history.time.sleep"),
            patch(
                "collector.history.subprocess.run",
                return_value=subprocess.CompletedProcess([], 0),
            ) as action,
        ):
            collect("target", 10, 2, wait=10)
            self.assertEqual(
                [call.args[0][-1] for call in action.call_args_list],
                ["background", "idle"],
            )

    def test_repeat(self):
        im = np.full((650, 900, 3), 249, np.uint8)
        for i in range(4):
            right = i != 2
            y = 80 + i * 115
            x = 685 if right else 60
            avatar = 850 if right else 15
            im[y : y + 38, avatar : avatar + 34] = (30, 80, 150)
            im[y : y + 38, x : x + 155] = (149, 245, 156) if right else (238, 235, 235)
            cv2.putText(
                im,
                "Hello",
                (x + 10, y + 26),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (22, 22, 22),
                2,
            )
        im[50:90, 320:400] = (149, 245, 156)
        b = boxes(im)
        self.assertEqual([v[-1] for v in b], ["me", "me", "other", "me"])
        self.assertEqual(len(recognize(im, b)), 4)


if __name__ == "__main__":
    unittest.main()
