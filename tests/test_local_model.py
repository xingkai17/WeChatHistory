import json
import unittest
from http.client import HTTPConnection
from threading import Thread
from unittest.mock import patch

import viewer
from analysis.local_model import infer


class ModelTest(unittest.TestCase):
    def test_invalid_input(self):
        for payload in [[], {}, {"task": "untrusted", "content": "x"},
                        {"task": "ask", "content": "x"*6001}]:
            with self.assertRaises(ValueError):
                infer(None, payload)

    def test_origin(self):
        server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), viewer.Viewer)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        host = "127.0.0.1:%d" % server.server_port
        with patch("viewer.infer", return_value="ok") as model:
            for origin, status in [("https://example.org",403),("http://"+host,200)]:
                client = HTTPConnection(host, timeout=3)
                client.request("POST", "/api/model", json.dumps({"task":"ask","content":"test"}),
                               {"Origin":origin, "Content-Type":"application/json",
                                "X-Archive-Viewer":"1"})
                response = client.getresponse()
                self.assertEqual(response.status, status)
                response.read()
                client.close()
            model.assert_called_once()
