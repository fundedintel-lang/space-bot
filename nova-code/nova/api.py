"""Headless API — drive Nova Code as a library, no terminal needed.

Use this to embed the agent in your own scripts, CI, or servers:

    from nova.api import Nova

    agent = Nova(workspace="/path/to/project", mode="auto")
    result = agent.run("fix the failing tests, then run them again")
    print(result)

    # stream events as they happen (optional):
    for event in agent.stream("refactor the parser"):
        if event["type"] == "text":
            print(event["text"], end="", flush=True)

It returns the same final text the REPL would, plus exposes the agent's
session, tools, and checkpoint/undo state for programmatic control.
"""

from __future__ import annotations

from pathlib import Path

from nova.agent import Agent
from nova.config import Config, load_config
from nova.tools import TOOL_DEFS


class Nova:
    """Convenience wrapper around :class:`Agent` for programmatic use."""

    def __init__(self, workspace: str | Path = ".", provider: str | None = None,
                 model: str | None = None, mode: str = "auto",
                 max_turns: int | None = None, confirm=None,
                 mcp_configs: dict | None = None, connect_mcp: bool = True):
        cfg = Config(workspace=Path(workspace), provider=provider or "ollama",
                     model=model or None, mode=mode)
        if max_turns:
            cfg.max_turns = max_turns
        # Headless default: confirm callback denies unless provided, so
        # use auto mode semantics safely. Callers can pass confirm=lambda..True
        self.agent = Agent(cfg, ui=None, confirmer=confirm,
                           connect_mcp=connect_mcp)

    @classmethod
    def from_config(cls, config_path: str | Path | None = None, **kw):
        cfg = load_config()
        agent = cls(workspace=cfg.workspace, provider=cfg.provider,
                    model=cfg.effective_model(), mode=cfg.mode,
                    max_turns=cfg.max_turns, **kw)
        return agent

    def run(self, task: str, attachments: list[str | Path] | None = None) -> str:
        """Run one task to completion. Returns the final assistant text."""
        if attachments:
            self.agent.pending_attachments = [
                Path(a) if str(a).startswith("/")
                else Path(self.agent.config.workspace) / a for a in attachments]
        return self.agent.run_turn(task)

    def stream(self, task: str):
        """Run a task, yielding {'type': 'text'|'tool_call'|'done', ...} events."""
        # Minimal streaming: run in the agent and mirror via a lightweight UI.
        from nova.ui import UI
        events = []

        class _CollectUI(UI):
            def begin_text(self):
                events.append({"type": "text_begin"})

            def text_delta(self, delta):
                events.append({"type": "text", "text": delta})

            def end_text(self, final_text):
                events.append({"type": "text_end", "final": final_text})

            def tool_call(self, name, summary):
                events.append({"type": "tool_call", "name": name,
                               "summary": summary})

            def tool_result(self, name, result, meta):
                events.append({"type": "tool_result", "name": name,
                               "result": result})

        self.agent.ui = _CollectUI(color=False)
        final = self.agent.run_turn(task)
        self.agent.ui = None
        for e in events:
            yield e
        yield {"type": "done", "final": final}

    # -- programmatic access -----------------------------------------------------
    @property
    def session(self):
        return self.agent.session

    @property
    def tools(self) -> list[dict]:
        return list(TOOL_DEFS) + [
            t for t in self.agent.tools
            if t["function"]["name"] not in {t["function"]["name"] for t in TOOL_DEFS}]

    def undo(self) -> str:
        return self.agent.undo()

    def rewind(self, name: str | None = None) -> str:
        return self.agent.runner.restore_checkpoint(name)

    def skills(self) -> dict[str, dict]:
        out = {}
        for name, s in self.agent.skills.skills.items():
            out[name] = {"description": s.description, "path": str(s.path)}
        return out

    def close(self):
        self.agent.mcp.close_all()
