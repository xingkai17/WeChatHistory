"""Opt-in, account-scoped local Markdown sync independent of browser lifetime."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from archive_tools import profiles
from project_paths import WEB

LOCK = threading.Lock()
DEST = Path.home() / "WeChatHistoryVault"
CONFIG = "vault-sync.json"
reader = None


def sha(data):
    return hashlib.sha256(data).hexdigest()


def atomic(target, data):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        temp.write(data)
    try:
        os.replace(temp.name, target)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def settings(root):
    file = root / CONFIG
    if file.is_symlink():
        raise ValueError
    return json.loads(file.read_text("utf8")) if file.exists() else {"enabled": False}


def safe_dir(path):
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise ValueError
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def render(chats, folder, cfg):
    node = shutil.which("node") or str(Path.home() / ".n/bin/node")
    payload = {
        "chats": chats,
        "folder": folder,
        "projects": cfg["projects"],
        "states": cfg["states"],
    }
    return json.loads(
        subprocess.run(
            [node, str(WEB / "knowledge.js")],
            input=json.dumps(payload, ensure_ascii=False).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=90,
            check=True,
        ).stdout
    )


def write(folder, files):
    changes = []
    for key, text in files:
        if not re.fullmatch(r"[\w ·-]+", key):
            raise ValueError
        path = folder / (key + ".md")
        if path.is_symlink():
            raise ValueError
        old = path.read_bytes() if path.exists() else None
        data = text.encode()
        prefix = ("<!-- WeChatHistory " + key + " ").encode()
        if old is not None:
            marker, sep, body = old.partition(b"\n")
            if not sep or marker != prefix + sha(body).encode() + b" -->":
                raise FileExistsError
            if body == data:
                continue
        changes.append((path, old, prefix + sha(data).encode() + b" -->\n" + data))
    for path, old, data in changes:
        if path.is_symlink() or (path.read_bytes() if path.exists() else None) != old:
            raise FileExistsError
        atomic(path, data)
    return len(changes)


def run(root, cfg):
    try:
        if cfg["scope"] and not re.fullmatch(
            "[a-f0-9]{16}(?:[a-f0-9]{16})?", cfg["scope"]
        ):
            raise ValueError
        if reader is None:
            from viewer import snapshot

            chats = snapshot(root)
        else:
            chats = reader(root)
        chats = [c for c in chats if not cfg["scope"] or c["id"] == cfg["scope"]]
        if not chats or any(c["unavailable"] for c in chats):
            raise ValueError
        account = root.name if root.parent.name == "profiles" else "default"
        name = "知识库-" + account + "-" + (cfg["scope"] or "all")
        files = render(chats, name, cfg)
        folder = safe_dir(safe_dir(safe_dir(DEST) / "WeChatHistory") / name)
        n = write(folder, files)
        cfg.update(last=int(time.time()), updated=n, total=len(files), error="")
    except FileExistsError:
        cfg.update(
            enabled=False,
            error="发现手改或同名笔记，已停止。请另存批注并检查目标目录。",
        )
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError, KeyError):
        cfg.update(
            enabled=False, error="同步已停止，请检查 Node.js、档案和本地目录权限。"
        )
    atomic(root / CONFIG, json.dumps(cfg).encode())


def manage(root, p):
    with LOCK:
        cfg = settings(root)
        if p["op"] == "vaultConfig":
            if p["enabled"] is False:
                cfg["enabled"] = False
                atomic(root / CONFIG, json.dumps(cfg).encode())
            elif p["enabled"] is True and p.get("confirm") is True:
                scope = p["scope"]
                if scope and not re.fullmatch("[a-f0-9]{16}(?:[a-f0-9]{16})?", scope):
                    raise ValueError
                projects = p.get("projects", [])
                states = p.get("states", {})
                if (
                    not isinstance(scope, str)
                    or not isinstance(projects, list)
                    or not isinstance(states, dict)
                    or len(projects) > 200
                    or any(
                        not isinstance(s, str) or not 1 <= len(s) <= 80
                        for s in projects
                    )
                ):
                    raise ValueError
                if any(
                    not re.fullmatch(r"wechat\.task\.[a-z0-9]+-[a-z0-9]+", k)
                    or v not in ("已完成", "已忽略")
                    for k, v in states.items()
                ):
                    raise ValueError
                cfg = {
                    "enabled": True,
                    "scope": scope,
                    "projects": projects,
                    "states": states,
                }
                run(root, cfg)
            else:
                raise ValueError
        elif p["op"] == "vaultRun" and cfg["enabled"]:
            run(root, cfg)
        return {k: v for k, v in cfg.items() if k not in ("states", "projects")}


def tick(base):
    roots = [base]
    profiles_dir = base / "profiles"
    if profiles_dir.is_dir() and not profiles_dir.is_symlink():
        for d in profiles_dir.iterdir():
            try:
                roots.append(profiles.resolve(base, d.name))
            except ValueError:
                continue
    for root in roots:
        try:
            with LOCK:
                cfg = settings(root)
                if cfg["enabled"]:
                    run(root, cfg)
        except (ValueError, OSError, KeyError):
            continue


def worker(base):
    while True:
        try:
            tick(base)
        except OSError:
            pass
        time.sleep(30)
