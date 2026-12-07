"""The agent loop — the heart of Nova Code.

    user task
      -> model streams text/tool-calls
      -> tools execute (permission-gated, checkpointed)
      -> tool results go back to the model
      -> repeat until the model answers with plain text, or max_turns hits

Extras over a bare loop:
  * ``task`` tool — delegate a self-contained subtask to a sub-agent with
    its own fresh session. Multiple task calls in one step run in parallel.
  * MCP tools (``mcp__server__tool``) from configured MCP servers.
  * Attachments — images (base64 vision parts) and text files ride along
    with the user message.
  * Cancellation event — the TUI (or any embedding UI) can stop a turn.
  * Fallback text protocol for small local models that emit
    ```nova-tool {..}``` blocks instead of API tool calls.
"""

from __future__ import annotations

import base64
import concurrent.futures
import json
import mimetypes
import re
import threading
from pathlib import Path

from nova.config import Config
from nova.mcp import MCPManager
from nova.permissions import PermissionManager
from nova.prompt import build_system_prompt
from nova.providers import Provider, ProviderError
from nova.session import Session
from nova.tools import TOOL_DEFS, ToolError, ToolRunner, tool_summary

_FALLBACK_RE = re.compile(r"```nova-tool\s*(\{.*?\})\s*```", re.S)

IMAGE_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp",
}
MAX_ATTACH_BYTES = 10 * 1024 * 1024
MAX_ATTACH_TEXT_CHARS = 12_000

TASK_TOOL_DEF = {
    "type": "function",
    "function": {
        "name": "task",
        "description": (
            "Delegate a self-contained subtask to a sub-agent that works "
            "independently in the same workspace and returns a summary. "
            "Use for parallel exploration or to keep the main context clean. "
            "The 'type' selects a specialized agent preset: explorer "
            "(read-only deep research), implementer (full-power changes, "
            "default), or reviewer (read-only code review). Multiple task "
            "calls run in parallel."),
        "parameters": {
            "type": "object",
            "properties": {
                "description": {"type": "string",
                                "description": "Short label, e.g. 'audit auth module'"},
                "prompt": {"type": "string",
                           "description": "Complete instructions for the sub-agent"},
                "type": {"type": "string",
                         "enum": ["explorer", "implementer", "reviewer"],
                         "description": "Agent preset (default: implementer)"},
                "readonly": {"type": "boolean",
                             "description": "Deprecated: use type='explorer' for read-only"},
            },
            "required": ["prompt"],
        },
    },
}

SKILL_TOOL_DEF = {
    "type": "function",
    "function": {
        "name": "skill",
        "description": (
            "Activate a skill by name. Skills are reusable instruction "
            "bundles (see the available skills list in your system prompt). "
            "When a task matches a skill's description, call this tool to "
            "load its detailed instructions, then follow them. Only call "
            "when relevant."),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string",
                         "description": "Skill name from the catalog"},
            },
            "required": ["name"],
        },
    },
}


class AgentCancelled(Exception):
    pass


def build_attachment_parts(paths: list[Path]) -> list[dict]:
    """Turn files into OpenAI content parts for the user message.

    Images become base64 ``image_url`` parts (vision models); text files are
    inlined as labelled text; anything else becomes a short note. Pure —
    unit-tested directly.
    """
    parts: list[dict] = []
    for p in paths:
        p = Path(p)
        suffix = p.suffix.lower()
        try:
            size = p.stat().st_size
        except OSError:
            parts.append({"type": "text", "text": f"[attached file missing: {p.name}]"})
            continue
        if size > MAX_ATTACH_BYTES:
            parts.append({"type": "text",
                          "text": f"[attachment skipped: {p.name} is {size//1024}KB, "
                                  f"over the {MAX_ATTACH_BYTES//1024//1024}MB limit]"})
            continue
        if suffix in IMAGE_MIME:
            data = base64.b64encode(p.read_bytes()).decode()
            parts.append({"type": "image_url", "image_url": {
                "url": f"data:{IMAGE_MIME[suffix]};base64,{data}"}})
            parts.append({"type": "text", "text": f"[image attached: {p.name}]"})
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            parts.append({"type": "text",
                          "text": f"[attached binary file: {p.name} ({mime}, {size} bytes) "
                                  "— content not inlined; use read_file/bash if needed]"})
            continue
        if len(text) > MAX_ATTACH_TEXT_CHARS:
            text = text[:MAX_ATTACH_TEXT_CHARS] + "\n…[truncated]"
        parts.append({"type": "text",
                      "text": f"[attached file: {p.name}]\n{text}"})
    return parts


class _SubagentUI:
    """UI proxy for a sub-agent: streams are buffered (parallel sub-agents
    must not interleave token soup), tool calls still show live, and the
    final text prints as one tidy block at the end."""

    def __init__(self, parent):
        self.parent = parent
        self._buf: list[str] = []

    # agent-facing surface
    def start_spinner(self, label="thinking"):
        pass

    def stop_spinner(self):
        pass

    def begin_text(self):
        self._buf = []

    def text_delta(self, delta):
        self._buf.append(delta)

    def end_text(self, final_text):
        text = (final_text or "".join(self._buf)).strip()
        if text and self.parent is not None:
            self.parent.println(self.parent.dim(f"  ↳ sub-agent: {text[:600]}"))

    def tool_call(self, name, args_summary):
        if self.parent is not None:
            self.parent.tool_call(name, args_summary)

    def tool_result(self, name, result, meta):
        if self.parent is not None:
            self.parent.tool_result(name, result, meta)

    def confirm(self, tool, summary):
        return self.parent.confirm(tool, summary) if self.parent else False

    def println(self, text="", **kw):
        if self.parent is not None:
            self.parent.println(text, **kw)

    def warn(self, text):
        if self.parent is not None:
            self.parent.warn(text)

    def error(self, text):
        if self.parent is not None:
            self.parent.error(text)

    def success(self, text):
        if self.parent is not None:
            self.parent.success(text)

    def dim(self, t):
        return self.parent.dim(t) if self.parent else t


class Agent:
    def __init__(self, config: Config, ui=None, provider: Provider | None = None,
                 confirmer=None, *, _is_subagent: bool = False,
                 _confirm_lock: threading.Lock | None = None,
                 _mcp_manager: MCPManager | None = None,
                 subagent_factory=None, connect_mcp: bool = True,
                 _agent_type=None):
        self.config = config
        self.ui = ui
        self.is_subagent = _is_subagent
        self.agent_type = _agent_type
        self.provider = provider or Provider(config)
        self._confirm_lock = _confirm_lock or threading.Lock()
        self.cancel_event = threading.Event()
        self.pending_attachments: list[Path] = []
        self._file_lock_guard = threading.Lock()

        self.permissions = PermissionManager(
            mode=config.mode,
            confirmer=confirmer if confirmer is not None
            else (ui.confirm if ui else None),
            lock=self._confirm_lock,
            allowed_tools=set(config.allowed_tools),
            denied_tools=set(config.denied_tools))

        # Hooks: automation on tool/session events (Claude Code style).
        from nova.hooks import HookRunner
        self.hooks = HookRunner(
            config.workspace,
            on_note=lambda text: (self.ui and self.ui.println(
                self.ui.dim(text))) if self.ui else None)

        # MCP: sub-agents share the parent's manager (one connection each).
        if _mcp_manager is not None:
            self.mcp = _mcp_manager
        else:
            def _warn(msg):
                if self.ui:
                    self.ui.warn(msg)
            self.mcp = MCPManager.from_workspace(config.workspace, on_warn=_warn)
            if connect_mcp and self.mcp.configs:
                self.mcp.connect_all()
        if self.mcp.readonly_tools:
            self.permissions.readonly_dynamic = set(self.mcp.readonly_tools)

        self.runner = ToolRunner(
            config.workspace, self.permissions,
            bash_timeout=config.bash_timeout,
            allow_outside=config.allow_outside_workspace,
            mcp_manager=self.mcp if self.mcp.connected else None)
        self.session = Session(
            config.workspace,
            build_system_prompt(config.workspace, config.mode,
                              config.output_style))
        # Skills: discover + inject catalog into the system prompt.
        from nova.skills import SkillCatalog
        self.skills = SkillCatalog()
        self.skills.discover(config.workspace)
        self._refresh_skills_prompt()
        # Custom slash commands: discover + inject catalog.
        from nova.commands import load_commands
        self.custom_commands = load_commands(config.workspace)
        # Model routing: pick model per task.
        from nova.routing import RoutingConfig
        self.router = RoutingConfig.from_config(config)
        self._route_info = ""
        # Task queue: multiple tasks run in sequence, context carries over.
        self.task_queue: list[str] = []
        # Plugins: load custom tools from user + project dirs.
        from nova.plugins import ToolContext, load_plugins
        self.plugins = load_plugins(config.workspace)
        self._plugin_ctx = ToolContext(
            workspace=config.workspace, permissions=self.permissions,
            config=config)
        # v6: auto-verification, context compression, injection guard, checkpoints
        from nova.autoverify import verify_after_changes
        from nova.compress import compress_messages, estimate_tokens
        from nova.guard import sanitize_tool_output, should_wrap
        from nova.checkpoint import create_checkpoint, has_uncommitted_changes
        self._autoverify = verify_after_changes
        self._compress_messages = compress_messages
        self._estimate_tokens = estimate_tokens
        self._sanitize = sanitize_tool_output
        self._should_wrap = should_wrap
        self._create_checkpoint = create_checkpoint
        self._has_changes = has_uncommitted_changes
        self.last_verification = None
        self._track_changed_files: set[str] = set()
        self.subagent_factory = subagent_factory or (
            None if _is_subagent else self._default_subagent)
        self.tools = self._build_tools()

    # -- tool surface ------------------------------------------------------------
    def _build_tools(self) -> list[dict]:
        tools = list(TOOL_DEFS)
        if not self.is_subagent:
            tools.append(TASK_TOOL_DEF)
            tools.append(SKILL_TOOL_DEF)
        if self.mcp.connected:
            tools.extend(self.mcp.tool_defs())
        # plugin tools (custom user tools)
        for plugin in self.plugins:
            tools.append(plugin.schema())
        return tools

    def _refresh_skills_prompt(self):
        """Append the skills catalog to the system prompt (first message)."""
        catalog = self.skills.catalog_text()
        if self.session.messages and self.session.messages[0]["role"] == "system":
            base = self.session.messages[0]["content"]
            if ("Available skills" not in base
                    and "(no skills installed" not in base):
                self.session.messages[0]["content"] = base + "\n\n" + catalog

    def refresh_tools(self):
        self.tools = self._build_tools()

    # -- context ---------------------------------------------------------------
    def refresh_system_prompt(self):
        fresh = build_system_prompt(self.config.workspace, self.config.mode,
                                    self.config.output_style)
        if self.session.messages and self.session.messages[0]["role"] == "system":
            self.session.messages[0]["content"] = fresh
        else:
            self.session.messages.insert(0, {"role": "system", "content": fresh})

    def rebuild_provider(self):
        self.provider = Provider(self.config)

    def cancel(self):
        self.cancel_event.set()

    # -- sub-agents -----------------------------------------------------------------
    def _default_subagent(self, prompt: str, description: str = "task",
                          readonly: bool = False, agent_type: str = "") -> str:
        from dataclasses import replace as dc_replace
        from nova.agenttypes import get_agent_type
        atype = get_agent_type(agent_type or ("explorer" if readonly else "implementer"))
        child_mode = atype.mode if atype.mode != "auto" else (
            "plan" if self.config.mode == "plan" else self.config.mode)
        child_cfg = dc_replace(self.config, mode=child_mode)
        child_ui = _SubagentUI(self.ui) if self.ui else None
        child = Agent(
            child_cfg, ui=child_ui, provider=self.provider,
            confirmer=self.permissions.confirmer,
            _is_subagent=True, _confirm_lock=self._confirm_lock,
            _mcp_manager=self.mcp, _agent_type=atype)
        child.permissions._always = set(self.permissions._always)
        # Restrict the child's toolset to the agent type's allow-list.
        if atype.tools != ["*"]:
            allowed = set(atype.tools)
            child.tools = [t for t in child.tools
                           if t["function"]["name"] in allowed]
        if self.ui:
            self.ui.println(self.ui.dim(f"  ↳ sub-agent [{description}] "
                                        f"({atype.name}) started"))
        instruction = (
            f"You are a {atype.name.upper()} sub-agent delegated one subtask: "
            f"{description}\n\n"
            f"{prompt}\n\n"
            "Work autonomously, verify with tools/tests where relevant, and "
            "finish with a concise summary: what you found/changed, evidence "
            "(test output, files), and anything the main agent should know. "
            "Your summary is all the main agent will see of your work.\n\n"
            + atype.system_suffix)
        try:
            final = child.run_turn(instruction)
        except ProviderError as exc:
            return f"sub-agent failed with provider error: {exc}"
        except AgentCancelled:
            return "sub-agent was cancelled"
        if self.ui:
            self.ui.println(self.ui.dim(f"  ↳ sub-agent [{description}] done"))
        return final or "(sub-agent returned no summary)"

    # -- one user turn ------------------------------------------------------------
    def route(self, task_text: str):
        """Pick (model, provider) for this task via routing rules.
        If the routed model differs from the current one, rebuild the
        provider so the change takes effect for this turn."""
        if not self.router.rules:
            return
        model, prov = self.router.route(task_text)
        if not model:
            return
        self._route_info = f" (routed → {model}" + (f"/{prov}" if prov else "") + ")"
        if (model != self.config.effective_model()
                or (prov and prov != self.config.provider)):
            try:
                from dataclasses import replace as dc_replace
                new_cfg = dc_replace(self.config, model=model,
                                     provider=prov or self.config.provider)
                self.provider = Provider(new_cfg)
                if self.ui:
                    self.ui.println(self.ui.dim(
                        f"  ⚙ routed task to {model} ({prov})"))
            except Exception:
                # routing failure must never break the turn
                self._route_info = ""

    # -- task queue -----------------------------------------------------------------
    def queue_add(self, task: str) -> str:
        """Add a task to the queue to run after the current one."""
        task = (task or "").strip()
        if not task:
            return "nothing to queue (empty task)"
        self.task_queue.append(task)
        return f"queued ({len(self.task_queue)} pending): {task[:80]}"

    def queue_list(self) -> str:
        if not self.task_queue:
            return "(queue is empty)"
        lines = [f"{i+1}. {t}" for i, t in enumerate(self.task_queue)]
        return "\n".join(lines)

    def queue_clear(self) -> str:
        n = len(self.task_queue)
        self.task_queue = []
        return f"cleared {n} queued task(s)"

    def queue_run_next(self) -> str | None:
        """Pop and run the next queued task. Returns final text or None."""
        if not self.task_queue:
            return None
        task = self.task_queue.pop(0)
        return self.run_turn(task)

    def run_turn(self, user_text: str) -> str:
        """Run one task to completion. Returns the model's final text."""
        self.cancel_event.clear()
        self.route(user_text)
        self.refresh_system_prompt()
        # v6 context compression: if history is long, summarize older turns
        if hasattr(self, "_compress_messages"):
            msgs = self.session.messages
            if len(msgs) > 40:
                msgs, report = self._compress_messages(msgs)
                if report.was_compressed:
                    if self.ui:
                        self.ui.println(self.ui.dim(
                            f"  ↳ context compressed: {report.summarized_count} "
                            f"messages summarized ({report.messages_before}→"
                            f"{report.messages_after})"))
        if self.pending_attachments:
            parts = [{"type": "text", "text": user_text}]
            parts.extend(build_attachment_parts(self.pending_attachments))
            self.pending_attachments = []
            self.session.add_user(parts)
        else:
            self.session.add_user(user_text)
        final_text = ""

        for turn in range(1, self.config.max_turns + 1):
            if self.cancel_event.is_set():
                raise AgentCancelled("cancelled")
            if self.ui:
                self.ui.start_spinner(f"thinking (step {turn})")
            text_parts: list[str] = []
            tool_calls: list[dict] = []
            try:
                for event in self.provider.stream_chat(
                        self.session.messages, tools=self.tools):
                    if self.cancel_event.is_set():
                        raise AgentCancelled("cancelled")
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

            if not tool_calls:
                tool_calls, text = self._parse_fallback(text)

            if self.ui:
                self.ui.end_text(text)

            if not tool_calls:
                self.session.add_assistant(text)
                final_text = text.strip()
                # v6 auto-verification: if code was changed, run tests and feed back
                if self._track_changed_files and self.config.auto_verify:
                    if self.ui:
                        self.ui.println(self.ui.dim(
                            "  ↳ auto-verify: running tests on changed files..."))
                    vresult = self._autoverify(
                        self.config.workspace,
                        changed_files=sorted(self._track_changed_files))
                    self.last_verification = vresult
                    # Only append to final text when tests actually ran.
                    # "No tests found" is not a failure — skip silently.
                    if vresult.ran:
                        final_text += f"\n\n{vresult.summary()}"
                        if not vresult.passed:
                            final_text += ("\n[Verification failed — continue "
                                           "fixing the issues, then re-verify.]")
                self._track_changed_files.clear()
                break

            api_calls = [{
                "id": c.get("id") or f"call_{i}",
                "type": "function",
                "function": {
                    "name": c.get("name", ""),
                    "arguments": c.get("arguments") or "{}",
                },
            } for i, c in enumerate(tool_calls)]
            self.session.add_assistant(text, api_calls)

            results = self._execute_calls(api_calls)
            for call, (result, _meta) in zip(api_calls, results):
                self.session.add_tool_result(
                    call["id"], call["function"]["name"], result)
        else:
            note = (f"[Stopped: hit the {self.config.max_turns}-step limit for this "
                    "task. The work so far is saved in this session — say "
                    "'continue' to keep going.]")
            if self.ui:
                self.ui.warn(note)
            final_text = (final_text + "\n" + note).strip() if final_text else note
            self.session.add_assistant(note)

        if self.session.tokens_estimate() > 60_000:
            self.compact(quiet=True)
        return final_text

    # -- tool execution (parallel for independent calls + sub-agent tasks) --------
    def _execute_calls(self, api_calls: list[dict]) -> list[tuple[str, dict]]:
        results: list[tuple[str, dict] | None] = [None] * len(api_calls)
        # A per-file lock keeps parallel writes to the same file safe.
        write_locks: dict[str, threading.Lock] = {}

        def _file_lock(name: str, args: dict) -> threading.Lock | None:
            wtools = {"write_file", "edit_file", "apply_patch", "edit_notebook"}
            if name not in wtools:
                return None
            path = args.get("path")
            if not path:
                return None
            key = str(self.config.workspace) + "|" + str(path)
            with self._file_lock_guard:
                if key not in write_locks:
                    write_locks[key] = threading.Lock()
                return write_locks[key]

        def run_one(i):
            call = api_calls[i]
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            lock = _file_lock(name, args)
            if lock is not None:
                with lock:
                    results[i] = self._execute_call(call)
            else:
                results[i] = self._execute_call(call)

        # All calls run concurrently (sub-agents, reads, shell, net).
        # The permission confirmer is serialised by its own shared lock, so
        # parallel prompts never collide; same-file writes serialize above.
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(8, max(1, len(api_calls)))) as pool:
            list(pool.map(run_one, range(len(api_calls))))
        return results  # type: ignore[return-value]

    def _execute_call(self, call: dict) -> tuple[str, dict]:
        name = call["function"]["name"]
        raw_args = call["function"]["arguments"]
        try:
            args = json.loads(raw_args or "{}")
            if not isinstance(args, dict):
                args = {"value": args}
        except json.JSONDecodeError:
            return (f"Invalid JSON arguments from model: {raw_args[:300]}. "
                    "Emit valid JSON and retry."), {}

        summary = tool_summary(name, args)
        if self.ui:
            self.ui.tool_call(name, summary)

        # PreToolUse hooks can block the call before anything runs.
        if hasattr(self, "hooks"):
            _file_arg = str(args.get("path") or args.get("command") or "")
            pre = self.hooks.fire("PreToolUse", tool=name, summary=summary,
                                  file=_file_arg)
            if pre.blocked:
                return (f"Blocked by a PreToolUse hook: {pre.block_reason}. "
                        "Do not retry; explain to the user."), {}

        if name == "skill":
            if self.is_subagent or not hasattr(self, "skills"):
                return ("Skills are not available in this context."), {}
            skill = self.skills.get(args.get("name", ""))
            if skill is None:
                avail = ", ".join(sorted(self.skills.skills)) or "(none)"
                return (f"unknown skill {args.get('name')!r}. "
                        f"Available: {avail}"), {}
            # Inject the skill body as a system message for this turn.
            self.session.messages.append({
                "role": "system",
                "content": f"[Active skill: {skill.name}]\n\n{skill.body}",
            })
            return (f"Skill '{skill.name}' activated. Its instructions are now "
                    "in your context — follow them for this task."), {}

        if name == "task":
            if not self.subagent_factory:
                return ("Sub-agents are not available inside a sub-agent "
                        "(no nested delegation). Do the work directly."), {}
            if not self.permissions.check(name, summary):
                return ("Permission denied for sub-agent delegation. "
                        "Do the task directly instead."), {}
            try:
                agent_type = str(args.get("type") or "")
                import inspect as _inspect
                sig = _inspect.signature(self.subagent_factory)
                if len(sig.parameters) >= 4:
                    result = self.subagent_factory(
                        str(args.get("prompt") or ""),
                        str(args.get("description") or "task"),
                        bool(args.get("readonly")), agent_type)
                else:
                    result = self.subagent_factory(
                        str(args.get("prompt") or ""),
                        str(args.get("description") or "task"),
                        bool(args.get("readonly")))
            except Exception as exc:  # a sub-agent must never crash the parent
                result = f"sub-agent crashed: {exc}"
            if self.ui:
                self.ui.tool_result(name, result, {})
            return result, {}

        # Plugin tool dispatch (custom user tools).
        plugin = next((p for p in self.plugins if p.name == name), None)
        if plugin is not None:
            result = plugin.call(args, self._plugin_ctx)
            meta = {}
            if self.ui:
                self.ui.tool_result(name, result, meta)
            return result, meta

        try:
            result, meta = self.runner.execute(name, args)
        except ToolError as exc:
            result, meta = str(exc), {}
        except Exception as exc:  # MCP errors etc. — feed back, don't crash
            result, meta = f"tool '{name}' failed: {exc}", {}
        # v6: track changed files for auto-verification
        if name in ("write_file", "edit_file", "apply_patch"):
            fp = str(args.get("path") or args.get("file") or "")
            if fp:
                self._track_changed_files.add(fp)
        # v6: auto-checkpoint before destructive ops if changes exist
        if name in ("bash", "bash_run") and self.config.auto_checkpoint:
            if self._has_changes(self.config.workspace):
                cp = self._create_checkpoint(
                    self.config.workspace,
                    message=f"nova:pre-{name} checkpoint")
                if cp.created and self.ui:
                    self.ui.println(self.ui.dim(
                        f"  ↳ checkpoint created: {cp.summary()}"))
        # v6 injection guard: wrap external content (fetch_url, web_search, etc.)
        if self._should_wrap(name) and isinstance(result, str) and result:
            guarded = self._sanitize(name, result)
            if guarded.flagged:
                flag_note = (f"[⚠️ Injection patterns detected in {name} output: "
                             f"{', '.join(guarded.matches[:3])}]")
                result = flag_note + "\n" + guarded.content
            else:
                result = guarded.content
            meta = {**meta, "guarded": True, "flagged": guarded.flagged}
        if self.ui:
            self.ui.tool_result(name, result, meta)
        # PostToolUse hooks run after the call; their notes are visible to us.
        if hasattr(self, "hooks"):
            _file_arg = str(args.get("path") or args.get("command") or "")
            self.hooks.fire("PostToolUse", tool=name, summary=summary,
                            file=_file_arg, result=result)
        return result, meta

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
