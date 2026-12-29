"""Passive-only entry point. No UI actions, navigation, or notification permissions."""
import argparse
import fcntl
import hashlib
import json
import os
import sqlite3
import subprocess
import threading
import time

import cv2
from collector import history
from collector.history import ROOT, allowed, capture
from collector.passive import HeaderUnavailable, Observer, select_archive, sidebar_edge
from collector.previews import Store, banner, sidebar
from collector.ocr_fallback import read


def listen(store,stop):
    while not stop.is_set():
        try:
            with subprocess.Popen([ROOT/'banners'],stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as child:
                try:
                    last=None
                    for line in child.stdout:
                        if stop.is_set(): break
                        sample=json.loads(line)
                        rows=[row for item in sample.get('items',[]) if (row:=banner(item))]
                        now=time.monotonic()
                        if (rows,sample['state'])!=last or now>=next_check:
                            store.write('notification',rows,sample['state'])
                            last=(rows,sample['state'])
                            next_check=now+(5 if rows else 15)
                finally:
                    if child.poll() is None: child.terminate()
        except (OSError,ValueError,sqlite3.Error):
            pass
        stop.wait(5)


def scan(frame,edge):
    if not 225<=edge<=480 or len(frame)<180: return []
    side=frame[:,:edge].copy()
    # Never include the search box or the composer in preview OCR.
    side[:52]=245
    side[:,:60]=245
    fields=read(cv2.imencode('.png',cv2.resize(side,None,fx=2,fy=2))[1].tobytes())
    return sidebar(side,fields)


def run(until):
    os.umask(0o077)
    lock=(ROOT/'passive.lock').open('a')
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit('被动采集已运行')
    stopfile=ROOT/'passive.stop'
    stopfile.unlink(missing_ok=True)
    history.fast_fallback=True
    store=Store(select_archive())
    stop=threading.Event()
    thread=threading.Thread(target=listen,args=(store,stop),daemon=True)
    thread.start()
    observer=Observer()
    previous=previous_side=None
    retry_at=0
    last_state=None
    refresh=0
    try:
        while not stopfile.exists() and time.time()<until:
            status='unavailable'
            try:
                if not allowed('session'):
                    status='locked'
                    raise ValueError
                wid,frame=capture()
                edge=sidebar_edge(frame)
                current=(wid,hashlib.sha256(frame.tobytes()).digest())
                left=(wid,edge,hashlib.sha256(frame[52:,:edge].tobytes()).digest())
                status='foreground' if allowed('visible') else 'background'
                if left!=previous_side:
                    try:
                        rows=scan(frame,edge)
                    except (RuntimeError, ValueError, OSError, cv2.error):
                        # A preview OCR failure must not block the verified chat.
                        rows=[]
                    if rows and allowed('session'):
                        second_id,second=capture()
                        if second_id==wid and second.shape==frame.shape and (
                                second[52:,:edge]==frame[52:,:edge]).all():
                            store.write('sidebar',rows)
                            previous_side=left
                if (current!=previous or time.monotonic()>=retry_at) and allowed('session'):
                    accepted=observer.sample(wid,frame)
                    previous=current
                    if accepted is False:
                        observer=Observer()
                    retry_at=time.monotonic()+10 if accepted is False else float('inf')
                if retry_at!=float('inf'):
                    status='no_text'
            except HeaderUnavailable as exc:
                # Discard page matching state on title loss. Even an identical
                # frame must be sampled again when a conversation returns.
                status=exc.status
                observer=Observer()
                previous=None
            except (SystemExit,ValueError,subprocess.SubprocessError,cv2.error,sqlite3.Error,OSError,IndexError) as exc:
                if str(exc)=='微信截图超时' or isinstance(exc,subprocess.TimeoutExpired):
                    status='timeout'
                elif str(exc) in ('unknown header','unknown footer'):
                    status='layout'
                elif isinstance(exc,sqlite3.Error):
                    status='storage'
                elif isinstance(exc,history.BlankFrame):
                    status='blank'
                elif status in ('foreground','background'):
                    status='unstable'
                observer=Observer()
                previous=None
            if status!=last_state or time.monotonic()>=refresh:
                try:
                    store.write('window',[],status)
                except sqlite3.Error:
                    # Retain the last heartbeat and retry once the lock clears.
                    stop.wait(2)
                    continue
                last_state=status
                refresh=time.monotonic()+15
            stop.wait(2)
    finally:
        stop.set()
        thread.join(3)
        store.write('window',[],'stopped')
        store.write('notification',[],'stopped')
        lock.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    duration=parser.add_mutually_exclusive_group(required=True)
    duration.add_argument('--until',type=float,help='Local stop time as Unix timestamp')
    duration.add_argument('--hours',type=int,choices=range(1,25),metavar='1..24')
    args=parser.parse_args()
    run(args.until if args.hours is None else time.time()+3600*args.hours)
