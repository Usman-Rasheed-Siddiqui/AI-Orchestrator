"""Talk mode: agents chat with the user and each other. Whoever speaks chooses who answers.

The agent the user spoke to is the lead: teammates report back to it, and it answers the user.
"""
import re
from datetime import date

from .agents import load_agent, slug, team
from .files import Workspace
from .memory import Memory
from .providers import ModelError, chat
from .runner import Runner

MAX_TURNS = 10           # agent turns after each user message, so agents cannot chat forever
NOTE_AFTER = 8           # new messages before the shared notes are updated
RECENT = 6               # always show at least this many messages
CHAT_CHARS = 8_000       # recent chat shown to an agent; free tiers limit tokens per minute
MESSAGE_CHARS = 2_500
NOTES_CHARS = 3_000
MAX_SOURCES = 4

RULES = """It is your turn. Reply in this form:
TO: <one teammate's name, or user>
<your message>

- Write only your own message, never a reply for somebody else.
- Talk like a person in a group chat: plain text, no headings or tables, at most 120 words.
- Ask a teammate only if you need something from them. If you can answer the user, write TO: user.
- Teammates know only what is in the chat, so be specific about what you want.
- When you work out a number, show the short calculation, and check the sums of others.
- Never invent facts, sources or web addresses."""
LAST_TURN = "- This round has reached its limit: write TO: user and give them the best answer you have now."
NOTES_RULES = f"""Rewrite the notes so they include what is worth keeping from the new messages.
Reply with only the complete new notes: short lines starting with "- ", at most {NOTES_CHARS - 500} characters.
Keep what is still true, correct what has changed, and add nothing that was not said."""

THINKING = re.compile(r"<think>.*?</think>", re.S)
CITATION = re.compile(r"\s?【[^】]*】")


def title(name):
    return "User" if name == "you" else name.replace("-", " ").title()


def parse_reply(text, names):
    """Split a reply into (who it is for, message). Without a clear receiver it is for the user."""
    text = CITATION.sub("", THINKING.sub("", text)).strip()
    known = "|".join(re.escape(name).replace(r"\-", "[ -]") for name in sorted(names, key=len, reverse=True))
    # "TO: critic", or "[Host to Critic]" when a model copies the style of the chat it was shown.
    header = rf"^[ \t*_#>]*(?:TO[ *_]*:|\[[\w -]+ to )[ *_@]*({known}|the user|user|you)\b[\]*_:., \t]*"
    match = re.match(header, text, re.I)
    if not match:
        return "you", re.sub(r"^TO:.*\n", "", text).strip()
    body = text[match.end():]
    extra = re.search(header + "$", body, re.I | re.M)   # some models go on to write the answer as well
    if extra:
        body = body[:extra.start()]
    receiver = slug(match.group(1))
    return receiver if receiver in names else "you", body.strip()


class Talk(Runner):
    def __init__(self, agents_dir, folder, notes_agent, notify=lambda: None, chat=chat):
        """`notes_agent` is the file of the agent that keeps the shared notes."""
        super().__init__(agents_dir, notify, chat)
        self.notes_agent = notes_agent
        self.set_folder(folder)

    # ---- state ----

    def set_folder(self, folder):
        workspace = Workspace(folder)
        self.stop(quiet=True)
        self.workspace = workspace
        self.memory = Memory(workspace.root)
        self.messages, self.noted = self.memory.load()
        self.speaker = ""        # who has the next turn
        self.lead = ""           # who answers the user this round
        self.turns = 0
        self.links, self.lookups = set(), 0
        self.closing = False     # the user asked for a new chat
        self.status = "idle"
        self.notify()

    def state(self):
        return {"messages": self.messages, "status": self.status, "working": self.working,
                "turns": self.turns, "notes": self.memory.notes}

    def say(self, who, text, **extra):
        super().say(who, text, **extra)
        self.memory.log(self.messages[-1])

    # ---- controls ----

    def say_user(self, text):
        names = team(self.agents_dir)
        if not names:
            raise ValueError("Add an agent first.")
        named = [slug(word) for word in re.findall(r"(?<!\w)@([\w-]+)", text)]
        lead = next((name for name in named if name in names), None) or self._last_partner(names) or names[0]
        self.say("you", text, to=lead)
        self.speaker = self.lead = lead
        self.turns = 0
        self.lookups = 0
        if not self.job:
            self._launch()

    def _last_partner(self, names):
        """The agent the user is in a conversation with, unless that was the lead bringing in others."""
        for message in reversed(self.messages):
            if message.get("to") == "you":
                return message["who"] if message["who"] in names else None
        return None

    def new_chat(self):
        """Clear the chat, after putting what matters into the notes."""
        self.stop(quiet=True)
        self.closing = True
        self._launch()

    async def _close_chat(self):
        count = len(self.messages)
        if any(message["who"] != "system" for message in self.messages[self.noted:]):
            await self._remember()
        self.memory.log({"event": "new"})
        self.messages, self.noted, self.turns = self.messages[count:], 0, 0
        for message in self.messages:      # said while the notes were being written
            self.memory.log(message)
        self.closing = False

    def save_message(self, index):
        """Write one message to a new file in the project folder."""
        if type(index) is not int or not 0 <= index < len(self.messages):
            raise ValueError("That message is no longer in the chat.")
        message = self.messages[index]
        question = next((m["text"] for m in reversed(self.messages[:index]) if m["who"] == "you"), "")
        base = slug(re.sub(r"@[\w-]+", "", question))[:50].strip("-") or "note"
        name, number = f"notes/{base}.md", 2
        while self.workspace.resolve(name).exists():
            name, number = f"notes/{base}-{number}.md", number + 1
        links = "\n".join(f"- {page['title']}: {page['url']}" for page in message.get("sources", []))
        self.workspace.write(
            name, f"# {question or 'Note'}\n\n{message['text']}\n" + (f"\nSources found:\n{links}\n" if links else "")
        )
        self.say("system", f"Saved to {self.workspace.resolve(name)}")

    # ---- the conversation ----

    def _halted(self):
        self.speaker = ""
        self.closing = False

    async def _loop(self):
        if self.closing:
            await self._close_chat()
        while self.speaker:
            name, self.speaker = self.speaker, ""
            names = team(self.agents_dir)
            if name not in names:          # removed by the user meanwhile
                name = names[0]
            if self.lead not in names:
                self.lead = name
            self.turns += 1
            left = MAX_TURNS - self.turns
            last = left <= 0 or (left == 1 and name == self.lead)     # the lead gets the final word
            lead = self.lead
            receiver, text, sources = await self._turn(name, names, last)
            if last or receiver == name:
                receiver = "you"
            if name != lead and not last and (receiver == "you" or left == 1):
                receiver = lead
            self.say(name, text, to=receiver, **({"sources": sources} if sources else {}))
            if not self.speaker and receiver != "you":     # the user may have spoken meanwhile
                self.speaker = receiver
            if not self.speaker and len(self.messages) - self.noted >= NOTE_AFTER:
                await self._remember()

    async def _turn(self, name, names, last):
        agent = load_agent(self.agents_dir, name)
        self.working = name
        self.notify()
        mates = [f"- {title(mate)}: {load_agent(self.agents_dir, mate).about or 'a teammate'}"
                 for mate in names if mate != name]
        prompt = (
            f"You are {title(name)}, in a group chat with a user. Today is {date.today():%d %B %Y}.\n"
            f"The user is talking to {'you' if name == self.lead else title(self.lead)}, who gives the final answer.\n\n"
            f"Your teammates:\n" + ("\n".join(mates) or "(nobody else)") + "\n\n"
            f"Shared memory:\n{self.memory.notes[-NOTES_CHARS:] or '(empty)'}\n\n"
            f"The chat so far:\n{self._recent()}\n\n{RULES}" + (f"\n{LAST_TURN}" if last else "")
        )
        reply = await self._call(agent, prompt)
        receiver, text = parse_reply(reply, names)
        pages = list({page["url"]: page for page in self.found}.values())
        # Pages the agent mentions come first; the rest of the search results are mostly noise.
        used = [page for page in pages if page["url"].rstrip("/") in text]
        return receiver, text or "(no answer)", (used or pages)[:MAX_SOURCES]

    @staticmethod
    def _line(message):
        text = message["text"]
        if len(text) > MESSAGE_CHARS:
            text = text[:MESSAGE_CHARS] + " [cut]"
        links = "".join(f"\n(source: {page['url']})" for page in message.get("sources", []))
        return f"[{title(message['who'])} to {title(message.get('to', 'everyone'))}]\n{text}{links}"

    def _recent(self):
        """Everything not in the notes yet, and at least the last few messages, newest kept first."""
        start = max(0, min(self.noted, len(self.messages) - RECENT))
        lines, used = [], 0
        for message in reversed(self.messages[start:]):
            if message["who"] == "system":
                continue
            line = self._line(message)
            if lines and used + len(line) > CHAT_CHARS:
                break
            used += len(line)
            lines.append(line)
        return "\n\n".join(reversed(lines))

    async def _remember(self):
        """Update the shared notes. If it fails, the next round tries again."""
        self.working = "memory"
        self.notify()
        count, before = len(self.messages), self.memory.notes
        new = "\n\n".join(self._line(m) for m in self.messages[self.noted:count] if m["who"] != "system")
        prompt = f"Current notes:\n{before or '(empty)'}\n\nNew messages:\n{new[-4 * CHAT_CHARS:]}\n\n{NOTES_RULES}"
        agent = load_agent(self.notes_agent.parent, self.notes_agent.stem)
        try:
            notes = THINKING.sub("", await self._call(agent, prompt)).strip()
        except ModelError as error:
            self.say("system", f"The shared notes were not updated: {error}")
            return
        if self.memory.notes != before:
            return                       # the user edited the notes meanwhile: keep theirs
        self.memory.notes = notes[:2 * NOTES_CHARS]
        self.noted = count
        self.memory.log({"event": "noted", "count": count})
