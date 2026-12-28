import json
import os
import subprocess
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

    def test_codex_confirmation_and_isolation(self):
        choice = providers.options(self.root)[-1]
        self.assertEqual(choice["type"], "codex")
        request = dict(self.request, provider=choice)
        with (
            patch("analysis.codex_cli.shutil.which", return_value="/bin/codex"),
            patch("analysis.codex_cli.subprocess.run") as run,
        ):
            for override in [
                {"confirmed": False}, {"background": True},
                {"provider": dict(choice, model="other")},
                {"provider": dict(choice, args=["--trust"])},
            ]:
                with self.assertRaises(ValueError):
                    providers.generate(self.root, {**request, **override})
            run.assert_not_called()

            def invoke(args, **kwargs):
                self.assertEqual(args[-1], "-")
                self.assertNotIn(request["content"], str(args))
                self.assertIn(request["content"], kwargs["input"].decode())
                for flag in ("--ephemeral", "--ignore-user-config", "read-only", "shell_tool"):
                    self.assertIn(flag, args)
                self.assertNotIn("shell", kwargs)
                self.assertNotIn("CODEX_THREAD_ID", kwargs["env"])
                self.assertNotIn("OPENAI_BASE_URL", kwargs["env"])
                (Path(kwargs["cwd"]) / "answer.txt").write_text(" 好 ", encoding="utf-8")
                return subprocess.CompletedProcess(args, 0)

            run.side_effect = invoke
            for task in ("reply", "report", "ask", "contact"):
                self.assertEqual(providers.generate(self.root, dict(request, task=task)), "好")
                self.assertFalse(Path(run.call_args.kwargs["cwd"]).exists())

    def test_codex_missing_and_failed_no_fallback(self):
        self.path.unlink()
        request = dict(self.request, provider=providers.options(self.root)[0])
        with patch("analysis.codex_cli.shutil.which", return_value=None):
            with self.assertRaises(RuntimeError):
                providers.generate(self.root, request)
        with (
            patch("analysis.codex_cli.shutil.which", return_value="/bin/codex"),
            patch("analysis.codex_cli.subprocess.run") as run,
            patch.object(providers, "infer") as infer,
        ):
            for status in [1, 0]:
                run.return_value.returncode = status
                with self.assertRaises(RuntimeError):
                    providers.generate(self.root, request)
            infer.assert_not_called()
