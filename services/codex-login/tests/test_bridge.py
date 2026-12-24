"""Runs inside the Hermes image (the bridge uses Hermes' Codex client): see README.md."""
import importlib.util
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location("bridge", Path(__file__).resolve().parents[1] / "bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

GOOD = {"id": "x", "created": 1, "model": "gpt-6-luna", "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop",
        "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}}


class APIConnectionError(Exception):
    pass


class LimitReached(Exception):
    status_code = 429

    def __init__(self, body):
        super().__init__("limit")
        self.body = body


class Bridge(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), bridge.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def post(self, path="/v1/chat/completions", **body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}{path}", json.dumps({"model": "gpt-6-luna", "messages": [], **body}).encode())
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.headers, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read().decode()

    def test_answers_plain_and_streamed(self):
        with mock.patch.object(bridge, "chat", return_value=GOOD):
            self.assertEqual(json.loads(self.post()[2])["choices"][0]["message"]["content"], "hi")
            text = self.post(stream=True)[2]
        self.assertIn('"usage"', text)
        self.assertTrue(text.endswith("data: [DONE]\n\n"))

    def test_a_dropped_connection_is_tried_once_more(self):
        with mock.patch.object(bridge, "chat", side_effect=[APIConnectionError(), GOOD]) as chat, mock.patch.object(bridge.time, "sleep"):
            self.assertEqual(self.post()[0], 200)
        self.assertEqual(chat.call_count, 2)
        with mock.patch.object(bridge, "chat", side_effect=APIConnectionError()) as chat, mock.patch.object(bridge.time, "sleep"):
            self.assertEqual(self.post()[0], 502)
        self.assertEqual(chat.call_count, 2)

    def test_the_plan_limit_says_when_it_opens(self):
        for body in ({"error": {"resets_in_seconds": 900}}, {"resets_at": time.time() + 900.9}):
            with mock.patch.object(bridge, "chat", side_effect=LimitReached(body)):
                status, headers, _ = self.post()
            self.assertEqual(status, 429)
            self.assertAlmostEqual(int(headers["Retry-After"]), 900, delta=2)
        with mock.patch.object(bridge, "chat", side_effect=LimitReached(None)):
            self.assertIsNone(self.post()[1]["Retry-After"])

    def test_no_login_is_401_and_other_paths_are_closed(self):
        with mock.patch.object(bridge, "_build_codex_client", return_value=(None, None)):
            self.assertEqual(self.post()[0], 401)
        self.assertEqual(self.post(path="/v1/responses")[0], 404)


if __name__ == "__main__":
    unittest.main()
