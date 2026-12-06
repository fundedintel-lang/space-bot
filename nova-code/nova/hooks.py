"""Hooks — automation that fires on tool events, Claude Code style.

A hook is a shell command (or a small inline action) bound to an event.
Hooks let you run linters, formatters, backups, logging, or guardrails
without the model knowing they exist.

Events:
  PreToolUse   — before a tool runs. Can block it by exiting non-zero
                 (stderr is fed back to the model).
  PostToolUse  — after a tool runs, with its result.
  SessionStart — when a session begins / resumes.
  SessionEnd   — when a session ends.

Hook config lives in ``~/.config/nova/hooks.json`` or
``<workspace>/.nova/hooks.json`` (project wins):

    {
      "hooks": {
        "PreToolUse": [
          {"matcher": "bash", "command": "echo bash about to run"}
        ],
        "PostToolUse": [
          {"matcher": "edit_file|write_file",
           "command": "python3 -m black --quiet {file}"}
        ]
      }
    }

``matcher`` is a regex on the tool name (empty = all tools).
``{file}``, ``{tool}``, ``{summary}`` in the command are substituted.
A PreToolUse hook that exits non-zero blocks the tool and returns its
stderr to the model.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path


def _short(text: str, limit: int = 2000) -> str:
    return text if len(text) <= limit else text[:limit] + "…[truncated]"


class HookResult:
    """Outcome of running hooks for an event."""

    def __init__(self):
        self.blocked: bool = False
        self.block_reason: str = ""
        self.notes: list[str] = []

    def block(self, reason: str):
        self.blocked = True
        self.block_reason = reason

    def note(self, text: str):
        self.notes.append(text)


def user_hooks_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "nova" / "hooks.json"


def load_hooks(workspace: Path) -> dict:
    """Load hooks from user + project config (project wins on key merge)."""
    hooks: dict = {}
    for path in (user_hooks_path(), Path(workspace) / ".nova" / "hooks.json"):
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for event, entries in (data.get("hooks") or {}).items():
            if isinstance(entries, list):
                hooks.setdefault(event, []).extend(entries)
    return hooks


class HookRunner:
    def __init__(self, workspace: Path, hooks: dict | None = None,
                 on_note=None):
        self.workspace = Path(workspace)
        self.hooks = hooks if hooks is not None else load_hooks(self.workspace)
        self.on_note = on_note or (lambda text: None)

    def fire(self, event: str, tool: str = "", summary: str = "",
             file: str = "", result: str = "") -> HookResult:
        """Run all hooks for an event. Returns a HookResult."""
        out = HookResult()
        for entry in self.hooks.get(event, []):
            matcher = entry.get("matcher", "")
            if matcher and not re.search(matcher, tool):
                continue
            command = entry.get("command", "")
            if not command:
                continue
            cmd = (command
                   .replace("{file}", str(file))
                   .replace("{tool}", str(tool))
                   .replace("{summary}", str(summary)))
            try:
                proc = subprocess.run(
                    cmd, shell=True, cwd=str(self.workspace),
                    capture_output=True, text=True, timeout=120,
                    encoding="utf-8", errors="replace",
                    env={**os.environ, "TERM": "dumb"})
            except (subprocess.TimeoutExpired, OSError) as exc:
                out.note(f"hook error ({event}/{tool}): {exc}")
                continue
            if event == "PreToolUse" and proc.returncode != 0:
                reason = (proc.stderr or proc.stdout or "").strip() or \
                    f"hook blocked {tool} (exit {proc.returncode})"
                out.block(_short(reason))
                return out
            text = (proc.stdout or "").strip()
            if text:
                out.note(text)
                self.on_note(f"[hook {event}] {text[:200]}")
        return out

    def session_start(self, resume: bool = False) -> HookResult:
        return self.fire("SessionStart", resume="true" if resume else "")

    def session_end(self) -> HookResult:
        return self.fire("SessionEnd")
