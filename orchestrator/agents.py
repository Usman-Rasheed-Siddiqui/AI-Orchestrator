"""Agents are Markdown files: a small header (provider, model, ...) and instructions."""
import re
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from .providers import PROVIDERS

ROLES = ("planner", "coder", "reviewer")
RESERVED = {"you", "user", "system", "memory", "everyone", "all"}
NEW_AGENT = "provider: gemini\nmodel: gemini-3.5-flash-lite\nfallback: groq/openai/gpt-oss-20b\n"


@dataclass
class Agent:
    name: str
    provider: str
    model: str
    instructions: str
    fallback: str = ""   # provider/model to use when the first one fails; several are split by commas
    about: str = ""      # one line that tells teammates when to ask this agent
    internet: bool = False  # may search and read the web

    @property
    def models(self):
        backups = [item.strip().partition("/") for item in self.fallback.split(",") if item.strip()]
        return [(self.provider, self.model)] + [(provider, model) for provider, _, model in backups]


def _read(folder, name):
    parts = (Path(folder) / f"{name}.md").read_text(encoding="utf-8").split("---", 2)
    if len(parts) != 3 or parts[0].strip():
        raise ValueError(f"{name}.md needs a header between two --- lines")
    return parts[1], parts[2].strip()


def load_agent(folder, name):
    head, instructions = _read(folder, name)
    header = dict(
        (key.strip(), value.strip())
        for key, _, value in (line.partition(":") for line in head.splitlines())
        if value
    )
    if header.get("provider") not in PROVIDERS or not header.get("model"):
        raise ValueError(f"{name}.md needs a provider ({', '.join(PROVIDERS)}) and a model")
    agent = Agent(
        name, header["provider"], header["model"], instructions, header.get("fallback", ""),
        header.get("about", ""), header.get("internet", "").lower() == "yes",
    )
    if any(provider not in PROVIDERS or not model for provider, model in agent.models):
        raise ValueError(f"{name}.md: fallback must look like groq/openai/gpt-oss-120b")
    return agent


def save_instructions(folder, name, instructions, internet=None):
    """Replace what the agent is told. The header stays, apart from the internet switch if one is given."""
    head, _ = _read(folder, name)
    if internet is not None:
        lines = [line for line in head.strip().splitlines() if not line.startswith("internet:")]
        head = "\n" + "\n".join(lines + [f"internet: {'yes' if internet else 'no'}"]) + "\n"
    (Path(folder) / f"{name}.md").write_text(f"---{head}---\n{instructions.strip()}\n", encoding="utf-8")


# ---- the talk team: any number of agents, one file each ----

def team(folder):
    """Names of the agents in a team folder. The host leads if there is one."""
    names = [path.stem for path in Path(folder).glob("*.md")]
    return sorted(names, key=lambda name: (name != "host", name))


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def add_agent(folder, name, instructions, internet=True):
    key = slug(name)
    if not key or len(key) > 24 or key in RESERVED or PureWindowsPath(key).is_reserved():
        raise ValueError("Choose another name: 1 to 24 English letters or numbers, such as Fact Checker.")
    path = Path(folder) / f"{key}.md"
    if path.exists():
        raise ValueError(f"There is already an agent called {key}.")
    about = " ".join(instructions.split()).replace("---", "-")
    about = about if len(about) <= 140 else about[:139] + "…"
    path.write_text(
        f"---\n{NEW_AGENT}about: {about}\ninternet: {'yes' if internet else 'no'}\n---\n{instructions.strip()}\n",
        encoding="utf-8",
    )
    return key


def remove_agent(folder, name):
    names = team(folder)
    if name not in names:
        raise ValueError("That agent does not exist.")
    if len(names) == 1:
        raise ValueError("The team needs at least one agent.")
    (Path(folder) / f"{name}.md").unlink()
