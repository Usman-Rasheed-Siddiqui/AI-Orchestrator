import asyncio
import json
import shutil
import socket
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import uvicorn
import websockets

from orchestrator.__main__ import open_port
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
        self.agents = Path(self.temp.name) / "agents"
        shutil.copytree(AGENTS, self.agents)
        app = create_app(self.agents, Path(self.temp.name) / "project", self.port)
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

    async def test_missing_folder_is_reported_not_created(self):
        folder = Path(self.temp.name).resolve() / "typo"
        async with self.connect(f"http://localhost:{self.port}") as ws:
            async def reply(key, **data):
                await ws.send(json.dumps({"action": "set_folder", "text": str(folder), **data}))
                async with asyncio.timeout(5):
                    while True:
                        message = json.loads(await ws.recv())
                        if message.get(key) == str(folder):
                            return

            await reply("missing_folder")
            self.assertFalse(folder.exists())
            await reply("folder", create=True)
            self.assertTrue(folder.is_dir())

    async def test_busy_port_is_skipped(self):
        first, port = open_port()
        second, other = open_port()
        first.close()
        second.close()
        self.assertNotEqual(port, other)
        with self.assertRaises(SystemExit):
            open_port(self.port)

    async def test_page_gets_state_without_keys(self):
        async with self.connect(f"http://localhost:{self.port}") as ws:
            state = json.loads(await asyncio.wait_for(ws.recv(), 5))
        self.assertEqual(state["status"], "idle")
        self.assertEqual([a["name"] for a in state["agents"]], ["planner", "coder", "reviewer"])
        self.assertEqual([a["name"] for a in state["talk"]["agents"]], ["host", "critic", "researcher"])
        self.assertNotIn("API_KEY", str(state))

    async def test_broken_agent_file_does_not_hide_the_rest(self):
        (self.agents / "talk" / "critic.md").write_text("no header", encoding="utf-8")
        async with self.connect(f"http://localhost:{self.port}") as ws:
            state = json.loads(await asyncio.wait_for(ws.recv(), 5))
        self.assertIn("critic.md", state["error"])
        self.assertEqual([a["name"] for a in state["talk"]["agents"]], ["host", "researcher"])
        self.assertEqual(len(state["agents"]), 3)

    async def test_talk_agents_can_be_added_but_only_in_their_folder(self):
        async with self.connect(f"http://localhost:{self.port}") as ws:
            async def reply(**data):
                await ws.send(json.dumps(data))
                async with asyncio.timeout(5):
                    while True:
                        message = json.loads(await ws.recv())
                        if "tasks" not in message:
                            return message

            added = await reply(action="talk_add_agent", name="Historian", text="Know history.")
            self.assertEqual(added, {"added": "historian"})
            self.assertTrue((self.agents / "talk" / "historian.md").is_file())
            self.assertIn("error", await reply(action="talk_remove_agent", name="../coder"))
            self.assertTrue((self.agents / "coder.md").is_file())


if __name__ == "__main__":
    unittest.main()
