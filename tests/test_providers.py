"""Uses a fake provider on this computer, so no real quota is spent."""
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from orchestrator import providers
from orchestrator.providers import ModelError, chat, wait_seconds

GROQ_LIMIT = "Rate limit reached for model `x` on tokens per minute (TPM): Limit 8000. Please try again in 23.1225s."


class ProvidersTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.replies = []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                test.sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status, headers, body = test.replies.pop(0)
                data = json.dumps(body).encode()
                self.send_response(status)
                for key, value in {"Content-Type": "application/json", "Content-Length": len(data), **headers}.items():
                    self.send_header(key, str(value))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{self.server.server_port}"
        for patch in (mock.patch.dict(providers.PROVIDERS, {"groq": ("TEST_ONLY_KEY", url)}),
                      mock.patch.dict(os.environ, {"TEST_ONLY_KEY": "test"}),
                      mock.patch.object(providers, "RETRY_PAUSE", 0)):
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    async def failure(self):
        with self.assertRaises(ModelError) as caught:
            await chat("groq", "x", "system", "prompt")
        return caught.exception

    async def test_limit_wait_from_message(self):
        self.replies = [(429, {}, {"error": {"message": GROQ_LIMIT}})]
        error = await self.failure()
        self.assertAlmostEqual(error.wait, 23.1225)
        self.assertEqual(str(error), "Groq's free limit was reached.")

    async def test_limit_wait_from_header(self):
        self.replies = [(429, {"Retry-After": "7"}, {"error": {"message": GROQ_LIMIT}})]
        self.assertEqual((await self.failure()).wait, 7)

    async def test_too_large_request_is_not_waited_for(self):
        self.replies = [(429, {}, {"error": {"message": "Request too large for model `x`: Limit 1000, Requested 2048."}})]
        error = await self.failure()
        self.assertIsNone(error.wait)
        self.assertIn("this large", str(error))

    async def test_overload_is_retried_then_reported(self):
        self.replies = [(503, {}, {}), (503, {}, {})]
        error = await self.failure()
        self.assertEqual((str(error), error.wait), ("Groq is overloaded right now.", None))

    async def test_garbled_reply_is_tried_again(self):
        good = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "Hi."}}]}
        self.replies = [(400, {}, {"error": {"message": "Parsing failed."}}), (200, {}, good)]
        self.assertEqual(await chat("groq", "x", "system", "prompt"), "Hi.")

    def test_wait_formats(self):
        for text, seconds in [("try again in 1h2m3s", 3723), ("try again in 7m12.5s", 432.5),
                              ("Please retry in 500ms", 0.5), ("no hint", providers.RETRY_PAUSE)]:
            with self.subTest(text=text):
                self.assertEqual(wait_seconds(Exception(text)), seconds)


if __name__ == "__main__":
    unittest.main()
