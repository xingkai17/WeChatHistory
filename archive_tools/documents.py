"""Explicit, bounded local text extraction. Ignore macros, links and formulas."""

import json
import sqlite3
import subprocess
import sys
import zipfile
from contextlib import closing
from pathlib import Path

LIMIT = 120000


def extract(path, ext):
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValueError
    if ext == "pdf":
        from pypdf import PdfReader

        pdf = PdfReader(path)
        for i, page in enumerate(pdf.pages):
            if i >= 80:
                break
            text = page.extract_text()
            if text.strip():
                yield f"第 {i + 1} 页 " + text
        return
    with zipfile.ZipFile(path) as z:
        if (
            len(z.infolist()) > 3000
            or sum(i.file_size for i in z.infolist()) > 40 * 1024 * 1024
        ):
            raise ValueError
        if ext == "docx":
            from defusedxml.ElementTree import fromstring

            tree = fromstring(z.read("word/document.xml"))
            for p in tree.findall(".//{*}p"):
                yield "".join(t.text or "" for t in p.findall(".//{*}t"))
            return
    from openpyxl import load_workbook

    with path.open("rb") as stream:
        book = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in book.worksheets[:12]:
                yield "工作表 " + sheet.title
                for i, row in enumerate(
                    sheet.iter_rows(
                        max_row=min(sheet.max_row or 1000, 1000),
                        max_col=min(sheet.max_column or 40, 40),
                        values_only=True,
                    )
                ):
                    yield (
                        str(i + 1)
                        + "\t"
                        + "\t".join(
                            str(c) if c is not None else "" for c in row
                        ).rstrip()
                    )
        finally:
            book.close()


def read(root, p):
    from archive_tools.imports import asset

    with closing(sqlite3.connect(root / "conversations.sqlite")) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS documents(digest TEXT PRIMARY KEY,body TEXT)"
        )
        if p["op"] == "docSearch":
            term = p["term"].strip().casefold()
            if not 1 <= len(term) <= 120:
                raise ValueError
            hits = []
            for digest, body in db.execute(
                "SELECT digest,body FROM documents WHERE digest IN (SELECT digest FROM assets)"
            ):
                at = body.casefold().find(term)
                if at >= 0:
                    hits.append(
                        {"id": digest, "text": body[max(0, at - 140) : at + 340]}
                    )
                if len(hits) >= 40:
                    break
            return {"hits": hits}
        h = p["id"]
        path = asset(root, h)
        row = db.execute("SELECT body FROM documents WHERE digest=?", (h,)).fetchone()
        if row:
            return {"text": row[0]}
        ext = next(
            (
                Path(n).suffix.lower()[1:]
                for (n,) in db.execute("SELECT name FROM assets WHERE digest=?", (h,))
                if Path(n).suffix.lower() in {".docx", ".xlsx", ".pdf"}
            ),
            None,
        )
        if not ext:
            raise ValueError
        try:
            result = subprocess.run(
                [sys.executable, "-I", __file__, str(path), ext],
                capture_output=True,
                timeout=15,
                check=True,
            )
            body = json.loads(result.stdout)
        except subprocess.SubprocessError as exc:
            raise ValueError from exc
        if not body.strip():
            raise ValueError
        db.execute("INSERT OR REPLACE INTO documents VALUES(?,?)", (h, body))
        return {"text": body}


if __name__ == "__main__":
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    value = ""
    for line in extract(Path(sys.argv[1]), sys.argv[2]):
        value += line + "\n"
        if len(value) >= LIMIT:
            break
    print(json.dumps(value[:LIMIT]))
