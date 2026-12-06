"""Permission gate between the model and your disk/shell.

Modes:
  plan    — read-only. The agent can explore but cannot change anything.
  ask     — read freely; ask before writes/edits; ask before shell commands.
  auto    — file edits auto-approved; shell commands still ask.
  bypass  — everything allowed (you own the machine; still logged).

MCP tools (names like ``mcp__server__tool``) are gated like writes unless
the MCP server declares them read-only (``readOnlyHint`` annotation), in
which case they pass like reads. The ``task`` (sub-agent) tool itself is
always allowed through — the sub-agent's own actions are gated inside it.

A "confirmer" callback (UI) is called for gated actions and must return
True/False. Confirmers can also return "always" to allow that tool for the
rest of the session. A shared lock serialises confirmer calls so parallel
sub-agents / MCP calls never fight over the terminal prompt.
"""

from __future__ import annotations

import threading
from typing import Callable

READ_TOOLS = {
    "list_files", "read_file", "grep", "glob", "git_status", "git_diff",
    "read_notebook", "bash_poll",
}
WRITE_TOOLS = {"write_file", "edit_file", "apply_patch", "edit_notebook"}
SHELL_TOOLS = {"bash", "bash_run"}
NET_TOOLS = {"fetch_url", "web_search"}
ALWAYS_OK = {"todo_write", "task"}

Confirmer = Callable[[str, str], object]  # (tool_name, summary) -> bool | "always"


class PermissionManager:
    def __init__(self, mode: str = "ask", confirmer: Confirmer | None = None,
                 lock: threading.Lock | None = None,
                 readonly_dynamic: set[str] | None = None,
                 allowed_tools: set[str] | None = None,
                 denied_tools: set[str] | None = None):
        self.mode = mode
        self.confirmer = confirmer
        self.lock = lock or threading.Lock()
        self.readonly_dynamic = readonly_dynamic if readonly_dynamic is not None else set()
        self._always: set[str] = set()
        # Persistent allow/deny rules (from config settings).
        # Deny always wins; Allow auto-approves in ask mode.
        self.allowed_tools = set(allowed_tools or [])
        self.denied_tools = set(denied_tools or [])
        self.log: list[tuple[str, str, bool]] = []  # (tool, summary, allowed)

    # -- policy ---------------------------------------------------------------
    def needs_ask(self, tool: str) -> bool:
        if tool in self.denied_tools:
            return False  # handled as hard-deny in check()
        if tool in self.allowed_tools:
            return False  # persistent allow: never ask
        if tool in READ_TOOLS or tool in ALWAYS_OK or tool in self.readonly_dynamic:
            return False
        if tool in self._always:
            return False
        if self.mode == "bypass":
            return False
        if self.mode == "plan":
            return True  # handled as hard-deny in check()
        if tool.startswith("mcp__"):
            return self.mode in ("ask", "auto")
        if tool in WRITE_TOOLS:
            return self.mode == "ask"
        if tool in SHELL_TOOLS or tool in NET_TOOLS:
            return self.mode in ("ask", "auto")
        return self.mode == "ask"

    def is_hard_denied(self, tool: str) -> bool:
        if tool in self.denied_tools:
            return True
        if tool in READ_TOOLS or tool in ALWAYS_OK or tool in self.readonly_dynamic:
            return False
        return self.mode == "plan"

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
        with self.lock:
            answer = self.confirmer(tool, summary)
        allowed = answer is True or answer == "always"
        if answer == "always":
            self._always.add(tool)
        self.log.append((tool, summary, allowed))
        return allowed
