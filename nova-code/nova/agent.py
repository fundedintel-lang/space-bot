"""The agent loop — the heart of Nova Code.

    user task
      -> model streams text/tool-calls
      -> tools execute (permission-gated, checkpointed)
      -> tool results go back to the model
      -> repeat until the model answers with plain text, or max_turns hits

Fallback: small local models sometimes ignore the API tool-calling format
and emit a fenced ``nova-tool`` JSON block instead. We catch that too, so
weaker (but free) local models still work as agents.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from nova.config import Config
from nova.permissions import PermissionManager
from nova.prompt import build_system_prompt
from nova.providers import Provider, ProviderError
from nova.session import Session
from nova.tools import TOOL_DEFS, ToolError, ToolRunner, tool_summary

_FALLBACK_RE = re.compile(r"```nova-tool\s*(\{.*?\})\s*```", re.S)


class AgentCancelled(Exception):
    pass


class Agent:
    def __init__(self, config: Config, ui=None, provider: Provider | None = None,
                 confirmer=None):
        self.config = config
        self.ui = ui
        self.provider = provider or Provider(config)
        self.permissions = PermissionManager(
            mode=config.mode,
            confirmer=confirmer if confirmer is not None
            else (ui.confirm if ui else None))
        self.runner = ToolRunner(
            config.workspace, self.permissions,
            bash_timeout=config.bash_timeout,
            allow_outside=config.allow_outside_workspace)
        self.session = Session(
            config.workspace,
            build_system_prompt(config.workspace, config.mode))

    # -- context ---------------------------------------------------------------
    def refresh_system_prompt(self):
        fresh = build_system_prompt(self.config.workspace, self.config.mode)
        if self.session.messages and self.session.messages[0]["role"] == "system":
            self.session.messages[0]["content"] = fresh
        else:
            self.session.messages.insert(0, {"role": "system", "content": fresh})

    def rebuild_provider(self):
        self.provider = Provider(self.config)

    # -- one user turn ------------------------------------------------------------
    def run_turn(self, user_text: str) -> str:
        """Run one task to completion. Returns the model's final text."""
        self.refresh_system_prompt()
        self.session.add_user(user_text)
        final_text = ""

        for turn in range(1, self.config.max_turns + 1):
            if self.ui:
                self.ui.start_spinner(f"thinking (step {turn})")
            text_parts: list[str] = []
            tool_calls: list[dict] = []
            try:
                for event in self.provider.stream_chat(
                        self.session.messages, tools=TOOL_DEFS):
                    if event["type"] == "text":
                        text_parts.append(event["text"])
                        if self.ui:
                            self.ui.begin_text()
                            self.ui.text_delta(event["text"])
                    elif event["type"] == "tool_call":
                        tool_calls.append(event["call"])
                    elif event["type"] == "done":
                        self.session.add_usage(event.get("usage") or {})
            except ProviderError:
                if self.ui:
                    self.ui.stop_spinner()
                raise
            except KeyboardInterrupt:
                if self.ui:
                    self.ui.stop_spinner()
                raise AgentCancelled("cancelled by user")

            text = "".join(text_parts)
            if self.ui:
                self.ui.stop_spinner()

            # Fallback text-protocol for models without native tool calling.
            if not tool_calls:
                tool_calls, text = self._parse_fallback(text)

            if self.ui:
                self.ui.end_text(text)

            if not tool_calls:
                self.session.add_assistant(text)
                final_text = text.strip()
                break

            # Record the assistant tool-call message, then execute each call.
            api_calls = [{
                "id": c.get("id") or f"call_{i}",
                "type": "function",
                "function": {
                    "name": c.get("name", ""),
                    "arguments": c.get("arguments") or "{}",
                },
            } for i, c in enumerate(tool_calls)]
            self.session.add_assistant(text, api_calls)

            for call in api_calls:
                name = call["function"]["name"]
                try:
                    args = json.loads(call["function"]["arguments"] or "{}")
                    if not isinstance(args, dict):
                        args = {"value": args}
                except json.JSONDecodeError:
                    args = {}
                    result = ("Invalid JSON arguments from model: "
                              f"{call['function']['arguments'][:300]}. "
                              "Emit valid JSON and retry.")
                    self.session.add_tool_result(call["id"], name, result)
                    continue
                if self.ui:
                    self.ui.tool_call(name, tool_summary(name, args))
                try:
                    result, meta = self.runner.execute(name, args)
                except ToolError as exc:
                    result, meta = str(exc), {}
                if self.ui:
                    self.ui.tool_result(name, result, meta)
                self.session.add_tool_result(call["id"], name, result)
        else:
            note = (f"[Stopped: hit the {self.config.max_turns}-step limit for this "
                    "task. The work so far is saved in this session — say "
                    "'continue' to keep going.]")
            if self.ui:
                self.ui.warn(note)
            final_text = (final_text + "\n" + note).strip() if final_text else note
            self.session.add_assistant(note)

        # Auto-compact if the conversation is getting heavy.
        if self.session.tokens_estimate() > 60_000:
            self.compact(quiet=True)
        return final_text

    # -- helpers -----------------------------------------------------------------------
    @staticmethod
    def _parse_fallback(text: str):
        calls = []
        for m in _FALLBACK_RE.finditer(text):
            try:
                spec = json.loads(m.group(1))
            except json.JSONDecodeError:
                continue
            if spec.get("name"):
                calls.append({
                    "id": f"fallback_{len(calls)}",
                    "name": spec["name"],
                    "arguments": json.dumps(spec.get("arguments") or {}),
                })
        cleaned = _FALLBACK_RE.sub("", text).strip() if calls else text
        return calls, cleaned

    def compact(self, quiet: bool = False) -> str:
        def summarise(transcript: str) -> str:
            try:
                return self.provider.complete([
                    {"role": "system", "content":
                     "Summarise this coding conversation so work can continue "
                     "seamlessly. Keep: goals, decisions, files changed, test "
                     "results, open questions. Be terse."},
                    {"role": "user", "content": transcript},
                ]) or "(summary unavailable)"
            except ProviderError:
                return ("(auto-summary failed; earlier context dropped. "
                        "Key facts may be lost — check files/git status.)")

        result = self.session.compact(summarise)
        if not quiet and self.ui:
            self.ui.println(self.ui.dim(result))
        return result

    def undo(self) -> str:
        return self.runner.undo_last_checkpoint()
