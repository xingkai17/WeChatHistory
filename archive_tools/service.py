"""Local-only endpoints behind the viewer's existing same-origin checks."""

import base64
import json
import re
import sqlite3
import sys
import threading
import zipfile
from pathlib import Path

from archive_tools import automatic, backup, imports

INBOX = (
    Path.home()
    / "Library/Containers/org.wechathistory.local.receive/Data/Documents/Inbox"
)
BUSY = threading.Lock()


def inbox():
    if sys.platform != "darwin" or not INBOX.is_dir():
        return {}
    return {
        p.name: p
        for p in INBOX.iterdir()
        if re.fullmatch(r"[a-fA-F0-9-]{36}\.(zip|txt)", p.name)
        and not p.is_symlink()
        and p.is_file()
        and p.stat().st_size <= imports.LIMIT
    }


def process(root, p):
    op = p["op"]
    if op in ("autoStatus", "autoConfig"):
        settings = automatic.config(root, p if op == "autoConfig" else None)
        if op == "autoConfig":
            automatic.worker.seen.clear()
        return {
            **settings,
            "last": automatic.worker.last,
            "notes": automatic.worker.notes,
            "mac": sys.platform == "darwin",
        }
    if op == "status":
        return {"jobs": imports.journal(root)}
    if op == "inbox":
        return {"pending": list(inbox())}
    if op == "asset":
        return imports.asset(root, p["id"]).read_bytes()
    if op == "media":
        from archive_tools.media import analyze

        return {"text": analyze(root, imports.asset(root, p["id"]), p["mode"])}
    if op == "backup":
        return backup.export(root, p["password"], p["settings"])
    if op == "restore":
        return backup.restore(
            root, p["password"], base64.b64decode(p["data"], validate=True)
        )
    if op not in ("preview", "save"):
        raise ValueError
    file = inbox()[p["pending"]] if p.get("pending") else None
    raw = file.read_bytes() if file else base64.b64decode(p["data"], validate=True)
    if op == "preview":
        return imports.preview(raw)
    result = imports.save(root, raw, p)
    if file and imports.sha(file.read_bytes()) == p["hash"]:
        file.unlink(missing_ok=True)
    return result


def serve(handler, root, size):
    if not 0 < size <= 230 * 1024 * 1024:
        return handler.reply(413, "text/plain", b"Too large")
    if not BUSY.acquire(False):
        return handler.reply(429, "text/plain", b"Busy")
    try:
        payload = json.loads(handler.rfile.read(size))
        result = process(root, payload)
        if isinstance(result, bytes):
            return handler.reply(200, "application/octet-stream", result)
        return handler.reply(
            200, "application/json", json.dumps(result, ensure_ascii=False).encode()
        )
    except ImportError:
        return handler.reply(503, "text/plain", b"Dependency missing")
    except (RuntimeError, OSError, sqlite3.Error):
        return handler.reply(503, "text/plain", b"Unavailable")
    except (
        TypeError,
        ValueError,
        IndexError,
        KeyError,
        AttributeError,
        OverflowError,
        zipfile.BadZipFile,
        EOFError,
    ):
        return handler.reply(400, "text/plain", b"Invalid archive")
    finally:
        BUSY.release()
