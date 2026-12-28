"""One local archive per profile. No auto-detection of the signed-in account."""

import re
import secrets
import sqlite3
import time
from contextlib import closing


def resolve(root, key):
    if not key:
        return root
    if not re.fullmatch("[0-9a-f]{24}", key):
        raise ValueError
    folder = root / "profiles" / key
    if (
        folder.parent.is_symlink()
        or folder.is_symlink()
        or not (folder / "label").is_file()
        or (folder / "label").is_symlink()
    ):
        raise ValueError
    return folder


def capture(root):
    marker = root / "capture-account"
    if not marker.exists():
        return root
    if marker.is_symlink():
        raise ValueError
    return resolve(root, marker.read_text(encoding="ascii"))


def manage(root, p):
    from collector.passive import prepare_index

    base = root / "profiles"
    if base.is_symlink():
        raise ValueError
    items = [{"id": "", "name": "默认账号"}]
    if base.is_dir():
        for item in sorted(base.iterdir()):
            if re.fullmatch("[0-9a-f]{24}", item.name) and (item / "label").is_file():
                items.append(
                    {
                        "id": item.name,
                        "name": (resolve(root, item.name) / "label").read_text(
                            encoding="utf8"
                        ),
                    }
                )
    if p.get("name") is not None:
        name = p["name"].strip()
        if not 0 < len(name) <= 32 or any(x["name"] == name for x in items):
            raise ValueError
        folder = base / secrets.token_hex(12)
        folder.mkdir(mode=0o700, parents=True)
        (folder / "ai").mkdir(mode=0o700)
        with closing(sqlite3.connect(folder / "conversations.sqlite")) as db, db:
            prepare_index(db)
        (folder / "label").write_text(name, encoding="utf8")
        items.append({"id": folder.name, "name": name})
    marker = root / "capture-account"
    if "capture" in p:
        from desktop.tray import busy

        key = p["capture"]
        if key not in {i["id"] for i in items} or busy(root / "passive.lock"):
            raise ValueError
        temp = base / ("select-" + secrets.token_hex(12))
        base.mkdir(mode=0o700, exist_ok=True)
        temp.write_text(key, encoding="ascii")
        if capture(root) != root and not key:
            with closing(sqlite3.connect(root / "conversations.sqlite")) as db, db:
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='auto_share'"
                ).fetchone():
                    db.execute("UPDATE auto_share SET since=?", (time.time_ns(),))
        temp.replace(marker)
    selected = capture(root)
    return {"items": items, "capture": selected.name if selected != root else ""}
