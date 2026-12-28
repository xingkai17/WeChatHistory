import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from analysis import providers


class ProviderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "models.json"
        self.cfg = {
            "url": "http://127.0.0.1:11434/v1/chat/completions",
            "model": "demo",
            "key_env": "SAMPLE_KEY",
        }
        self.path.write_text(json.dumps({"example": self.cfg}))
        self.choice = providers.options(self.root)[0]
        self.request = {
            "task": "reply", "content": "合成测试", "provider": self.choice, "confirmed": True
        }

    def test_only_confirmed_interactive(self):
        with patch.object(providers, "HTTPConnection") as conn:
            for override in [
                {"confirmed": False},
                {"background": True},
                {"provider": dict(self.choice, url="https://invalid.example")},
            ]:
                with self.assertRaises(ValueError):
                    providers.generate(self.root, {**self.request, **override})
            conn.assert_not_called()

    def test_payload(self):
        with (
            patch.dict(os.environ, SAMPLE_KEY="example"),
            patch.object(providers, "HTTPConnection") as conn,
        ):
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"choices":[{"message":{"content":"OK"}}]}'
            self.assertNotIn("key_env", self.choice)
            self.assertEqual(providers.generate(self.root, self.request), "OK")
            data = conn.return_value.request.call_args.kwargs
            self.assertEqual(
                json.loads(data["body"])["messages"][1]["content"], "合成测试"
            )
            self.assertNotIn("example", data["body"])
            response.status = 302
            with self.assertRaises(RuntimeError):
                providers.generate(self.root, self.request)

    def test_bad_url(self):
        for url in [
            "http://remote.example/v1/chat/completions",
            "https://x:y@test.example/chat/completions",
            "file:///tmp/secret",
        ]:
            self.path.write_text(json.dumps({"x": {"url": url, "model": "demo"}}))
            with self.assertRaises(ValueError):
                providers.options(self.root)
