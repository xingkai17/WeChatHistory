"""Passive-only entry point. No UI actions, navigation, or notification permissions."""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from collector import history
from collector.history import ROOT, allowed, capture_once
from collector.passive import (
    Cadence,
    HeaderUnavailable,
    Observer,
    select_archive,
    sidebar_edge,
)
from collector.previews import Store, banner, sidebar


def capture():
    # A timeout invalidates the whole pair. Retry on the next unlocked cycle.
    return capture_once(timeout=4)


def listen(store, stop, writable):
    while not stop.is_set():
        try:
            with subprocess.Popen(
                [ROOT / "banners"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            ) as child:
                try:
                    last = None
                    next_check = 0
                    for line in child.stdout:
                        if stop.is_set():
                            break
                        sample = json.loads(line)
                        rows = [
                            row
                            for item in sample.get("items", [])
                            if (row := banner(item))
                        ]
                        now = time.monotonic()
                        if rows and not writable():
                            rows = []
                            sample["state"] = "locked"
                        if (rows, sample["state"]) != last or now >= next_check:
                            store.write("notification", rows, sample["state"])
                            last = (rows, sample["state"])
                            next_check = now + (5 if rows else 15)
                finally:
                    if child.poll() is None:
                        child.terminate()
        except (
            OSError,
            ValueError,
            sqlite3.Error,
            subprocess.SubprocessError,
            SystemExit,
        ):
            pass
        stop.wait(5)


def stable_sidebar(frame, second, edge):
    """Mask any changed band in both-frame coordinates before OCR.
    Keep unchanged conversations when another row animates or changes."""
    if frame.shape != second.shape or not 225 <= edge <= 480 or len(frame) < 180:
        return None
    side = frame[:, :edge].copy()
    side[:52] = 245
    side[:, :60] = 245
    delta = np.any(side[52:, 60:] != second[52:, 60:edge], axis=(1, 2))
    if delta.any():
        # Pad by a complete row so an avatar, name and preview cannot be mixed.
        blocked = cv2.dilate(
            delta.astype("uint8")[:, None], np.ones((113, 1), "uint8")
        ).ravel()
        side[52:][blocked != 0] = 245
    return side


def scan(frame, edge):
    from collector.ocr_fallback import read

    if not 225 <= edge <= 480 or len(frame) < 180:
        return []
    side = frame[:, :edge].copy()
    # Never include the search box or the composer in preview OCR.
    side[:52] = 245
    side[:, :60] = 245
    fields = read(cv2.imencode(".png", cv2.resize(side, None, fx=2, fy=2))[1].tobytes())
    return sidebar(side, fields)


class PreviewLane:
    """One OCR job plus one pending, already masked sidebar in memory."""

    def __init__(self, store, writable):
        self.store = store
        self.writable = writable
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sidebar")
        self.pending = None
        self.key = None
        self.retry = 0
        self.generation = 0

    def submit(self, side, key, partial=False):
        if self.pending:
            self.pending.cancel()

        generation = self.generation

        def process():
            try:
                rows = scan(side, side.shape[1])
                if rows and self.writable() and generation == self.generation:
                    self.store.write("sidebar", rows)
                    return not partial
            except (
                ImportError,
                RuntimeError,
                ValueError,
                OSError,
                cv2.error,
                sqlite3.Error,
                SystemExit,
                subprocess.SubprocessError,
            ):
                pass
            return False

        self.key = key
        self.pending = self.pool.submit(process)

    def needed(self, key):
        if self.key != key:
            return True
        if self.pending and self.pending.done():
            self.retry = float("inf") if self.pending.result() else time.monotonic() + 8
            self.pending = None
        return self.pending is None and time.monotonic() >= self.retry

    def reset(self):
        self.generation += 1
        if self.pending:
            self.pending.cancel()
        self.key = None
        self.pending = None

    def close(self):
        self.reset()
        self.pool.shutdown(wait=True, cancel_futures=True)


def body_key(wid, frame, edge):
    # Unread badges, list animations and drafts do not change the transcript.
    from collector.passive import viewport

    try:
        area = viewport(frame, edge)
    except ValueError:
        area = frame[52:, edge:]
    return (
        wid,
        edge,
        area.shape,
        hashlib.sha256(frame[:52, edge:].tobytes()).digest(),
        hashlib.sha256(area.tobytes()).digest(),
    )


def run(until):
    import fcntl

    os.umask(0o077)
    lock = (ROOT / "passive.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("被动采集已运行")
    stopfile = ROOT / "passive.stop"
    stopfile.unlink(missing_ok=True)
    history.fast_fallback = True
    store = Store(select_archive())
    stop = threading.Event()

    def writable():
        return (
            not stop.is_set()
            and not stopfile.exists()
            and time.time() < until
            and allowed("session")
        )

    thread = threading.Thread(target=listen, args=(store, stop, writable), daemon=True)
    thread.start()
    lane = PreviewLane(store, writable)
    observer = Observer(writable)
    cadence = Cadence()
    previous = None
    retry_at = 0
    last_state = None
    refresh = 0
    try:
        while not stopfile.exists() and time.time() < until:
            status = "unavailable"
            changed = False
            try:
                if not allowed("session"):
                    lane.reset()
                    status = "locked"
                    raise ValueError
                wid, frame = capture()
                edge = sidebar_edge(frame)
                current = body_key(wid, frame, edge)
                changed = current != previous
                left = (
                    wid,
                    frame.shape,
                    edge,
                    hashlib.sha256(frame[52:, 60:edge].tobytes()).digest(),
                )
                status = "foreground" if allowed("visible") else "background"
                side_due = 225 <= edge <= 480 and lane.needed(left)
                body_due = changed or time.monotonic() >= retry_at
                if side_due or body_due:
                    # One shared verification capture. Do not wait for sidebar OCR.
                    if stop.wait(0.16) or not writable():
                        raise ValueError("session changed")
                    verification = capture()
                    second_id, second = verification
                    if (
                        second_id != wid
                        or second.shape != frame.shape
                        or sidebar_edge(second) != edge
                    ):
                        raise ValueError("window changed")
                    if not writable():
                        raise ValueError("session changed")
                    if side_due:
                        side = stable_sidebar(frame, second, edge)
                        if side is not None:
                            lane.submit(
                                side,
                                left,
                                not np.array_equal(
                                    frame[52:, 60:edge], second[52:, 60:edge]
                                ),
                            )
                    if body_due:
                        accepted = observer.sample(
                            wid, frame, verification=verification
                        )
                        previous = current
                        if accepted is False:
                            observer = Observer(writable)
                        retry_at = (
                            time.monotonic() + 10 if accepted is False else float("inf")
                        )
                if retry_at != float("inf"):
                    status = "no_text"
            except HeaderUnavailable as exc:
                # Discard page matching state on title loss. Even an identical
                # frame must be sampled again when a conversation returns.
                status = exc.status
                observer = Observer(writable)
                previous = None
            except (
                SystemExit,
                RuntimeError,
                ValueError,
                subprocess.SubprocessError,
                cv2.error,
                sqlite3.Error,
                OSError,
                IndexError,
            ) as exc:
                if str(exc) == "微信截图超时" or isinstance(
                    exc, subprocess.TimeoutExpired
                ):
                    status = "timeout"
                elif str(exc) in ("unknown header", "unknown footer"):
                    status = "layout"
                elif isinstance(exc, sqlite3.Error):
                    status = "storage"
                elif isinstance(exc, history.BlankFrame):
                    status = "blank"
                elif status in ("foreground", "background"):
                    status = "unstable"
                observer = Observer(writable)
                previous = None
            if status != last_state or time.monotonic() >= refresh:
                try:
                    store.write("window", [], status)
                except sqlite3.Error:
                    # Retain the last heartbeat and retry once the lock clears.
                    stop.wait(2)
                    continue
                last_state = status
                refresh = time.monotonic() + 15
            stop.wait(
                cadence.delay(changed, time.monotonic())
                if status in ("foreground", "background", "unstable")
                else 2
            )
    finally:
        stop.set()
        lane.close()
        thread.join(3)
        store.write("window", [], "stopped")
        store.write("notification", [], "stopped")
        lock.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    duration = parser.add_mutually_exclusive_group(required=True)
    duration.add_argument(
        "--until", type=float, help="Local stop time as Unix timestamp"
    )
    duration.add_argument("--hours", type=int, choices=range(1, 25), metavar="1..24")
    args = parser.parse_args()
    run(args.until if args.hours is None else time.time() + 3600 * args.hours)
