import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator.engine import Engine, parse_files
from orchestrator.providers import ModelError

AGENTS = Path(__file__).resolve().parent.parent / "agents"


def script(*replies):
    queue = list(replies)

    async def chat(provider, model, system, prompt):
        return queue.pop(0)

    return chat


PLAN = json.dumps({"message": "Plan ready.", "tasks": ["Write hello"]})
CODE = "Wrote it.\n=== FILE: hello.py ===\nprint('hi')\n=== END FILE ===\n"
SUMMARY = "I checked it. You have hello.py."
OK = json.dumps({"verdict": "approved", "message": "Good."})
NO = json.dumps({"verdict": "changes", "message": "Fix it."})


class EngineTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name) / "project"

    def tearDown(self):
        self.temp.cleanup()

    async def wait_for(self, engine, status):
        async with asyncio.timeout(5):
            while engine.status != status:
                await asyncio.sleep(0.01)

    async def run_engine(self, *replies):
        engine = Engine(AGENTS, self.folder, chat=script(*replies))
        engine.start("Say hello")
        await engine.job
        return engine

    async def test_full_run_then_undo(self):
        engine = await self.run_engine(PLAN, CODE, OK, SUMMARY)
        self.assertEqual((self.folder / "hello.py").read_text(), "print('hi')\n")
        self.assertEqual(engine.tasks[0]["state"], "done")
        self.assertEqual(engine.status, "idle")
        engine.undo()
        self.assertFalse((self.folder / "hello.py").exists())
        self.assertEqual(engine.tasks[0]["state"], "waiting")

    async def test_reviewer_summary_comes_last(self):
        engine = await self.run_engine(PLAN, CODE, OK, SUMMARY)
        self.assertEqual(engine.messages[-2], {"who": "reviewer", "text": SUMMARY})
        self.assertIn("All tasks are finished", engine.messages[-1]["text"])
        self.assertIn(str(engine.workspace.root), engine.messages[-1]["text"])

    async def test_failed_summary_does_not_fail_the_run(self):
        replies = script(PLAN, CODE, OK)

        async def chat(provider, model, system, prompt):
            if "closing summary" in prompt:
                raise ModelError("no quota")
            return await replies(provider, model, system, prompt)

        engine = Engine(AGENTS, self.folder, chat=chat)
        engine.start("Say hello")
        await engine.job
        self.assertEqual((engine.status, engine.working), ("idle", ""))
        self.assertIn("All tasks are finished", engine.messages[-1]["text"])

    async def test_undo_keeps_user_edits(self):
        engine = await self.run_engine(PLAN, CODE, OK, SUMMARY)
        (self.folder / "hello.py").write_text("mine")
        engine.undo()
        self.assertEqual((self.folder / "hello.py").read_text(), "mine")

    async def test_pauses_after_three_rejections(self):
        engine = Engine(AGENTS, self.folder, chat=script(PLAN, CODE, NO, CODE, NO, CODE, NO, CODE, OK, SUMMARY))
        engine.start("Say hello")
        await self.wait_for(engine, "paused")
        engine.resume()
        await engine.job
        self.assertEqual(engine.tasks[0]["state"], "done")

    async def test_pause_continues_with_the_reviewer(self):
        engine = Engine(AGENTS, self.folder)
        replies = script(PLAN, CODE, OK, SUMMARY)

        async def chat(provider, model, system, prompt):
            if engine.working == "coder":
                engine.pause()
            return await replies(provider, model, system, prompt)

        engine.chat = chat
        engine.start("Say hello")
        await self.wait_for(engine, "paused")
        self.assertEqual(engine.calls, 2)
        engine.resume()
        await engine.job
        self.assertEqual((engine.calls, engine.status), (4, "idle"))

    async def test_stop_cancels_and_restarts(self):
        engine = Engine(AGENTS, self.folder)

        async def hang(*args):
            await asyncio.sleep(60)

        engine.chat = hang
        engine.start("Say hello")
        await asyncio.sleep(0.01)
        engine.stop()
        self.assertEqual((engine.status, engine.job), ("stopped", None))
        engine.chat = script(PLAN, CODE, OK, SUMMARY)
        engine.resume()
        await engine.job
        self.assertEqual(engine.status, "idle")

    async def test_reviewer_sees_unchanged_files(self):
        self.folder.mkdir()
        (self.folder / "other.py").write_text("SHARED = 1")
        prompts = []
        replies = script(PLAN, CODE, OK, SUMMARY)

        async def chat(provider, model, system, prompt):
            prompts.append(prompt)
            return await replies(provider, model, system, prompt)

        engine = Engine(AGENTS, self.folder, chat=chat)
        engine.start("Say hello")
        await engine.job
        self.assertIn("SHARED = 1", prompts[2])

    async def limited_run(self, wait, times):
        """Run with a reviewer whose first `times` calls hit a limit. Returns (engine, sleeps, models)."""
        replies, sleeps, models = script(PLAN, CODE, OK, SUMMARY), [], []

        async def chat(provider, model, system, prompt):
            if engine.working == "reviewer":
                models.append(provider)
                if len(models) <= times:
                    raise ModelError("Limit reached.", wait)
            return await replies(provider, model, system, prompt)

        async def sleep(seconds):
            sleeps.append(seconds)

        engine = Engine(AGENTS, self.folder, chat=chat)
        with mock.patch("orchestrator.engine.asyncio.sleep", sleep):
            engine.start("Say hello")
            await engine.job
        self.assertEqual(engine.tasks[0]["state"], "done")
        return engine, sleeps, models

    async def test_short_limit_waits_for_the_same_model(self):
        _, sleeps, models = await self.limited_run(23.1, 1)
        self.assertEqual((sleeps, models[:2]), ([25], ["groq", "groq"]))

    async def test_repeated_limit_uses_backup(self):
        _, sleeps, models = await self.limited_run(5, 2)
        self.assertEqual((sleeps, models[:3]), ([6], ["groq", "groq", "gemini"]))

    async def test_long_limit_uses_backup_at_once(self):
        _, sleeps, models = await self.limited_run(3600, 1)
        self.assertEqual((sleeps, models[:2]), ([], ["groq", "gemini"]))

    async def test_uses_fallback_model(self):
        replies = script(PLAN, CODE, OK, SUMMARY)

        async def chat(provider, model, system, prompt):
            if provider == "openrouter":
                raise ModelError("openrouter is down")
            return await replies(provider, model, system, prompt)

        engine = Engine(AGENTS, self.folder, chat=chat)
        engine.start("Say hello")
        await engine.job
        self.assertEqual(engine.tasks[0]["state"], "done")

    async def test_bad_reply_stops_cleanly(self):
        engine = await self.run_engine("nonsense", "still nonsense")
        self.assertEqual(engine.status, "stopped")

    async def test_user_message_replans(self):
        engine = await self.run_engine(PLAN, CODE, OK, SUMMARY)
        new = json.dumps({"message": "Added.", "tasks": ["Add goodbye"]})
        engine.chat = script(new, CODE, OK, SUMMARY)
        engine.say_user("also say goodbye")
        await engine.job
        self.assertEqual([t["title"] for t in engine.tasks], ["Write hello", "Add goodbye"])
        self.assertTrue(all(t["state"] == "done" for t in engine.tasks))

    def test_cut_off_file_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_files("=== FILE: a.py ===\nprint(")


if __name__ == "__main__":
    unittest.main()
