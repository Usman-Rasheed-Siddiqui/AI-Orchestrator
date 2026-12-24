"""What the team remembers about a project, kept in a .orchestrator folder inside it.

chat.jsonl  every message ever said, one per line, only ever added to
notes.md    short notes the agents read each turn; the user can edit them
"""
import json
from pathlib import Path


class Memory:
    def __init__(self, root):
        self.folder = Path(root) / ".orchestrator"
        self.chat_file = self.folder / "chat.jsonl"
        self.notes_file = self.folder / "notes.md"

    def _prepare(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        ignore = self.folder / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n", encoding="utf-8")     # chats should not end up on GitHub

    def log(self, entry):
        self._prepare()
        with self.chat_file.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def load(self):
        """The chat since the last "new chat", and how many of its messages are already in the notes."""
        messages, noted = [], 0
        try:
            lines = self.chat_file.read_text(encoding="utf-8", errors="replace").split("\n")
        except FileNotFoundError:
            lines = []
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue                # a line cut off by a crash
            if not isinstance(entry, dict):
                continue
            if entry.get("event") == "new":
                messages, noted = [], 0
            elif entry.get("event") == "noted":
                noted = entry["count"]
            elif "who" in entry and "text" in entry:
                messages.append(entry)
        return messages, min(noted, len(messages))

    @property
    def notes(self):
        try:
            return self.notes_file.read_text(encoding="utf-8", errors="replace").strip()
        except FileNotFoundError:
            return ""

    @notes.setter
    def notes(self, text):
        self._prepare()
        self.notes_file.write_text(text.strip() + "\n", encoding="utf-8")
