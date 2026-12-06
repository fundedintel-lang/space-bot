"""Skills — Claude Code-style reusable instruction bundles.

A skill is a folder with a ``SKILL.md`` file. It carries a name,
description, and detailed instructions the agent can activate on demand.
Skills live in two places (later wins):

  * user-level:  ``~/.nova/skills/<name>/SKILL.md``
  * project-level: ``<workspace>/.nova/skills/<name>/SKILL.md``

``SKILL.md`` uses YAML-ish frontmatter (kept dependency-free — we parse a
minimal ``key: value`` block at the top):

    ---
    name: my-skill
    description: What this skill does, when to use it.
    ---

    # Instructions...

The agent never loads skill bodies by default (keeps context small). It
sees a catalog of available skills (name + description) in the system
prompt. The model activates one via the ``skill`` tool, which injects
that skill's body as a system message for the rest of the turn.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Skill:
    name: str
    description: str
    body: str
    path: Path


@dataclass
class SkillCatalog:
    skills: dict[str, Skill] = field(default_factory=dict)

    def user_dir(self) -> Path:
        import os
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg) if xdg else Path.home() / ".config"
        return base / "nova" / "skills"

    def project_dir(self, workspace: Path) -> Path:
        return Path(workspace) / ".nova" / "skills"

    def discover(self, workspace: Path) -> list[Skill]:
        """Load skills from user + project dirs. Later (project) wins."""
        found: dict[str, Skill] = {}
        for directory in (self.user_dir(), self.project_dir(workspace)):
            if not directory.exists():
                continue
            for skill_dir in sorted(directory.iterdir()):
                if not skill_dir.is_dir():
                    continue
                marker = skill_dir / "SKILL.md"
                if not marker.exists():
                    continue
                skill = self._parse(skill_dir, marker)
                if skill:
                    found[skill.name] = skill
        self.skills = found
        return list(found.values())

    @staticmethod
    def _parse(skill_dir: Path, marker: Path) -> Skill | None:
        raw = marker.read_text(encoding="utf-8", errors="replace")
        name = skill_dir.name
        description = ""
        body = raw
        # Parse minimal frontmatter: --- ... ---
        fm = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", raw, re.S)
        if fm:
            meta, body = fm.group(1), fm.group(2)
            for line in meta.splitlines():
                if ":" in line:
                    key, _, value = line.partition(":")
                    key = key.strip()
                    value = value.strip().strip("'\"")
                    if key == "name" and value:
                        name = value
                    elif key == "description":
                        description = value
        # description can also be a top line of body if no frontmatter
        if not description:
            first = body.strip().splitlines()
            if first:
                # first non-heading line as description
                for line in first:
                    if line.startswith("#"):
                        continue
                    description = line.strip()
                    break
        return Skill(name=name, description=description or name,
                     body=body.strip(), path=marker)

    def get(self, name: str) -> Skill | None:
        return self.skills.get(name)

    def catalog_text(self) -> str:
        """Compact listing for the system prompt."""
        if not self.skills:
            return "(no skills installed — see nova-code/skills/ for the format)"
        lines = ["Available skills (activate with the `skill` tool):"]
        for name, s in sorted(self.skills.items()):
            lines.append(f"- {name}: {s.description}")
        return "\n".join(lines)
