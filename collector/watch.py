"""Local, single-conversation history watcher. Never persist screen pixels."""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np

from collector import group_ocr, group_replay
from collector.history import (
    BIN,
    ROOT,
    allowed,
    boxes,
    capture,
    merge,
    message_key,
    offset,
    panel,
    recognize,
)
from collector.message_time import assign
from collector.overlap import (
    compatible,
    compatible_time,
    distinct_spans,
    recent_overlap,
    repeated_group_view,
)
from collector.speaker import identify


def unique_pairs(groups, fresh):
    """Find strong two-bubble anchors unique in both the archive and viewport."""

    def index(segments):
        pairs = {}
        for key, rows in segments.items():
            for i in range(len(rows) - 1):
                pair = (message_key(rows[i]), message_key(rows[i + 1]))
                if (
                    pair[0] == pair[1]
                    or sum(len(text.strip()) for _, text in pair) < 20
                ):
                    continue
                pairs[pair] = None if pair in pairs else (key, i)
        return pairs

    old = index(groups)
    anchors = {}
    for pair, position in index({0: fresh}).items():
        if position is None or not old.get(pair):
            continue
        key, i = old[pair]
        j = position[1]
        anchors.setdefault(key, set()).add(i - j)
    return {k: next(iter(shifts)) for k, shifts in anchors.items() if len(shifts) == 1}


class Archive:
    def __init__(self, directory):
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(directory / "history.sqlite")
        self.db.execute("""CREATE TABLE IF NOT EXISTS messages (
          segment INTEGER, seq INTEGER, sender TEXT, body TEXT, confidence REAL,
          PRIMARY KEY(segment,seq))""")

        columns = {row[1] for row in self.db.execute("PRAGMA table_info(messages)")}
        for field, kind in (
            ("nickname", "TEXT"),
            ("avatar_key", "TEXT"),
            ("message_at", "INTEGER"),
            ("time_source", "TEXT NOT NULL DEFAULT 'unknown'"),
            ("captured_at", "INTEGER"),
        ):
            if field not in columns:
                self.db.execute(f"ALTER TABLE messages ADD COLUMN {field} {kind}")

    def _known_prefix(self, groups, rows, anchors):
        # A missing bubble can split an otherwise matching viewport. Keep the
        # unaligned tail separate rather than inventing a link across the gap.
        if len(anchors) != 1:
            return rows
        key, start = next(iter(anchors.items()))
        if start < 0:
            return rows
        old = groups[key]
        size = 0
        for a, b in zip(old[start:], rows):
            if message_key(a) != message_key(b):
                break
            size += 1
        if size < 3 or size >= len(rows) or start + size >= len(old):
            return rows
        if unique_pairs(groups, rows[:size]) != {key: start}:
            return rows
        try:
            enriched = merge(old[start : start + size], rows[:size], anchor=0)
        except ValueError:
            return rows
        for i, (before, after) in enumerate(zip(old[start:], enriched), start + 1):
            if before != after:
                self.db.execute(
                    """UPDATE messages SET nickname=?,avatar_key=?,message_at=?,time_source=?
                    WHERE segment=? AND seq=?""",
                    (*after[3:7], key, i),
                )
        old[start : start + size] = enriched
        return rows[size:]

    def add(self, rows, *, confirmed=False, group=False, stable_prefix=0):
        if not rows:
            return
        # Keep read/merge/write atomic with respect to manual history repairs.
        with self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            return self._add(rows, confirmed, group, stable_prefix)

    def _add(self, rows, confirmed, group, stable_prefix):
        now = int(time.time())
        defaults = (None, None, None, "unknown", now)
        rows = [tuple(r) + defaults[len(r) - 3 :] for r in rows]
        # Join previously disconnected pages when a later view bridges their gap.
        groups = {}
        for key, *message in self.db.execute(
            "SELECT segment,sender,body,confidence,nickname,avatar_key,message_at,time_source,captured_at FROM messages ORDER BY segment,seq"
        ):
            groups.setdefault(key, []).append(tuple(message))
        if group and len(rows) >= 2 and groups:
            fresh = max(groups) + 1
            changes = group_replay.plan({**groups, fresh: rows}, focus=fresh)
            rows = changes.pop(fresh, rows)
            if changes:
                group_replay.replace_segments(self.db, changes)
                groups.update(changes)
                self.export()
            if not rows:
                return
        if group and any(repeated_group_view(old, rows) for old in groups.values()):
            return
        # A stationary viewport can grow by a single short bubble. Only
        # extend a unique, complete segment backed by unchanged pixels.
        if 0 < stable_prefix < len(rows):
            prefix = [r[:5] for r in rows[:stable_prefix]]
            candidates = [
                key
                for key, old in groups.items()
                if [r[:5] for r in old[:stable_prefix]] == prefix
            ]
            if (
                len(candidates) == 1
                and len(groups[candidates[0]]) == stable_prefix
                and all(
                    compatible(a, b, short=stable_prefix < 3)
                    for a, b in zip(groups[candidates[0]], rows)
                )
            ):
                key = candidates[0]
                try:
                    merge(groups[key], rows[:stable_prefix], anchor=0)
                except ValueError:
                    pass
                else:
                    with self.db:
                        self.db.executemany(
                            "INSERT INTO messages(segment,seq,sender,body,confidence,nickname,avatar_key,message_at,time_source,captured_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                            [
                                (key, i, *row)
                                for i, row in enumerate(
                                    rows[stable_prefix:], stable_prefix + 1
                                )
                            ],
                        )
                    self.export()
                    return
        if group:
            if len(rows) == 1 and group_ocr.known_single(groups, rows[0]):
                return
            anchor = group_ocr.alignment(groups, rows)
            if anchor:
                key, shift = anchor
                old = groups[key]
                for j, r in enumerate(rows):
                    if 0 <= j + shift < len(old):
                        prior = old[j + shift]
                        rows[j] = (r[0], prior[1], *r[2:])
        joined = []
        while True:
            anchors = (
                unique_pairs({k: v for k, v in groups.items() if k not in joined}, rows)
                if group
                else {}
            )
            if not joined and anchors:
                remaining = self._known_prefix(groups, rows, anchors)
                if remaining is not rows:
                    rows = remaining
                    continue
            matches = []
            for key, old in groups.items():
                if key in joined:
                    continue
                if (
                    key not in anchors
                    and len(rows) == len(old)
                    and len(rows) < 3
                    and not all(compatible(a, b, short=True) for a, b in zip(old, rows))
                ):
                    continue
                if key in anchors:
                    shift = anchors[key]
                    pairs = list(zip(old[max(0, shift) :], rows[max(0, -shift) :]))
                    if len(pairs) < 3 and not all(
                        compatible_time(a, b, short=True) for a, b in pairs
                    ):
                        continue
                if old == rows:
                    return
                try:
                    combined = merge(
                        old,
                        rows,
                        confirmed=confirmed,
                        anchor=anchors.get(key),
                    )
                except ValueError:
                    # A short screen may be entirely present within a known run.
                    if any(
                        [r[:5] for r in old[i : i + len(rows)]] == [r[:5] for r in rows]
                        and all(
                            compatible(a, b, short=len(rows) < 3)
                            for a, b in zip(old[i:], rows)
                        )
                        for i in range(len(old) - len(rows) + 1)
                    ):
                        return
                    continue
                if not joined and combined == old:
                    return
                matches.append((key, combined))
            if not matches and not joined:
                overlap = recent_overlap(groups, rows, group=group)
                if overlap:
                    key, combined = overlap
                    if combined == groups[key]:
                        return
                    matches.append(overlap)
            if not matches:
                break
            if len(matches) > 1 and not distinct_spans(groups, rows, matches):
                # An extension of two competing runs has no reliable parent.
                break
            key, rows = matches[0]
            joined.append(key)
        key = min(joined) if joined else max(groups, default=0) + 1
        with self.db:
            self.db.executemany(
                "DELETE FROM messages WHERE segment=?", [(k,) for k in joined]
            )
            self.db.executemany(
                "INSERT INTO messages(segment,seq,sender,body,confidence,nickname,avatar_key,message_at,time_source,captured_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                [(key, i, *row) for i, row in enumerate(rows, 1)],
            )
        self.export()

    def export(self):
        with tempfile.NamedTemporaryFile(
            "w", dir=self.directory, encoding="utf-8", delete=False
        ) as f:
            tmp = Path(f.name)
            for segment, seq, t, c in self.db.execute(
                "SELECT segment,seq,body,confidence FROM messages WHERE sender='me' ORDER BY segment,seq"
            ):
                print(
                    json.dumps(
                        {"segment": segment, "seq": seq, "text": t, "confidence": c},
                        ensure_ascii=False,
                    ),
                    file=f,
                )
        tmp.replace(self.directory / "mine.jsonl")

    def stats(self):
        return self.db.execute(
            "SELECT count(distinct segment), count(*), count(case when sender='me' then 1 end) FROM messages"
        ).fetchone()


class Pages:
    def __init__(self):
        self.last = None
        self.cache = {}
        self.labels = []
        self.stable_prefix = 0

    def read(self, image, *, group=False, times=None):
        self.stable_prefix = 0
        carry = None
        current = None
        if self.last is not None and self.last.shape == image.shape:
            if np.array_equal(image, self.last):
                return None
            previous = boxes(self.last)
            current = boxes(image)
            n = len(previous)
            if (
                n
                and len(current) > n
                and current[:n] == previous
                and np.array_equal(self.last[: current[n][0]], image[: current[n][0]])
            ):
                self.stable_prefix = n
        if current is not None and not self.stable_prefix:
            # Translate the viewport in either direction, keeping a bounded strip.
            for up in (True, False):
                try:
                    d = offset(image, self.last) if up else offset(self.last, image)
                except ValueError:
                    continue
                if d == 0:
                    # A new short bubble may change less than the scroll
                    # match tolerance. Re-read using the per-bubble cache.
                    self.strip, self.start = image, 0
                    break
                before = self.start
                if up:
                    self.strip = np.vstack((image[:d], self.strip[self.start :]))[
                        : len(image) * 5
                    ]
                    self.start = 0
                else:
                    self.strip = np.vstack(
                        (self.strip[: self.start + len(image)], image[-d:])
                    )[-len(image) * 5 :]
                    self.start = len(self.strip) - len(image)
                carry = self.start - before + (d if up else -d)
                break
            else:
                self.strip, self.start = image, 0
        else:
            self.strip, self.start = image, 0
        self.last = image
        result = []
        entries = (
            current
            if self.strip is image and current is not None
            else boxes(self.strip)
        )
        labels = [(self.start + y, val) for y, val in times or []]
        if carry is not None and times is not None:
            # Carry only markers outside the new viewport, and only on a
            # verified scroll. New observations replace everything in view.
            labels.extend(
                (y + carry, v)
                for y, v in self.labels
                if 0 <= y + carry < len(self.strip)
                and not self.start <= y + carry < self.start + len(image)
            )
            labels.sort(key=lambda r: r[0])
        self.labels = labels
        for box, stamp in zip(entries, assign(entries, labels)):
            y, x, w, h, sender = box
            key = (
                sender,
                w,
                h,
                hashlib.sha256(self.strip[y : y + h, x : x + w].tobytes()).digest(),
            )
            if key not in self.cache:
                if len(self.cache) >= 256:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[key] = recognize(self.strip, [box])
            for row in self.cache[key]:
                if group and sender == "other":
                    region = self.strip[max(0, y - 25) : y + 10, x - 40 : x + 290]
                    person = ("speaker", hashlib.sha256(region.tobytes()).digest())
                    if person not in self.cache:
                        if len(self.cache) >= 256:
                            self.cache.pop(next(iter(self.cache)))
                        self.cache[person] = identify(self.strip, y, x)
                    row = (*row, *self.cache[person])
                if times is not None:
                    if y < self.start or y >= self.start + len(image):
                        stamp = (None, "unknown")
                    row = (*row, *((None, None) if len(row) == 3 else ()), *stamp)
                result.append(row)
        if len(result) != len(entries) or (self.stable_prefix and entries != current):
            self.stable_prefix = 0
        return result


def backfill(name, wid, left, image):
    if not allowed("night"):
        return False
    current, frame = capture()
    pos, new = panel(frame, name)
    if wid != current or left != pos or not np.array_equal(image, new):
        return False
    return (
        subprocess.run(
            [BIN, "target", wid, str(min(280, len(image) // 2)), "night"],
            check=False,
            timeout=8,
        ).returncode
        == 0
    )


def run(args):
    import fcntl

    directory = ROOT / ("watch-" + hashlib.sha256(args.name.encode()).hexdigest()[:16])
    stop = directory / "STOP"
    if args.stop:
        if directory.exists():
            stop.touch()
        return
    archive = Archive(directory)
    lock = (directory / "lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("该单聊已有采集进程") from None
    stop.unlink(missing_ok=True)
    if args.seed:
        with sqlite3.connect(args.seed.resolve().as_uri() + "?mode=ro", uri=True) as db:
            archive.add(
                db.execute(
                    "SELECT sender,body,confidence FROM messages ORDER BY seq"
                ).fetchall()
            )
    archive.export()
    pages = Pages()
    previous = None
    night_steps = 0
    end = time.monotonic() + args.hours * 3600
    print(directory, archive.stats(), flush=True)
    while not stop.exists() and time.monotonic() < end:
        try:
            if not args.once and not allowed("visible"):
                pages = Pages()
                previous = None
                time.sleep(3)
                continue
            wid, frame = capture()
            fingerprint = (wid, hashlib.sha256(frame.tobytes()).digest())
            night = (
                args.night
                and not args.once
                and (datetime.now().hour >= 23 or datetime.now().hour < 6)
            )
            if previous != fingerprint:
                left, image = panel(frame, args.name)
                if previous and wid != previous[0]:
                    pages = Pages()
                rows = pages.read(image)
                if rows:
                    archive.add(rows)
                    print("segments,total,me", archive.stats(), flush=True)
                previous = fingerprint
            if (
                night
                and night_steps < 60
                and not stop.exists()
                and backfill(args.name, wid, left, image)
            ):
                night_steps += 1
                print("idle scroll", night_steps, flush=True)
                time.sleep(1)
                if np.array_equal(capture()[1], frame):
                    night_steps = 60
        except (SystemExit, subprocess.SubprocessError, ValueError):
            pages = Pages()
            previous = None
            if args.once:
                raise
            time.sleep(3)
        if args.once:
            break
        time.sleep(1.5)
    print("stopped", archive.stats(), flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--seed", type=Path)
    parser.add_argument("--night", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--stop", action="store_true")
    parser.add_argument(
        "--hours", type=int, choices=range(1, 25), default=12, metavar="1..24"
    )
    run(parser.parse_args())
