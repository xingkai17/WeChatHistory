"""Run with python -m tests.library_fixture. Uses only a disposable archive."""
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import viewer
from archive_tools import vault
from collector.passive import prepare_index

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        vault.DEST = Path(d) / "test-vault"
        viewer.ROOT = Path(d) / "wechat"
        viewer.ROOT.mkdir()
        with closing(sqlite3.connect(viewer.ROOT / "conversations.sqlite")) as db, db:
            prepare_index(db)
        if os.getenv("WH_TEST_QUALITY") == "1":
            from tests.test_quality import seed
            seed(viewer.ROOT)
        viewer.analysis = viewer.Analyst(viewer.ROOT, viewer.snapshot)
        with viewer.ThreadingHTTPServer(("127.0.0.1", 18769), viewer.Viewer) as server:
            server.serve_forever()
