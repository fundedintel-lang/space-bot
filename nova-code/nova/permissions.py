"""Permission gate between the model and your disk/shell.

Modes:
  plan    — read-only. The agent can explore but cannot change anything.
  ask     — read freely; ask before writes/edits; ask before shell commands.
  auto    — file edits auto-approved; shell commands still ask.
  bypass  — everything allowed (you own the machine; still logged).

A "confirmer" callback (UI) is called for gated actions and must return
True/False. Confirmers can also return "always" to allow that tool for the
rest of the session.
"""

from __future__ import annotations

from typing import Callable

READ_TOOLS = {
    "list_files", "read_file", "grep", "glob", "git_status", "git_diff",
}
WRITE_TOOLS = {"write_file", "edit_file"}
SHELL_TOOLS = {"bash"}
NET_TOOLS = {"fetch_url"}

Confirmer = Callable[[str, str], object]  # (tool_name, summary) -> bool | "always"


class PermissionManager:
    def __init__(self, mode: str = "ask", confirmer: Confirmer | None = None):
        self.mode = mode
        self.confirmer = confirmer
        self._always: set[str] = set()
        self.log: list[tuple[str, str, bool]] = []  # (tool, summary, allowed)

    # -- policy ---------------------------------------------------------------
    def needs_ask(self, tool: str) -> bool:
        if tool in READ_TOOLS or tool == "todo_write":
            return False
        if tool in self._always:
            return False
        if self.mode == "bypass":
            return False
        if self.mode == "plan":
            return True  # handled as hard-deny in check()
        if tool in WRITE_TOOLS:
            return self.mode == "ask"
        if tool in SHELL_TOOLS or tool in NET_TOOLS:
            return self.mode in ("ask", "auto")
        return self.mode == "ask"

    def is_hard_denied(self, tool: str) -> bool:
        return self.mode == "plan" and tool not in READ_TOOLS and tool != "todo_write"

    # -- decision ---------------------------------------------------------------
    def check(self, tool: str, summary: str) -> bool:
        if self.is_hard_denied(tool):
            self.log.append((tool, summary, False))
            return False
        if not self.needs_ask(tool):
            self.log.append((tool, summary, True))
            return True
        if self.confirmer is None:
            # Non-interactive without a confirmer: deny gated actions safely.
            self.log.append((tool, summary, False))
            return False
        answer = self.confirmer(tool, summary)
        allowed = answer is True or answer == "always"
        if answer == "always":
            self._always.add(tool)
        self.log.append((tool, summary, allowed))
        return allowed
