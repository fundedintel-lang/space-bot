"""Memory — cross-session persistent notes the agent can read and write.

Claude Code keeps facts, preferences, and project knowledge across
sessions. Nova does the same with a simple markdown file per workspace:

    <workspace>/.nova/memory.md

The agent gets a compact pointer to memory in its system prompt and can
use the ``memory_read`` / ``memory_write`` tools to consult or update it.
Memory is append/edit friendly: ``memory_write`` appends a dated entry,
or replaces a named section when given a ``section``.
"""

from __future__ import annotations

import time
from pathlib import Path

MEMORY_REL = Path(".nova") / "memory.md"


def memory_path(workspace: Path) -> Path:
    return Path(workspace) / MEMORY_REL


def load_memory(workspace: Path) -> str:
    p = memory_path(workspace)
    if not p.exists():
        return ""
    return p.read_text(encoding="utf-8", errors="replace")


def append_memory(workspace: Path, text: str) -> str:
    """Append a dated entry. Returns the path written."""
    p = memory_path(workspace)
    p.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M")
    entry = f"\n## {stamp}\n{text.strip()}\n"
    existing = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    if not existing:
        existing = "# Nova Memory\n\nDurable notes the agent should remember across sessions.\n"
    p.write_text(existing.rstrip() + "\n" + entry, encoding="utf-8")
    return str(p)


def replace_section(workspace: Path, section: str, text: str) -> bool:
    """Replace the content under a '## section' heading. Returns whether found."""
    import re
    p = memory_path(workspace)
    if not p.exists():
        return False
    content = p.read_text(encoding="utf-8", errors="replace")
    pattern = re.compile(
        r"(##\s+" + re.escape(section) + r"\s*\n)(.*?)(?=\n##\s|\Z)",
        re.S)
    m = pattern.search(content)
    if not m:
        return False
    new = pattern.sub(lambda mm: mm.group(1) + text.strip() + "\n", content, count=1)
    p.write_text(new, encoding="utf-8")
    return True


class Memory:
    """Agent-facing memory wrapper."""

    def __init__(self, workspace: Path):
        self.workspace = Path(workspace)

    def read(self) -> str:
        mem = load_memory(self.workspace)
        return mem or "(memory is empty)"

    def write(self, text: str, section: str | None = None) -> str:
        text = text.strip()
        if not text:
            return "nothing written (empty text)"
        if section:
            if replace_section(self.workspace, section, text):
                return f"Updated section '{section}' in memory."
            # section not found: append as a new section
            append_memory(self.workspace, f"## {section}\n{text}\n")
            return f"Added section '{section}' to memory."
        return f"Wrote to memory → {append_memory(self.workspace, text)}"
