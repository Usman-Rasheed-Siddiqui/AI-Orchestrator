import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator.agents import add_agent, load_agent, remove_agent, save_instructions, team
from orchestrator.files import Workspace
from orchestrator import internet
from orchestrator.providers import ModelError
from orchestrator.talk import MAX_TURNS, NOTE_AFTER, Talk, parse_reply

AGENTS = Path(__file__).resolve().parent.parent / "agents"
NAMES = ["host", "critic", "fact-checker"]


class ParseReplyTest(unittest.TestCase):
    def test_receivers(self):
        cases = {
            "TO: critic\nIs this right?": ("critic", "Is this right?"),
            "**TO:** @Critic\nIs this right?": ("critic", "Is this right?"),
            "TO: Fact Checker\nPlease check.": ("fact-checker", "Please check."),
            "to: user — Hello there": ("you", "— Hello there"),
            "TO: the user\nHello": ("you", "Hello"),
            "[Host to Critic]\nWhat do you think?": ("critic", "What do you think?"),
            "TO: somebody\nHello": ("you", "Hello"),
            "Just a plain answer.": ("you", "Just a plain answer."),
            "<think>TO: critic</think>TO: user\nHi": ("you", "Hi"),
            "TO: user\nIt is 5【1†L4-L7】.": ("you", "It is 5."),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_reply(text, NAMES), expected)

    def test_answer_written_for_someone_else_is_dropped(self):
        text = "TO: critic\nIs it true?\n\nTO: user\nYes, the critic agrees."
        self.assertEqual(parse_reply(text, NAMES), ("critic", "Is it true?"))


class TeamTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.team = Path(temp.name) / "talk"
        shutil.copytree(AGENTS / "talk", self.team)

    def test_add_edit_and_remove(self):
        add_agent(self.team, "Fact Checker", "You check facts.\n--- carefully ---")
        self.assertEqual(team(self.team)[0], "host")
        agent = load_agent(self.team, "fact-checker")
        self.assertTrue(agent.internet)
        self.assertEqual(agent.instructions, "You check facts.\n--- carefully ---")
        save_instructions(self.team, "fact-checker", "New job.")
        changed = load_agent(self.team, "fact-checker")
        self.assertEqual((changed.instructions, changed.about, changed.internet), ("New job.", agent.about, True))
        save_instructions(self.team, "fact-checker", "New job.", internet=False)
        self.assertFalse(load_agent(self.team, "fact-checker").internet)
        remove_agent(self.team, "fact-checker")
        self.assertNotIn("fact-checker", team(self.team))

    def test_bad_names_are_refused(self):
        for name in ("", "!!", "you", "con", "host", "x" * 25):
            with self.subTest(name=name), self.assertRaises(ValueError):
                add_agent(self.team, name, "Job")
        with self.assertRaises(ValueError):
            remove_agent(self.team, "../planner")


class TalkTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "project"
        self.prompts = []

    def talk(self, *replies, always=None):
        queue = list(replies)

        async def chat(provider, model, system, prompt):
            self.prompts.append(prompt)
            await asyncio.sleep(0)          # a real model takes time, so others can act meanwhile
            if "complete new notes" in prompt:
                return "- The user likes tea."
            reply = queue.pop(0) if queue else always
            if isinstance(reply, Exception):
                raise reply
            return reply

        return Talk(AGENTS / "talk", self.folder, AGENTS / "memory.md", chat=chat)

    def lines(self, talk):
        return [(m["who"], m.get("to")) for m in talk.messages]

    async def test_agents_choose_who_answers(self):
        talk = self.talk("TO: researcher\nFind it.", "TO: critic\nFound it.", "TO: host\nLooks right.", "TO: user\nHere.")
        talk.say_user("Is tea healthy?")
        await talk.job
        self.assertEqual(self.lines(talk), [
            ("you", "host"), ("host", "researcher"), ("researcher", "critic"), ("critic", "host"), ("host", "you"),
        ])
        self.assertEqual((talk.status, talk.working), ("idle", ""))
        self.assertIn("[Researcher to Critic]\nFound it.", self.prompts[2])     # they read each other

    async def test_mention_picks_the_agent_and_the_next_message_stays_with_it(self):
        talk = self.talk("TO: user\nNo.", "TO: user\nStill no.")
        talk.say_user("@critic good idea?")
        await talk.job
        talk.say_user("Are you sure?")
        await talk.job
        self.assertEqual([to for who, to in self.lines(talk) if who == "you"], ["critic", "critic"])

    async def test_endless_chat_is_stopped(self):
        talk = self.talk(*["TO: critic\nAgain?", "TO: host\nAgain?"] * MAX_TURNS)
        talk.say_user("Go")
        await talk.job
        spoken = [m for m in talk.messages if m["who"] not in ("you", "system")]
        self.assertLessEqual(len(spoken), MAX_TURNS)
        self.assertEqual((spoken[-1]["who"], spoken[-1]["to"]), ("host", "you"))

    async def test_teammates_report_to_the_lead(self):
        talk = self.talk("TO: researcher\nFind it.", "TO: user\nFound it.", "TO: user\nIt is so.")
        talk.say_user("Is it so?")
        await talk.job
        self.assertEqual(self.lines(talk)[1:], [("host", "researcher"), ("researcher", "host"), ("host", "you")])

    async def test_user_message_during_a_turn_goes_next(self):
        talk = self.talk("TO: researcher\nFind it.", "TO: user\nHello to you.")
        talk.say_user("Look something up")
        await asyncio.sleep(0)
        self.assertEqual(talk.working, "host")
        talk.say_user("@critic wait, hello")
        await talk.job
        self.assertEqual(self.lines(talk)[-1], ("critic", "you"))

    async def test_sources_come_from_the_search(self):
        pages = [{"title": "B", "url": "https://b.example"}, {"title": "A", "url": "https://a.example/page"}]

        async def search(query):
            return "text about " + query, pages, "DuckDuckGo"

        talk = self.talk("SEARCH: tea", "TO: user\nSee https://a.example/page for more.")
        with mock.patch.object(internet, "search", search):
            talk.say_user("@researcher look")
            await talk.job
        self.assertEqual(talk.messages[-1]["sources"], [{"title": "A", "url": "https://a.example/page"}])

    async def test_memory_survives_a_restart_and_new_chat(self):
        talk = self.talk(always="TO: user\nOk.")
        for number in range(NOTE_AFTER // 2):
            talk.say_user(f"Message {number}")
            await talk.job
        self.assertEqual(talk.memory.notes, "- The user likes tea.")
        again = self.talk(always="TO: user\nOk.")
        self.assertEqual((again.messages, again.noted), (talk.messages, NOTE_AFTER))
        again.new_chat()
        await again.job
        self.assertEqual((again.messages, again.status), ([], "idle"))
        third = self.talk(always="TO: user\nOk.")
        self.assertEqual(third.messages, [])
        third.say_user("Hi")
        await third.job
        self.assertIn("The user likes tea", self.prompts[-1])

    async def test_message_sent_while_a_new_chat_starts_is_kept(self):
        talk = self.talk(always="TO: user\nOk.")
        talk.say_user("Old")
        await talk.job
        talk.new_chat()
        await asyncio.sleep(0)
        self.assertEqual(talk.working, "memory")
        talk.say_user("New")
        await talk.job
        self.assertEqual([m["text"] for m in talk.messages], ["New", "Ok."])
        self.assertEqual(self.talk().messages, talk.messages)

    async def test_edited_notes_are_not_overwritten(self):
        talk = self.talk()

        async def chat(*args, **options):
            talk.memory.notes = "- Mine."
            return "- Theirs."

        talk.chat = chat
        talk.say("you", "Hi", to="host")
        await talk._remember()
        self.assertEqual((talk.memory.notes, talk.noted), ("- Mine.", 0))

    async def test_failure_is_shown_and_the_chat_goes_on(self):
        talk = self.talk(ModelError("no quota"), ModelError("no quota"), "TO: user\nBack.")
        talk.say_user("Hi")
        await talk.job
        self.assertEqual(talk.status, "stopped")
        talk.say_user("Hi again")
        await talk.job
        self.assertEqual((talk.status, talk.messages[-1]["text"]), ("idle", "Back."))

    async def test_save_never_overwrites_and_memory_is_hidden_from_build(self):
        talk = self.talk(always="TO: user\nTea is fine.")
        talk.say_user("@host Is tea ok?")
        await talk.job
        talk.save_message(1)
        talk.save_message(1)
        self.assertEqual(Workspace(self.folder).list(), ["notes/is-tea-ok-2.md", "notes/is-tea-ok.md"])
        with self.assertRaises(ValueError):
            Workspace(self.folder).write(".orchestrator/notes.md", "x")
        self.assertEqual((self.folder / ".orchestrator" / ".gitignore").read_text(), "*\n")
        for index in (-1, 99, None, True):
            with self.subTest(index=index), self.assertRaises(ValueError):
                talk.save_message(index)

    async def test_damaged_chat_file_still_loads(self):
        talk = self.talk()
        talk.say("you", "line\u2028break", to="host")
        with talk.memory.chat_file.open("a", encoding="utf-8") as file:
            file.write('{"who": "ho')
        self.assertEqual([m["text"] for m in self.talk().messages], ["line\u2028break"])


if __name__ == "__main__":
    unittest.main()
