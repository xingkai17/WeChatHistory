"""Local desktop viewer for the passive WeChat archive."""

import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from archive_tools import automatic, imports, service, profiles, evidence
from analysis.analyst import Analyst
from analysis import providers, codex_cli
from analysis.local_model import infer
from collector.member_names import resolve_members
from collector.message_time import bracket_times
from collector.previews import coverage
from project_paths import DATA as ROOT, WEB as ASSETS

FILES = {
    "/focus.js": ("focus.js", "text/javascript"),
    "/knowledge.js": ("knowledge.js", "text/javascript"),
    "/hub.js": ("hub.js", "text/javascript"),
    "/account.js": ("account.js", "text/javascript"),
    "/library.js": ("library.js", "text/javascript"),
    "/library.css": ("library.css", "text/css"),
    "/workspace.js": ("workspace.js", "text/javascript"),
    "/insights.js": ("insights.js", "text/javascript"),
    "/": ("index.html", "text/html"),
    "/desk.js": ("desk.js", "text/javascript"),
    "/desk.css": ("desk.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


def reader(path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
    db.row_factory = sqlite3.Row
    return closing(db)


def link_images(db, chats):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='assets'").fetchone():
        return
    # Only resolve explicit references with a unique file in the same conversation.
    images = {(chat, name): digest for chat, name, digest in db.execute("""
        SELECT i.chat, a.name, min(a.digest) FROM assets a JOIN imports i ON i.hash=a.batch
        GROUP BY i.chat, a.name HAVING count(DISTINCT a.digest)=1
    """)}
    for chat in chats:
        for m in chat["messages"]:
            if m["time_source"] != "import":
                continue
            ref = re.fullmatch(r"\[图片\]\s*(.+\.(?:jpe?g|png|gif|webp))", m["body"], re.I)
            if ref and (digest := images.get((chat["id"], ref[1]))):
                m["image_id"] = digest


def snapshot(root):
    with reader(root / "conversations.sqlite") as db:
        chats = [
            dict(row)
            for row in db.execute("""
            SELECT c.id, c.title, c.updated, g.category, g.members
            FROM conversations c LEFT JOIN group_summary g ON c.id=g.id
            ORDER BY c.updated DESC, c.id""")
        ]
    for chat in chats:
        chat.update(messages=[], extra=[], unavailable=False)
        key = chat["id"]
        if not re.fullmatch(r"[a-f0-9]{16}(?:[a-f0-9]{16})?", key or ""):
            chat["unavailable"] = True
            continue
        path = root / ("watch-" + key) / "history.sqlite"
        if path.is_symlink() or path.parent.is_symlink():
            chat["unavailable"] = True
            continue
        try:
            with reader(path) as db:
                db.execute("BEGIN")
                fields = {r[1] for r in db.execute("PRAGMA table_info(messages)")}
                speakers = (
                    "nickname,avatar_key"
                    if chat["category"] and {"nickname", "avatar_key"} <= fields
                    else "NULL AS nickname,NULL AS avatar_key"
                )
                times = (
                    "message_at,time_source,captured_at"
                    if {"message_at", "time_source", "captured_at"} <= fields
                    else "NULL AS message_at,'unknown' AS time_source,NULL AS captured_at"
                )
                chat["messages"] = [
                    dict(row)
                    for row in db.execute(
                        f"SELECT segment, sender, body, {speakers},{times} FROM messages ORDER BY segment, seq"
                    )
                ]
                # Only expose per-chat ordinals, not persistent avatar fingerprints.
                resolve_members(chat["messages"])
                bracket_times(chat["messages"])
                chat["extra"] = [
                    row[0]
                    for row in db.execute(
                        "SELECT body FROM visible_text ORDER BY rowid"
                    )
                ]
        except sqlite3.Error:
            chat["unavailable"] = True
    return chats


analysis=Analyst(ROOT,snapshot)


class Viewer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def account(self):
        folder=profiles.resolve(ROOT,self.headers.get("X-Archive-Profile",""))
        if folder==ROOT:
            return ROOT,analysis
        local=Analyst(folder,snapshot)
        local.info["state"]="独立账号 · 本地规则模式"
        return folder,local

    def do_POST(self):
        host = "127.0.0.1:" + str(self.server.server_port)
        if (self.path not in ("/api/model","/api/search","/api/library") or self.headers.get("Host") != host
                or self.headers.get("Origin") != "http://" + host
                or self.headers.get("X-Archive-Viewer") != "1"
                or self.headers.get_content_type() != "application/json"):
            return self.reply(403, "text/plain", b"Forbidden")
        try:
            folder,engine=self.account()
            size = int(self.headers.get("Content-Length", "0"))
            if self.path == "/api/library":
                self.connection.settimeout(60)
                return service.serve(self, folder, size)
            if not 0 < size <= 40000:
                raise ValueError
            self.connection.settimeout(10)
            payload = json.loads(self.rfile.read(size))
            if self.path == "/api/search":
                result = engine.search(payload)
            elif isinstance(payload, dict) and "provider" in payload:
                result = providers.generate(folder, payload)
            else:
                result = infer(folder / "ai", payload)
        except (ValueError, RecursionError):
            return self.reply(400, "text/plain", b"Invalid input")
        except BlockingIOError:
            return self.reply(429, "text/plain", b"Busy")
        except codex_cli.CodexUnavailable:
            return self.reply(503, "text/plain", b"Codex CLI missing")
        except subprocess.TimeoutExpired:
            return self.reply(504, "text/plain", b"Timeout")
        except (OSError, subprocess.SubprocessError, RuntimeError):
            return self.reply(503, "text/plain", b"Model unavailable")
        self.reply(200, "application/json", json.dumps(result).encode())

    def do_GET(self):
        host = "127.0.0.1:" + str(self.server.server_port)
        if (
            self.headers.get("Host") != host
            or self.headers.get("Origin", "http://" + host) != "http://" + host
        ):
            return self.reply(403, "text/plain", b"Forbidden")
        if re.fullmatch(r"/\?account=[a-f0-9]{24}", self.path):
            self.path = "/"
        if self.path in FILES:
            name, mime = FILES[self.path]
            return self.reply(200, mime, (ASSETS / name).read_bytes())
        try:
            folder,engine=self.account()
        except ValueError:
            return self.reply(400,"text/plain",b"Invalid account")
        image = re.fullmatch(r"/api/image/([a-f0-9]{64})", self.path)
        if image and self.headers.get("X-Archive-Viewer") == "1":
            # Immutable content-addressed blobs can be read in parallel.
            try:
                data = imports.asset(folder, image[1]).read_bytes()
            except (OSError, ValueError, sqlite3.Error):
                return self.reply(404, "text/plain", b"Image unavailable")
            return self.reply(200, "application/octet-stream", data)
        if self.path not in ("/api/history","/api/analysis","/api/coverage","/api/models"):
            return self.reply(404, "text/plain", b"Not found")
        if self.headers.get("X-Archive-Viewer") != "1":
            return self.reply(403, "text/plain", b"Forbidden")
        try:
            if self.path == "/api/models":
                try:
                    result = providers.options(folder)
                except (OSError, ValueError):
                    return self.reply(400, "text/plain", b"Invalid models.json")
            elif self.path == "/api/coverage":
                result = coverage(folder,snapshot(folder))
            elif self.path == "/api/analysis":
                result = engine.info
            else:
                result = engine.annotate(snapshot(folder))
                try:
                    items = coverage(folder, result)["items"]
                except sqlite3.Error:
                    items = []
                evidence.enrich(result, items)
                with reader(folder / "conversations.sqlite") as db:
                    link_images(db, result)
            data = json.dumps(result, ensure_ascii=False).encode()
        except sqlite3.Error:
            return self.reply(503, "text/plain", b"Archive unavailable")
        self.reply(200, "application/json", data)


if __name__ == "__main__":
    os.umask(0o077)
    env = (ROOT / "ai/env").resolve()
    python = env / "bin/python"
    if python.is_file() and Path(sys.prefix).resolve() != env:
        os.execv(str(python), [str(python), "-u", str(Path(__file__).resolve())])
    with ThreadingHTTPServer(("127.0.0.1", 18765), Viewer) as server:
        print("http://127.0.0.1:18765/", flush=True)
        if sys.platform == "win32" and not (ROOT / "ai/encoder/model_quantized.onnx").exists():
            analysis.info["state"] = "本地规则模式"
        else:
            threading.Thread(target=analysis.run, daemon=True).start()
        if sys.platform == "darwin":
            threading.Thread(target=automatic.worker.run, args=(ROOT,), daemon=True).start()
        from archive_tools import vault
        vault.reader = lambda folder: (
            analysis.annotate(snapshot(folder)) if folder == ROOT else snapshot(folder)
        )
        threading.Thread(target=vault.worker, args=(ROOT,), daemon=True).start()
        server.serve_forever()
