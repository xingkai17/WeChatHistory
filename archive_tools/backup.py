"""Portable encrypted archive snapshots. Restore only to a fresh directory."""

import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

MAGIC = b"WCH1"
MAX = 160 * 1024 * 1024
ALLOWED = re.compile(
    r"conversations\.sqlite|watch-[0-9a-f]{16}(?:[0-9a-f]{16})?/history\.sqlite|assets/[0-9a-f]{64}|settings.json"
)


def cipher(password, salt):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    if not 12 <= len(password) <= 1024:
        raise ValueError
    return AESGCM(
        Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())
    )


def export(root, password, settings):
    salt = os.urandom(16)
    nonce = os.urandom(12)
    aes = cipher(password, salt)
    out = io.BytesIO()
    with tempfile.TemporaryDirectory() as d, zipfile.ZipFile(out, "w") as z:
        z.writestr("settings.json", json.dumps(settings, ensure_ascii=False))
        with closing(
            sqlite3.connect(
                (root / "conversations.sqlite").as_uri() + "?mode=ro", uri=True
            )
        ) as db:
            assets = (
                [
                    root / "assets" / h
                    for (h,) in db.execute("SELECT DISTINCT digest FROM assets")
                    if re.fullmatch("[a-f0-9]{64}", h)
                ]
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='assets'"
                ).fetchone()
                else []
            )
        paths = [
            root / "conversations.sqlite",
            *root.glob("watch-*/history.sqlite"),
            *assets,
        ]
        for path in paths:
            name = path.relative_to(root).as_posix()
            if not ALLOWED.fullmatch(name):
                continue
            if (
                path.is_symlink()
                or path.parent.is_symlink()
                or out.tell() + path.stat().st_size > MAX
            ):
                raise ValueError
            if name.endswith(".sqlite"):
                tmp = Path(d) / "copy"
                with (
                    closing(
                        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
                    ) as source,
                    closing(sqlite3.connect(tmp)) as dest,
                ):
                    source.backup(dest)
                z.write(tmp, name)
                tmp.unlink()
            else:
                z.write(path, name)
    if out.tell() > MAX:
        raise ValueError
    return MAGIC + salt + nonce + aes.encrypt(nonce, out.getvalue(), MAGIC)


def restore(root, password, raw):
    from cryptography.exceptions import InvalidTag

    if raw[:4] != MAGIC or len(raw) > MAX + 48:
        raise ValueError
    try:
        data = cipher(password, raw[4:20]).decrypt(raw[20:32], raw[32:], MAGIC)
    except InvalidTag as e:
        raise ValueError from e
    folder = Path(tempfile.mkdtemp(prefix="restored-", dir=root.parent))
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if "conversations.sqlite" not in z.namelist() or len(z.infolist()) > 20000:
                raise ValueError
            for item in z.infolist():
                if (
                    not ALLOWED.fullmatch(item.filename)
                    or item.compress_type != zipfile.ZIP_STORED
                ):
                    raise ValueError
                file = folder / item.filename
                file.parent.mkdir(exist_ok=True)
                with file.open("xb") as f:
                    f.write(z.read(item))
            settings = json.loads((folder / "settings.json").read_bytes())
            if not isinstance(settings, dict):
                raise TypeError
            return {"folder": folder.name, "settings": settings}
    except Exception:
        shutil.rmtree(folder)
        raise
