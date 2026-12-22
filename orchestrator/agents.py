"""Agents are Markdown files: a small header (provider, model, fallback) and instructions."""
from dataclasses import dataclass
from pathlib import Path

from .providers import PROVIDERS

ROLES = ("planner", "coder", "reviewer")


@dataclass
class Agent:
    name: str
    provider: str
    model: str
    instructions: str
    fallback: str = ""   # provider/model to use when the first one fails


def load_agent(folder, name):
    text = (Path(folder) / f"{name}.md").read_text(encoding="utf-8")
    parts = text.split("---", 2)
    if len(parts) != 3 or parts[0].strip():
        raise ValueError(f"{name}.md needs a header between two --- lines")
    header = dict(
        (key.strip(), value.strip())
        for key, _, value in (line.partition(":") for line in parts[1].splitlines())
        if value
    )
    if header.get("provider") not in PROVIDERS or not header.get("model"):
        raise ValueError(f"{name}.md needs a provider ({', '.join(PROVIDERS)}) and a model")
    fallback = header.get("fallback", "")
    if fallback and (fallback.partition("/")[0] not in PROVIDERS or not fallback.partition("/")[2]):
        raise ValueError(f"{name}.md: fallback must look like groq/openai/gpt-oss-120b")
    return Agent(name, header["provider"], header["model"], parts[2].strip(), fallback)


def save_instructions(folder, name, instructions):
    agent = load_agent(folder, name)
    fallback = f"fallback: {agent.fallback}\n" if agent.fallback else ""
    (Path(folder) / f"{name}.md").write_text(
        f"---\nprovider: {agent.provider}\nmodel: {agent.model}\n{fallback}---\n{instructions.strip()}\n",
        encoding="utf-8",
    )
