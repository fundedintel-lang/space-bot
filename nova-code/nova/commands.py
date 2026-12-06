"""Custom slash commands — user-defined commands, Claude Code style.

A custom command is a markdown file with frontmatter in a commands
directory. It can inject a prompt with arguments substituted, and it can
optionally run in a sub-agent.

Locations (later wins):
  * ``~/.config/nova/commands/<name>.md``
  * ``<workspace>/.nova/commands/<name>.md``

Format::

    ---
    description: Run the test suite and report failures
    agent: main            # main | subagent (default: main)
    ---

    Run the full test suite with `pytest -q` (or the project's test
    command if different). Report: total tests, failures, and the root
    cause of each failure.

The first line of the body is the description if no frontmatter is used.
Arguments: write ``$1``, ``$2`` ... in the body; they substitute the
user's words after the command. Example: ``/review $1``.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CustomCommand:
    name: str
    description: str
    body: str
    agent: str = "main"      # "main" or "subagent"

    def render(self, args: list[str]) -> str:
        text = self.body
        for i, arg in enumerate(args, 1):
            text = text.replace(f"$%d" % i, arg)
            text = text.replace(f"${i}", arg)
        # collapse leftover unmatched $N to empty
        text = re.sub(r"\$\d+", "", text)
        return text.strip()


def user_commands_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "nova" / "commands"


def project_commands_dir(workspace: Path) -> Path:
    return Path(workspace) / ".nova" / "commands"


def load_commands(workspace: Path) -> dict[str, CustomCommand]:
    """Load custom commands from user + project dirs (project wins)."""
    out: dict[str, CustomCommand] = {}
    for directory in (user_commands_dir(), project_commands_dir(workspace)):
        if not directory.exists():
            continue
        for md in sorted(directory.glob("*.md")):
            cmd = _parse(md)
            if cmd:
                out[cmd.name] = cmd
    return out


def _parse(path: Path) -> CustomCommand | None:
    raw = path.read_text(encoding="utf-8", errors="replace")
    name = path.stem
    description = ""
    agent = "main"
    body = raw
    fm = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", raw, re.S)
    if fm:
        meta, body = fm.group(1), fm.group(2)
        for line in meta.splitlines():
            if ":" in line:
                key, _, value = line.partition(":")
                key, value = key.strip(), value.strip().strip("'\"")
                if key == "name" and value:
                    name = value
                elif key == "description":
                    description = value
                elif key == "agent":
                    agent = value if value in ("main", "subagent") else "main"
    if not description:
        for line in body.strip().splitlines():
            if line.startswith("#"):
                continue
            description = line.strip()
            break
    return CustomCommand(name=name, description=description or name,
                         body=body.strip(), agent=agent)


def catalog_text(commands: dict[str, CustomCommand]) -> str:
    if not commands:
        return "(no custom commands — add .md files to ~/.config/nova/commands/ or <project>/.nova/commands/)"
    lines = ["Custom commands (type /<name> to run):"]
    for name, c in sorted(commands.items()):
        lines.append(f"- /{name}: {c.description}")
    return "\n".join(lines)
