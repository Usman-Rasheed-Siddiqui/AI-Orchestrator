import asyncio
import json
import socket
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import uvicorn
import websockets

from orchestrator.server import create_app

AGENTS = Path(__file__).resolve().parent.parent / "agents"


def get_status(url, host):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Host": host}), timeout=5) as reply:
            return reply.status
    except urllib.error.HTTPError as error:
        error.close()
        return error.code


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        app = create_app(AGENTS, Path(self.temp.name) / "project", self.port)
        self.server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        self.job = asyncio.create_task(self.server.serve(sockets=[sock]))
        while not self.server.started:
            await asyncio.sleep(0.01)

    async def asyncTearDown(self):
        self.server.should_exit = True
        await self.job
        self.temp.cleanup()

    def connect(self, origin):
        return websockets.connect(f"ws://127.0.0.1:{self.port}/ws", origin=origin)

    async def test_other_websites_are_refused(self):
        for origin in ("https://evil.example", None):
            with self.subTest(origin=origin), self.assertRaises(websockets.InvalidStatus):
                async with self.connect(origin):
                    pass

    async def test_other_host_names_are_refused(self):
        url = f"http://127.0.0.1:{self.port}/"
        self.assertEqual(await asyncio.to_thread(get_status, url, "localhost"), 200)
        self.assertEqual(await asyncio.to_thread(get_status, url, "evil.example"), 400)

    async def test_page_gets_state_without_keys(self):
        async with self.connect(f"http://localhost:{self.port}") as ws:
            state = json.loads(await asyncio.wait_for(ws.recv(), 5))
        self.assertEqual(state["status"], "idle")
        self.assertEqual([a["name"] for a in state["agents"]], ["planner", "coder", "reviewer"])
        self.assertNotIn("API_KEY", str(state))


if __name__ == "__main__":
    unittest.main()
