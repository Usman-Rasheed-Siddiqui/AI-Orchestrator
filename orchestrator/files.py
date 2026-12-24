"""Everything agents may do with files. Nothing outside the chosen folder."""
import difflib
from pathlib import Path

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".ssh", ".aws", ".orchestrator"}
SECRET_SUFFIXES = {".pem", ".key", ".pfx", ".p12"}
SECRET_NAMES = {"id_rsa", "id_ed25519", "credentials.json", ".npmrc", ".pypirc"}
MAX_FILE_BYTES = 200_000


class Workspace:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        if self.root == Path(self.root.anchor) or self.root == Path.home().resolve():
            raise ValueError("Choose a project folder, not a whole drive or your home folder.")
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve(self, name):
        """Return the full path for a relative name, or raise ValueError."""
        name = name.strip().replace("\\", "/")
        if not name or name.startswith("/") or ":" in name:
            raise ValueError(f"Not allowed: {name!r}")
        path = (self.root / name).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError(f"Outside the project folder: {name!r}")
        relative = path.relative_to(self.root)
        parts = [part.lower() for part in relative.parts]
        if (
            any(part in SKIP_DIRS or part.startswith(".env") for part in parts)
            or path.suffix.lower() in SECRET_SUFFIXES
            or path.name.lower() in SECRET_NAMES
        ):
            raise ValueError(f"Protected file: {name!r}")
        return path

    def list(self):
        names = []
        for path in sorted(self.root.rglob("*")):
            name = path.relative_to(self.root).as_posix()
            if SKIP_DIRS.intersection(name.split("/")):
                continue
            try:
                if self.resolve(name).is_file():
                    names.append(name)
            except (ValueError, OSError):
                pass
        return names

    def read(self, name):
        """Text of a file, or None if it is missing, too large or not text."""
        path = self.resolve(name)
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                return None
            return path.read_bytes().decode("utf-8")
        except (FileNotFoundError, UnicodeDecodeError):
            return None

    def write(self, name, content):
        path = self.resolve(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))

    def delete(self, name):
        self.resolve(name).unlink(missing_ok=True)


def diff(name, before, after):
    lines = difflib.unified_diff(
        (before or "").splitlines(), after.splitlines(),
        "before/" + name, "after/" + name, lineterm="",
    )
    return "\n".join(lines) or "No changes."
