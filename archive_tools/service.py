"""Local-only endpoints behind the viewer's existing same-origin checks."""

import base64
import json
import re
import sqlite3
import sys
import threading
import zipfile
from contextlib import closing
from pathlib import Path

from archive_tools import automatic, backup, documents, imports, profiles, review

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
    secondary = root.parent.name == "profiles"
    if op == "health":
        file = root / "previews.sqlite"
        if not file.is_file() or file.is_symlink():
            return {}
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)) as db:
            return {
                k: {"status": s, "updated": t}
                for k, s, t in db.execute("SELECT source,status,updated FROM state")
            }
    if op in ("qualityScan", "repair", "undoRepair", "enrich"):
        from archive_tools import quality

        return quality.inspect(root) if op == "qualityScan" else quality.repair(root, p)
    if op in ("vaultConfig", "vaultStatus", "vaultRun"):
        from archive_tools import vault

        return vault.manage(root, p)
    if op == "profiles":
        return profiles.manage(root.parent.parent if secondary else root, p)
    if secondary and (
        p.get("pending") or op == "inbox" or (op == "autoConfig" and p.get("enabled"))
    ):
        raise ValueError
    if op == "undo":
        return review.undo(root, p["batch"])
    if op == "correct":
        return review.correct(root, p)
    if op in ("document", "docSearch"):
        return documents.read(root, p)
    if op in ("autoStatus", "autoConfig"):
        settings = automatic.config(root, p if op == "autoConfig" else None)
        if op == "autoConfig" and not secondary:
            automatic.worker.seen.clear()
        return {
            **settings,
            "paused": not secondary and profiles.capture(root) != root,
            "last": "" if secondary else automatic.worker.last,
            "notes": {} if secondary else automatic.worker.notes,
            "mac": not secondary and sys.platform == "darwin",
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
    if op not in ("preview", "save", "clean"):
        raise ValueError
    file = inbox()[p["pending"]] if p.get("pending") else None
    raw = file.read_bytes() if file else base64.b64decode(p["data"], validate=True)
    if op in ("preview", "clean"):
        rows, files = imports.unpack(raw)
        with closing(sqlite3.connect(root / "conversations.sqlite")) as db:
            prior = review.previous(db, imports.sha(raw), review.signature(rows, files))
        if op == "clean":
            if (
                not prior
                or not file
                or p["hash"] != imports.sha(raw)
                or imports.sha(file.read_bytes()) != p["hash"]
            ):
                raise ValueError
            file.unlink()
            return {"ok": True}
        reasons = []
        hint = review.hint(root, file.stat().st_mtime) if file else ""
        if file:
            digest, candidate = automatic.worker.hints.get(file.name, (None, None))
            if digest == imports.sha(raw):
                hint = candidate
        match = (
            None
            if prior
            else automatic.identify(
                root, rows, automatic.config(root)["aliases"], reasons, hint
            )
        )
        return dict(
            **imports.describe(raw, rows, files),
            duplicate=bool(prior),
            hint=hint,
            match=match,
            reason="".join(reasons),
        )
    p.pop("_reason", None)
    result = imports.save(root, raw, p)
    if file and imports.sha(file.read_bytes()) == p["hash"]:
        file.unlink(missing_ok=True)
    return result


def serve(handler, root, size):
    if not 0 < size <= 230 * 1024 * 1024:
        return handler.reply(413, "text/plain", b"Too large")
    locked = False
    try:
        payload = json.loads(handler.rfile.read(size))
        if payload["op"] not in ("health", "vaultStatus"):
            locked = BUSY.acquire(False)
            if not locked:
                return handler.reply(429, "text/plain", b"Busy")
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
        if locked:
            BUSY.release()
