"""Build mode: planner -> coder -> reviewer, one task at a time."""
import asyncio
import json
import re

from .agents import load_agent
from .files import Workspace, diff
from .memory import Memory
from .providers import ModelError, chat
from .runner import FOUND, Runner

MAX_FIXES = 3
MAX_CALLS = 30
CONTEXT_CHARS = 40_000   # files shown to the coder
REVIEW_CHARS = 16_000    # smaller: Groq's free tier limits tokens per minute
NOTES_CHARS = 3_000      # shared memory shown to the planner
WEB_CHARS = 4_000        # of what the coder looked up, shown to the reviewer

PLAN_FORMAT = 'Reply with only JSON: {"message": "one short sentence", "tasks": ["task", "task"]}'
REPLAN_FORMAT = (
    'Reply with only JSON: {"message": "short answer to the user", "tasks": [...]}\n'
    '"tasks" is the full new list of tasks still to do, including the current one unless the user '
    'cancelled it. Leave finished tasks out. If the user only asked a question, repeat the list unchanged.'
)
CODE_FORMAT = """First write one or two sentences saying what you did.
Then give every file you create or change, always with its complete new content, like this:
=== FILE: relative/path.ext ===
full file content
=== END FILE ===
You cannot run commands or delete files."""
REVIEW_FORMAT = (
    'Reply with only JSON: {"verdict": "approved" or "changes", "message": "what is good, '
    'or exactly what to fix"}'
)
SUMMARY_FORMAT = """All tasks are finished. Write a short closing summary for the user in plain text, no Markdown,
at most 6 short lines: what was built, the main files, and how to open or run it.
Nobody has run the code, so do not say it was tested. End with one thing the user should check."""
FILE_BLOCK = re.compile(r"^=== FILE: (.+?) ===[ \t]*\r?\n(.*?)^=== END FILE ===", re.M | re.S)


def parse_json(text):
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON in reply")
    return json.JSONDecoder(strict=False).raw_decode(text[start:])[0]


def parse_files(text):
    """Split a coder reply into (message, [(path, content)])."""
    blocks = [(path.strip(), content) for path, content in FILE_BLOCK.findall(text)]
    message = FILE_BLOCK.sub("", text).strip()
    if "=== FILE:" in message:
        raise ValueError("a file block was cut off or has no === END FILE === line")
    return message, blocks


def clean_tasks(value):
    if not isinstance(value, list):
        raise ValueError("tasks must be a list")
    return [str(item).strip()[:200] for item in value if str(item).strip()][:10]


class Engine(Runner):
    """One project run."""

    def __init__(self, agents_dir, folder, notify=lambda: None, chat=chat):
        super().__init__(agents_dir, notify, chat)
        self.wake = asyncio.Event()
        self.set_folder(folder)

    # ---- state ----

    def set_folder(self, folder):
        workspace = Workspace(folder)     # a bad path raises here, before the run is touched
        self.stop(quiet=True)
        self.workspace = workspace
        self.memory = Memory(workspace.root)
        self.reset()

    def reset(self):
        self.goal = ""
        self.tasks = []
        self.messages = []
        self.pending = []      # user messages the agents have not seen yet
        self.history = []      # per task: {"task": id, "files": {name: [before, after]}}
        self.next_id = 1
        self.calls = 0
        self.links, self.lookups = set(), 0
        self.summary_due = False   # work was approved since the last summary
        self.status = "idle"   # idle | running | pausing | paused | stopped
        self.working = ""
        self.notify()

    def add_task(self, title):
        task = {"id": self.next_id, "title": title, "state": "waiting", "note": "", "fixes": 0}
        self.next_id += 1
        self.tasks.append(task)
        return task

    def find(self, task_id):
        return next((task for task in self.tasks if task["id"] == task_id), None)

    def changes(self):
        """Every file the agents changed, as a diff against what was there first."""
        first, last = {}, {}
        for entry in self.history:
            for name, (before, after) in entry["files"].items():
                first.setdefault(name, before)
                last[name] = after
        return [{"name": name, "diff": diff(name, first[name], last[name])} for name in sorted(last)]

    def state(self):
        return {
            "goal": self.goal, "status": self.status, "working": self.working, "messages": self.messages,
            "tasks": self.tasks, "files": self.changes(), "folder": str(self.workspace.root),
            "calls": self.calls, "max_calls": MAX_CALLS,
        }

    # ---- controls ----

    def start(self, goal):
        self.stop(quiet=True)
        self.reset()
        self.goal = goal
        self.say("you", goal)
        self.say("system", f"Working in {self.workspace.root}")
        self._launch()

    def say_user(self, text):
        self.say("you", text)
        if not self.goal:
            self.goal = text
        else:
            self.pending.append(text)
        if self.status in ("idle", "stopped"):
            self._launch()

    def pause(self):
        if self.status == "running":
            # The turn in progress finishes first.
            self.status = "pausing"
            self.notify()

    def resume(self):
        if self.job:
            self.status = "running"
            self.wake.set()
            self.notify()
        elif self.goal:
            self._launch()

    def _halted(self):
        for task in self.tasks:
            if task["state"] == "active":
                task["state"] = "waiting"

    def delete_task(self, task_id):
        task = self.find(task_id)
        if not task:
            return
        running = self.status == "running"
        if task["state"] == "active":
            self.stop(quiet=True)
        self.tasks.remove(task)
        self.say("system", f"You removed “{task['title']}”.")
        if running and not self.job:
            self._launch()

    def edit_task(self, task_id, title):
        task = self.find(task_id)
        if task and title:
            task["title"] = title
            self.notify()

    def move_up(self, task_id):
        task = self.find(task_id)
        if task and (index := self.tasks.index(task)) > 0:
            self.tasks[index - 1], self.tasks[index] = task, self.tasks[index - 1]
            self.notify()

    def undo(self):
        """Put back the files of the newest task that changed any."""
        self.stop(quiet=True)
        if not self.history:
            return
        entry = self.history.pop()
        skipped = []
        for name, (before, after) in entry["files"].items():
            try:
                if self.workspace.read(name) != after:
                    skipped.append(name)      # edited by someone since: leave it alone
                elif before is None:
                    self.workspace.delete(name)
                else:
                    self.workspace.write(name, before)
            except (OSError, ValueError):
                skipped.append(name)
        task = self.find(entry["task"])
        if task:
            task.update(state="waiting", note="", fixes=0)
        note = f" Left alone because they changed since: {', '.join(skipped)}." if skipped else ""
        self.say("system", f"Undid the changes for “{task['title'] if task else 'a removed task'}”.{note}")

    def _launch(self):
        self.calls = 0
        super()._launch()

    # ---- the loop ----

    async def _gate(self):
        """Wait here while the user has the run paused."""
        while self.status in ("pausing", "paused"):
            self.wake.clear()
            self.status = "paused"
            self.notify()
            await self.wake.wait()

    async def _loop(self):
        if not self.tasks:
            await self._plan()
        while True:
            await self._gate()
            if self.pending:
                await self._replan()
                continue
            task = next((t for t in self.tasks if t["state"] != "done"), None)
            if not task and self.summary_due:
                await self._summarize()
                continue        # the user may have added something meanwhile
            if not task:
                self.say("system", f"All tasks are finished. Your files are in {self.workspace.root}")
                return
            await self._work(task)

    def _spend(self):
        if self.calls >= MAX_CALLS:
            raise RuntimeError(f"reached the limit of {MAX_CALLS} model calls. Press Resume to allow more.")
        self.calls += 1

    async def _ask(self, role, prompt, parse):
        """One agent turn. Retries once if the reply has the wrong shape."""
        agent = load_agent(self.agents_dir, role)
        self.working = role
        self.notify()
        problem = ""
        for _ in range(2):
            self._spend()
            text = await self._call(agent, prompt + problem)
            try:
                result = parse(text)
                self.working = ""
                return result
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                problem = f"\n\nYour last reply could not be read ({error}). Follow the format exactly."
        raise RuntimeError(f"the {role} did not reply in the expected format")

    async def _plan(self):
        self.lookups = 0
        notes = self.memory.notes[-NOTES_CHARS:]
        background = f"Background from the team's shared memory (may not apply):\n{notes}\n\n" if notes else ""
        prompt = (
            f"{background}Project:\n{self.goal}\n\nFiles already in the folder: {self.workspace.list()[:100]}\n\n"
            f"{PLAN_FORMAT}"
        )
        def parse(text):
            data = parse_json(text)
            tasks = clean_tasks(data["tasks"])
            if not tasks:
                raise ValueError("no tasks")
            return str(data.get("message", "")), tasks

        message, titles = await self._ask("planner", prompt, parse)
        for title in titles:
            self.add_task(title)
        self.say("planner", message or f"I split this into {len(titles)} tasks.")

    async def _replan(self):
        self.lookups = 0
        said = list(self.pending)
        todo = [t for t in self.tasks if t["state"] != "done"]
        prompt = (
            f"Project:\n{self.goal}\n\n"
            f"Finished: {[t['title'] for t in self.tasks if t['state'] == 'done']}\n"
            f"Still to do (first is current): {[t['title'] for t in todo]}\n\n"
            f"The user says:\n" + "\n".join(said) + f"\n\n{REPLAN_FORMAT}"
        )
        def parse(text):
            data = parse_json(text)
            return str(data.get("message", "")), clean_tasks(data["tasks"])

        message, titles = await self._ask("planner", prompt, parse)
        self.pending = self.pending[len(said):]
        old = {t["title"]: t for t in todo}
        done = [t for t in self.tasks if t["state"] == "done"]
        self.tasks = done
        for title in titles:
            if title in old:
                self.tasks.append(old.pop(title))
            else:
                self.add_task(title)
        for task in self.tasks:
            if task["state"] != "done":
                task["note"] += "\nThe user said: " + " ".join(said)
        self.say("planner", message or "I updated the plan.")

    async def _summarize(self):
        """The reviewer's closing message. The run still finishes if this fails."""
        self.summary_due = False
        self.lookups = 0
        changed = [change["name"] for change in self.changes()]
        built = f"- Built in Build mode: {' '.join(self.goal.split())[:200]} (files: {', '.join(changed[:10])})"
        context, _ = self._context(changed, REVIEW_CHARS)
        prompt = (
            f"Project:\n{self.goal}\n\nFinished tasks: {[t['title'] for t in self.tasks]}\n\n"
            f"Files made or changed:\n{context}\n\n{SUMMARY_FORMAT}"
        )
        def parse(text):
            if not text.strip():
                raise ValueError("empty summary")
            return text.strip()[:1500]

        try:
            self.memory.notes = f"{self.memory.notes}\n{built}"
            self.say("reviewer", await self._ask("reviewer", prompt, parse))
        except (ModelError, RuntimeError, OSError) as error:
            self.working = ""
            self.say("system", f"No summary this time: {error}")

    def _context(self, names, limit):
        """File contents for a prompt. Returns (text, names shown in full)."""
        parts, shown, used = [], set(), 0
        for name in names:
            content = self.workspace.read(name)
            if content is None or used + len(content) > limit:
                parts.append(f"--- {name} (not shown) ---")
                continue
            used += len(content)
            shown.add(name)
            parts.append(f"--- {name} ---\n{content}")
        return "\n".join(parts) or "(the folder is empty)", shown

    async def _work(self, task):
        """One coder turn and one reviewer turn."""
        self.lookups = 0
        task["state"] = "active"
        number = self.tasks.index(task) + 1
        entry = next((e for e in self.history if e["task"] == task["id"]), None)
        if not task["fixes"] and not entry:
            self.say("planner", f"Task {number}: {task['title']}. Coder, you can start.")

        names = self.workspace.list()
        context, shown = self._context(names, CONTEXT_CHARS)
        prompt = (
            f"Project:\n{self.goal}\n\nCurrent task:\n{task['title']}\n{task['note']}\n\n"
            f"Files in the folder:\n{context}\n\n{CODE_FORMAT}\n"
            "Do not rewrite a file marked (not shown)."
        )
        message, blocks = await self._ask("coder", prompt, parse_files)
        if task not in self.tasks or self.pending:
            return                      # the user changed things meanwhile
        looked_up = f"{FOUND.format(text=self.web_text[:WEB_CHARS])}\n\n" if self.web_text else ""
        if looked_up:
            looked_up = "The coder had this from the web.\n" + looked_up.replace("You looked this up. It is", "It is")

        written, refused = [], []
        for name, content in blocks:
            try:
                key = self.workspace.resolve(name).relative_to(self.workspace.root).as_posix()
                if key in names and key not in shown:
                    raise ValueError(f"{key} was not shown in full, so it was not overwritten")
                before = self.workspace.read(key)
                if before is None and self.workspace.resolve(key).exists():
                    raise ValueError(f"{key} cannot be backed up, so it was not overwritten")
                self.workspace.write(key, content)
            except (OSError, ValueError) as error:
                refused.append(str(error))
                continue
            if not entry:
                entry = {"task": task["id"], "files": {}}
                self.history.append(entry)
            entry["files"].setdefault(key, [before, content])[1] = content
            written.append(key)
        summary = message[:600] or "Done."
        if written:
            summary += f"\nFiles: {', '.join(written)}. Reviewer, your turn."
        self.say("coder", summary)
        for problem in refused:
            self.say("system", problem)
        await self._gate()
        if task not in self.tasks or self.pending:
            return

        changed = sorted(entry["files"]) if entry else []
        others = [name for name in self.workspace.list() if name not in changed]
        review_context, _ = self._context(changed + others, REVIEW_CHARS)
        prompt = (
            f"Project:\n{self.goal}\n\nCurrent task:\n{task['title']}\n{task['note']}\n\n"
            f"The coder said:\n{message[:600]}\n\nRefused writes: {refused}\n\n{looked_up}"
            f"Changed in this task: {changed}\n\nFiles in the folder:\n{review_context}\n\n{REVIEW_FORMAT}"
        )
        def parse(text):
            data = parse_json(text)
            if data["verdict"] not in ("approved", "changes"):
                raise ValueError("verdict must be approved or changes")
            return data["verdict"], str(data.get("message", ""))

        verdict, feedback = await self._ask("reviewer", prompt, parse)
        if task not in self.tasks or self.pending:
            return
        if verdict == "approved":
            task["state"] = "done"
            self.summary_due = True
            self.say("reviewer", f"Approved. {feedback}".strip())
            return
        task["fixes"] += 1
        task["note"] += f"\nReviewer asked: {feedback}"
        self.say("reviewer", f"{feedback}\nCoder, please fix it.")
        if task["fixes"] >= MAX_FIXES:
            task["fixes"] = 0
            self.status = "pausing"
            self.say("system", f"{MAX_FIXES} fix rounds without approval. Send advice or delete the task, then press Resume.")
