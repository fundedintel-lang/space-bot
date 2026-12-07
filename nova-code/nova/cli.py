"""Nova Code CLI.

Usage:
    nova                                  interactive REPL in the current folder
    nova "fix the failing tests"          one-shot task
    nova -p "add a /health endpoint"      one-shot (print mode)
    nova --provider openrouter --model <free-model>
    nova --mode plan "audit this codebase"   read-only exploration
    nova doctor                           check provider/config/connectivity
    nova models                           list models your provider offers
    nova init                             scaffold AGENT.md + .nova.toml

Slash commands inside the REPL: /help /model /provider /mode /clear
/compact /cost /tools /init /undo /context /save /sessions /doctor /exit
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from nova import __version__
from nova.agent import Agent, AgentCancelled
from nova.config import MODES, PRESETS, Config, load_config, save_user_config
from nova.permissions import PermissionManager
from nova.providers import Provider, ProviderError
from nova.session import estimate_tokens
from nova.tools import TOOL_DEFS
from nova.ui import UI
from nova.voice import VoiceError, record_and_transcribe

HELP_TEXT = """\
Commands:
  /help                 this list
  /model [name]         show or switch model (e.g. /model qwen2.5-coder:32b)
  /provider [name]      show or switch provider (ollama, openrouter, groq, gemini, ...)
  /mode [name]          permission mode: ask | auto | plan | bypass
  /tools                list available tools
  /context              token estimate + session info
  /cost                 token usage this session
  /compact              summarise & shrink conversation history
  /clear                clear conversation history
  /save [name]          save session to .nova/sessions/
  /sessions             list saved sessions
  /resume <name>        load a saved session ('latest' works too)
  /undo                 restore files from the last checkpoint
  /rewind [n]           list checkpoints, or restore checkpoint n (discards newer)
  /attach [path]        attach a file/image to your next task ('clear' detaches all)
  /voice [seconds]      record audio, transcribe it, run it as a task
  /mcp                  MCP servers: status + tools (connects if needed)
  /skills               list installed skills (SKILL.md bundles)
  /init                 create AGENT.md + .nova.toml in this project
  /doctor               check provider connectivity & config
  /exit, /quit          leave (Ctrl-D also works)

Modes:  plan = read-only · ask = confirm writes & shell · auto = edits OK,
shell asks · bypass = everything pre-approved.
Anything else you type is a task for the agent.
"""


# ---------------------------------------------------------------------------
# small subcommands
# ---------------------------------------------------------------------------

def cmd_doctor(config: Config, ui: UI) -> int:
    ok_all = True

    def line(ok: bool, label: str, detail: str = ""):
        nonlocal ok_all
        ok_all = ok_all and ok
        mark = ui.green("✓") if ok else ui.red("✗")
        ui.println(f"  {mark} {label}" + (f"  {ui.dim(detail)}" if detail else ""))

    ui.println(ui.bold("Nova Code doctor"))
    line(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]}", "needs 3.11+")
    line(shutil.which("git") is not None, "git on PATH",
         "" if shutil.which("git") else "optional, but tools git_status/git_diff need it")
    line(config.workspace.exists() and config.workspace.is_dir(),
         f"workspace {config.workspace}")
    line(True, f"provider={config.provider} model={config.effective_model()} mode={config.mode}",
         config.preset.note)
    for problem in config.validate():
        line(False, problem)
    if not config.validate():
        ok, msg = Provider(config).health_check()
        for part in str(msg).splitlines():
            line(ok, part if part is msg.splitlines()[0] else "", "" if part is msg.splitlines()[0] else part)
        if not ok:
            ui.println(ui.dim("  tip: `nova models` lists what the provider offers; "
                              "/provider and /model switch mid-session."))
    ui.println("")
    ui.println(ui.green("All good — happy coding.") if ok_all
               else ui.yellow("Some checks failed — fix the ✗ items above and re-run `nova doctor`."))
    return 0 if ok_all else 1


def cmd_models(config: Config, ui: UI) -> int:
    ui.println(ui.bold(f"Models from {config.provider} ({config.effective_base_url()})"))
    try:
        models = Provider(config).list_models()
    except ProviderError as exc:
        ui.error(str(exc))
        return 1
    if not models:
        ui.warn("provider returned no models")
        return 1
    current = config.effective_model()
    for m in models:
        suffix = ui.green("  ← current") if m == current else ""
        ui.println(f"  {m}{suffix}")
    ui.println(ui.dim(f"\nSwitch anytime: /model <name>  ·  persist: /model <name> saves to config"))
    return 0


AGENT_MD_TEMPLATE = """\
# Project instructions for Nova Code

<!-- Tell the agent what matters in THIS project. Examples: -->

## Stack
- <language / framework / runtime>

## Commands
- Test: `<your test command>`
- Build: `<your build command>`
- Lint: `<your lint command>`

## Rules
- <conventions the agent must follow, e.g. "never edit generated/">
- <things to be careful about>
"""

NOVA_TOML_TEMPLATE = """\
# Nova Code project config (overrides ~/.config/nova/config.toml)
# provider = "ollama"          # ollama | openrouter | groq | gemini | lmstudio | ...
# model = "qwen2.5-coder:7b"
# mode = "ask"                 # ask | auto | plan | bypass
# max_turns = 40
"""


def cmd_init(workspace: Path, ui: UI) -> int:
    created = []
    for name, content in (("AGENT.md", AGENT_MD_TEMPLATE), (".nova.toml", NOVA_TOML_TEMPLATE)):
        target = workspace / name
        if target.exists():
            ui.println(ui.dim(f"  exists, skipped: {name}"))
        else:
            target.write_text(content, encoding="utf-8")
            created.append(name)
            ui.success(f"created {name}")
    if created:
        ui.println(ui.dim("Edit AGENT.md to teach Nova your stack, test commands and rules."))
    return 0


# ---------------------------------------------------------------------------
# REPL slash commands
# ---------------------------------------------------------------------------

def handle_command(agent: Agent, ui: UI, raw: str) -> bool:
    """Returns True if the REPL should exit."""
    parts = raw.split()
    cmd, args = parts[0].lower(), parts[1:]
    cfg = agent.config

    if cmd in ("/exit", "/quit"):
        return True
    if cmd == "/help":
        ui.println(HELP_TEXT)
    elif cmd == "/model":
        if args:
            cfg.model = args[0]
            agent.rebuild_provider()
            ui.success(f"model → {cfg.model} (provider {cfg.provider})")
            ui.println(ui.dim("  /model saves nothing; restart-safe: edit config or re-run with --model"))
        else:
            ui.println(f"model: {cfg.effective_model()}  (provider: {cfg.provider})")
    elif cmd == "/provider":
        if args:
            name = args[0].lower()
            if name not in PRESETS:
                ui.error(f"unknown provider '{name}'. Known: {', '.join(sorted(PRESETS))}")
            else:
                cfg.provider = name
                cfg.model = ""  # fall back to that preset's default model
                agent.rebuild_provider()
                ui.success(f"provider → {name}, model → {cfg.effective_model()}")
                if cfg.preset.needs_key and not cfg.effective_api_key():
                    ui.warn(f"no API key found — set {' or '.join(cfg.preset.api_key_env)}")
        else:
            ui.println("providers: " + ", ".join(sorted(PRESETS)))
            ui.println(f"current: {cfg.provider} · {cfg.effective_base_url()} · {cfg.preset.note}")
    elif cmd == "/mode":
        if args and args[0] in MODES:
            cfg.mode = args[0]
            agent.permissions.mode = args[0]
            agent.refresh_system_prompt()
            ui.success(f"mode → {cfg.mode}")
        else:
            ui.println(f"mode: {cfg.mode}  (available: {', '.join(MODES)})")
    elif cmd == "/tools":
        for t in TOOL_DEFS:
            fn = t["function"]
            ui.println(f"  {ui.cyan('●')} {ui.bold(fn['name'])}  {ui.dim(fn['description'][:90])}")
    elif cmd == "/context":
        ui.println(f"  messages: {len(agent.session.messages)} · "
                   f"est. tokens: ~{agent.session.tokens_estimate()} · "
                   f"turns: {agent.session.turns}")
    elif cmd == "/cost":
        u = agent.session.total_usage
        price = "$0.00 (local/free)" if cfg.provider in ("ollama", "lmstudio", "llamacpp") \
            else "see your provider billing"
        ui.println(f"  prompt {u['prompt_tokens']} · completion {u['completion_tokens']} · "
                   f"total {u['total_tokens']} tokens · cost: {price}")
    elif cmd == "/compact":
        ui.println(ui.dim(agent.compact()))
    elif cmd == "/clear":
        agent.session.clear()
        agent.refresh_system_prompt()
        ui.success("conversation cleared")
    elif cmd == "/save":
        path = agent.session.save(args[0] if args else None)
        ui.success(f"session saved → {path}")
    elif cmd == "/sessions":
        saved = agent.session.list_saved()
        ui.println("\n".join(f"  {s}" for s in saved) if saved else "  (no saved sessions)")
    elif cmd == "/resume":
        name = args[0] if args else "latest"
        if agent.session.load(name):
            ui.success(f"session loaded ({name}) — {len(agent.session.messages)} messages")
        else:
            ui.error(f"no saved session '{name}' (try /sessions)")
    elif cmd == "/undo":
        ui.println(agent.undo())
    elif cmd in ("/rewind", "/checkpoints"):
        checkpoints = agent.runner.list_checkpoints()
        if args:
            try:
                ui.println(agent.runner.restore_checkpoint(args[0]))
                agent.refresh_system_prompt()
            except Exception as exc:
                ui.error(str(exc))
        elif not checkpoints:
            ui.println("  (no checkpoints yet — they are created on first write/edit)")
        else:
            ui.println(ui.bold("Checkpoints (oldest → newest):"))
            for i, cp in enumerate(checkpoints, 1):
                files = ", ".join(cp["files"][:4]) or "(no files)"
                ui.println(f"  {i}. {cp['name']} — {files}")
            ui.println(ui.dim("  /rewind <n> restores checkpoint n and discards newer ones"))
    elif cmd == "/attach":
        if not args:
            if agent.pending_attachments:
                ui.println("  attached to next task: "
                           + ", ".join(p.name for p in agent.pending_attachments))
            else:
                ui.println("  (nothing attached — /attach <path> to add a file or image)")
        elif args[0] == "clear":
            agent.pending_attachments = []
            ui.success("attachments cleared")
        else:
            from nova.agent import MAX_ATTACH_BYTES
            target = Path(args[0]).expanduser()
            if not target.is_absolute():
                target = cfg.workspace / target
            if not target.exists() or not target.is_file():
                ui.error(f"no such file: {args[0]}")
            elif target.stat().st_size > MAX_ATTACH_BYTES:
                ui.error(f"{target.name} is {target.stat().st_size // 1024 // 1024}MB — "
                         f"over the {MAX_ATTACH_BYTES // 1024 // 1024}MB attach limit")
            else:
                agent.pending_attachments.append(target.resolve())
                ui.success(f"attached {target.name} — it rides along with your next task")
    elif cmd == "/voice":
        secs = 8
        if args and args[0].isdigit():
            secs = max(1, min(int(args[0]), 120))
        ui.println(ui.dim(f"🎙 recording {secs}s — speak now…"))
        try:
            text = record_and_transcribe(agent.provider, secs)
        except (VoiceError, ProviderError) as exc:
            ui.error(str(exc))
            return False
        ui.println(f"🎙 {ui.bold(text)}")
        if ui.confirm("voice task", "run this as your task?"):
            agent.run_turn(text)
    elif cmd == "/mcp":
        if agent.mcp.configs and not agent.mcp.connected:
            ui.println(ui.dim("connecting MCP servers…"))
            agent.mcp.connect_all()
            agent.refresh_tools()
            agent.permissions.readonly_dynamic = set(agent.mcp.readonly_tools)
            if agent.mcp.connected:
                agent.runner.mcp_manager = agent.mcp
        for line in agent.mcp.status_lines():
            ui.println(f"  {line}")
        if agent.mcp.connected:
            ui.println(ui.dim("  tools are live as mcp__<server>__<tool> — "
                              "try: /tools"))
    elif cmd == "/skills":
        if not agent.skills.skills:
            ui.println("  (no skills installed)")
            ui.println(ui.dim("  put folders with SKILL.md in ~/.config/nova/skills/ "
                              "or <project>/.nova/skills/"))
        else:
            ui.println(ui.bold("Skills:"))
            for name, s in sorted(agent.skills.skills.items()):
                ui.println(f"  • {name} — {s.description}")
            ui.println(ui.dim("  the model activates them automatically via the skill tool"))
    elif cmd == "/theme":
        from nova.themes import available
        if args:
            name = args[0]
            if name in available():
                cfg.theme = name
                ui.set_theme(name)
                ui.success(f"theme → {name}")
            else:
                ui.error(f"unknown theme '{name}'. Available: {', '.join(available())}")
        else:
            ui.println(f"  current theme: {cfg.theme}")
            ui.println(ui.dim("  available: " + ", ".join(available())))
    elif cmd == "/style":
        valid = ("default", "concise", "full", "json")
        if args and args[0] in valid:
            cfg.output_style = args[0]
            agent.refresh_system_prompt()
            ui.success(f"output style → {args[0]} (applies to next turn)")
        else:
            ui.println(f"  current style: {cfg.output_style}")
            ui.println(ui.dim("  available: " + ", ".join(valid)))
    elif cmd in ("/queue", "/queue-add"):
        if not args:
            ui.println("  usage: /queue <task>   (add), /queue run (run next), /queue list, /queue clear")
        elif args[0] == "run":
            result = agent.queue_run_next()
            if result is None:
                ui.println("  (queue is empty)")
            else:
                ui.println(result)
        elif args[0] == "list":
            ui.println(agent.queue_list())
        elif args[0] == "clear":
            ui.println(agent.queue_clear())
        else:
            ui.println(agent.queue_add(" ".join(args)))
    elif cmd == "/verify":
        # run the test suite
        from nova.autoverify import verify_after_changes
        result = verify_after_changes(agent.config.workspace)
        ui.println(result.summary())
    elif cmd == "/checkpoint":
        from nova.checkpoint import (create_checkpoint, list_checkpoints,
                                     restore_checkpoint, cleanup_checkpoint)
        sub = args[0] if args else "list"
        if sub == "list":
            ui.println(list_checkpoints(agent.config.workspace))
        elif sub == "run" or sub == "create":
            cp = create_checkpoint(agent.config.workspace)
            ui.println(cp.summary() if cp.created else cp.error)
        elif sub == "restore":
            ref = args[1] if len(args) > 1 else ""
            cp = restore_checkpoint(agent.config.workspace, ref)
            ui.println(cp.summary() if cp.created else cp.error)
        elif sub == "clear" or sub == "drop":
            ref = args[1] if len(args) > 1 else ""
            if ref:
                cp = cleanup_checkpoint(agent.config.workspace, ref)
                ui.println(cp.summary() if cp.created else cp.error)
            else:
                ui.println("usage: /checkpoint clear <ref>")
        else:
            ui.println("usage: /checkpoint [list|run|restore <ref>|clear <ref>]")
    elif cmd == "/tools":
        ui.println(f"  {len(agent.tools)} tools available:")
        for t in agent.tools:
            ui.println(f"    {t['function']['name']}")
    elif cmd == "/status":
        ui.println(f"  workspace: {agent.config.workspace}")
        ui.println(f"  mode: {agent.config.mode}")
        ui.println(f"  model: {agent.config.model}")
        ui.println(f"  provider: {agent.config.provider}")
        ui.println(f"  session messages: {len(agent.session.messages)}")
        ui.println(f"  plugins: {len(agent.plugins)}")
        ui.println(f"  routing: {'enabled' if agent.router and agent.router.rules else 'off'}")
    elif cmd == "/history":
        for i, m in enumerate(agent.session.messages):
            role = m.get("role", "?")
            content = str(m.get("content", ""))[:80]
            ui.println(f"  [{i}] {role}: {content}")
    elif cmd == "/clear":
        agent.session.messages.clear()
        ui.println("  Conversation cleared.")
    elif cmd == "/export":
        import json
        path = agent.config.workspace / f"session_{int(__import__('time').time())}.json"
        path.write_text(json.dumps({
            "messages": agent.session.messages,
            "config": {"model": agent.config.model, "provider": agent.config.provider},
        }, indent=2))
        ui.println(f"  Exported to {path}")
    elif cmd == "/model":
        if args:
            agent.config.model = args[0]
            ui.println(f"  Model set to: {agent.config.model}")
        else:
            ui.println(f"  Current model: {agent.config.model}")
    elif cmd == "/doctor":
        from nova.autoverify import detect_runner
        from nova.checkpoint import is_git_repo
        ui.println("  Environment check:")
        import sys
        ui.println(f"    Python: {sys.version.split()[0]}")
        ui.println(f"    Git: {'✓' if is_git_repo(agent.config.workspace) else '✗'}")
        runner = detect_runner(agent.config.workspace)
        ui.println(f"    Test runner: {runner or 'none detected'}")
        ui.println(f"    Tools: {len(agent.tools)}")
        ui.println(f"    Plugins: {len(agent.plugins)}")
        ui.println(f"    MCP: {'connected' if agent.mcp.connected else 'off'}")
        ui.println(f"    Routing: {'on' if agent.router and agent.router.rules else 'off'}")
    elif cmd == "/knowledge":
        from nova.v7tools import V7Tools
        v7 = V7Tools(agent.config.workspace)
        if args and args[0] == "save":
            if len(args) >= 3:
                result, _ = v7.knowledge_save({"key": args[1], "value": args[2]})
                ui.println(f"  {result}")
            else:
                ui.println("  usage: /knowledge save <key> <value>")
        elif args and args[0] == "search":
            if len(args) >= 2:
                result, _ = v7.knowledge_search({"query": args[1]})
                ui.println(f"  {result}")
            else:
                ui.println("  usage: /knowledge search <query>")
        else:
            ui.println("  usage: /knowledge [save <key> <value> | search <query>]")
    elif cmd == "/sessions":
        from nova.v7tools import V7Tools
        v7 = V7Tools(agent.config.workspace)
        result, _ = v7.session_list({})
        ui.println(f"  {result}")
    elif cmd == "/init":
        cmd_init(cfg.workspace, ui)
        agent.refresh_system_prompt()
    elif cmd == "/doctor":
        cmd_doctor(cfg, ui)
    elif cmd.startswith("/") and cmd[1:].split(" ")[0] in agent.custom_commands:
        # Custom slash command: substitute args and run as a task.
        cname = cmd[1:].split(" ")[0]
        custom = agent.custom_commands[cname]
        task = custom.render(args)
        ui.println(ui.dim(f"/{cname} — {custom.description}"))
        agent.run_turn(task)
    else:
        ui.error(f"unknown command {cmd} — try /help")
    return False


# ---------------------------------------------------------------------------
# chat (REPL + one-shot)
# ---------------------------------------------------------------------------

def build_agent(args, ui: UI, interactive: bool) -> Agent:
    workspace = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    cfg = load_config(workspace)
    if args.provider:
        cfg.provider = args.provider
    if args.model:
        cfg.model = args.model
    if args.base_url:
        cfg.base_url = args.base_url
    if args.mode:
        cfg.mode = args.mode
    if args.max_turns:
        cfg.max_turns = args.max_turns
    if args.yes:
        cfg.mode = "bypass"

    confirmer = None
    if interactive:
        confirmer = ui.confirm
    elif args.yes:
        confirmer = lambda tool, summary: True  # noqa: E731
    # else: no confirmer -> PermissionManager safely denies gated tools in -p mode

    return Agent(cfg, ui=ui, confirmer=confirmer)


def run_task(agent: Agent, ui: UI, task: str) -> int:
    try:
        agent.run_turn(task)
    except AgentCancelled:
        ui.warn("cancelled")
        return 130
    except ProviderError as exc:
        ui.stop_spinner()
        ui.error(str(exc))
        ui.println(ui.dim("  run `nova doctor` to diagnose provider problems"))
        return 1
    except KeyboardInterrupt:
        ui.warn("cancelled")
        return 130
    return 0


def chat(args) -> int:
    interactive_tty = sys.stdin.isatty() and sys.stdout.isatty()
    task = args.task_text or args.print_task
    if not task and not sys.stdin.isatty():
        piped = sys.stdin.read().strip()
        if piped:
            task = piped

    use_tui = getattr(args, "tui", False) and not task
    tui_adapter = None
    ui = UI(color=not args.no_color, stream=interactive_tty or bool(task))
    if use_tui:
        from nova.tui import TUIAdapter, tui_available
        if tui_available() and interactive_tty:
            tui_adapter = TUIAdapter()
            ui = tui_adapter
        elif not interactive_tty:
            ui.warn("--tui needs a real terminal; using the classic REPL")
            use_tui = False
        else:
            ui.warn("--tui unavailable on this platform (Windows needs "
                    "`pip install windows-curses`); using the classic REPL")
            use_tui = False
    agent = build_agent(args, ui, interactive=(interactive_tty and not task) or bool(tui_adapter))
    cfg = agent.config
    ui.set_theme(cfg.theme)

    for att in agent.pending_attachments:
        if not att.exists():
            ui.error(f"attached file not found: {att}")
            return 2

    problems = cfg.validate()
    if problems:
        for p in problems:
            ui.error(p)
        ui.println(ui.dim("  fix with flags (--provider/--model/--mode), env vars, "
                          "or ~/.config/nova/config.toml — `nova doctor` shows details"))
        return 2

    if args.resume or args.continue_:
        name = "latest" if args.continue_ else (args.resume if args.resume != "__latest__" else "latest")
        if agent.session.load(name):
            ui.success(f"resumed session ({name})")
        else:
            ui.warn(f"no saved session '{name}' to resume — starting fresh")

    if task:
        code = run_task(agent, ui, task)
        try:
            agent.session.save()
        except OSError:
            pass
        return code

    if tui_adapter is not None:
        from nova.tui import run_tui
        code = run_tui(agent, tui_adapter)
        agent.mcp.close_all()
        return 0 if code >= 0 else 1

    # -- interactive REPL ------------------------------------------------------
    ui.banner(__version__, cfg.provider, cfg.effective_model(), str(cfg.workspace))
    try:
        import readline  # noqa: F401  (enables history/editing in input())
    except ImportError:
        pass
    hist = Path.home() / ".nova" / "history"
    try:
        import readline
        hist.parent.mkdir(parents=True, exist_ok=True)
        if hist.exists():
            readline.read_history_file(str(hist))
    except Exception:
        pass

    while True:
        try:
            line = input(ui.magenta("❯ "))
        except (EOFError, KeyboardInterrupt):
            ui.println("")
            break
        line = line.strip()
        if not line:
            continue
        try:
            import readline
            readline.add_history(line)
        except Exception:
            pass
        if line.startswith("/"):
            try:
                if handle_command(agent, ui, line):
                    break
            except KeyboardInterrupt:
                continue
            continue
        try:
            agent.run_turn(line)
        except AgentCancelled:
            ui.warn("cancelled — session kept, say the word when ready")
        except ProviderError as exc:
            ui.stop_spinner()
            ui.error(str(exc))
        except KeyboardInterrupt:
            ui.warn("cancelled")
        finally:
            try:
                agent.session.save()
            except OSError:
                pass

    try:
        import readline
        readline.write_history_file(str(hist))
    except Exception:
        pass
    ui.println(ui.dim("bye — session saved; `nova --continue` picks up where you left off"))
    return 0


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # `nova chat ...` == `nova ...`
    if argv and argv[0] == "chat":
        argv = argv[1:]

    # standalone subcommands
    if argv and argv[0] in ("doctor", "models", "init", "mcp", "voice", "skills"):
        sub, rest = argv[0], argv[1:]
        p = argparse.ArgumentParser(prog=f"nova {sub}")
        p.add_argument("--provider")
        p.add_argument("--model")
        p.add_argument("--base-url")
        p.add_argument("--cwd")
        p.add_argument("--seconds", type=int, default=8,
                       help="recording seconds for `nova voice`")
        p.add_argument("--no-color", action="store_true")
        a = p.parse_args(rest)
        workspace = Path(a.cwd).expanduser() if a.cwd else Path.cwd()
        cfg = load_config(workspace)
        if a.provider:
            cfg.provider = a.provider
        if a.model:
            cfg.model = a.model
        if a.base_url:
            cfg.base_url = a.base_url
        ui = UI(color=not a.no_color, theme=cfg.theme)
        if sub == "init":
            return cmd_init(workspace, ui)
        if sub == "doctor":
            return cmd_doctor(cfg, ui)
        if sub == "mcp":
            from nova.mcp import MCPManager
            mgr = MCPManager.from_workspace(workspace, on_warn=lambda m: ui.warn(m))
            if not mgr.configs:
                ui.println("  (no MCP servers configured)")
                ui.println(ui.dim("  add ~/.config/nova/mcp.json or <project>/.nova/mcp.json:"))
                ui.println(ui.dim('  {"mcpServers": {"name": {"command": "npx", "args": ["-y", "<pkg>"]}}}'))
                return 0
            mgr.connect_all()
            try:
                for line in mgr.status_lines():
                    ui.println(f"  {line}")
                return 0 if mgr.connected else 1
            finally:
                mgr.close_all()
        if sub == "skills":
            from nova.skills import SkillCatalog
            cat = SkillCatalog()
            skills = cat.discover(workspace)
            if not skills:
                ui.println("  (no skills installed)")
                ui.println(ui.dim("  put folders with SKILL.md in ~/.config/nova/skills/ "
                                  "or <project>/.nova/skills/"))
                return 0
            ui.println(ui.bold(f"{len(skills)} skill(s):"))
            for s in sorted(skills, key=lambda x: x.name):
                ui.println(f"  • {s.name} — {s.description}")
                ui.println(ui.dim(f"    path: {s.path}"))
            return 0
        if sub == "voice":
            provider = Provider(cfg)
            ui.println(ui.dim(f"🎙 recording {a.seconds}s — speak now…"))
            try:
                text = record_and_transcribe(provider, a.seconds)
            except (VoiceError, ProviderError) as exc:
                ui.error(str(exc))
                return 1
            ui.println(text)
            return 0
        return cmd_models(cfg, ui)

    p = argparse.ArgumentParser(
        prog="nova", description="Nova Code — free AI coding agent in your terminal.")
    p.add_argument("task_text", nargs="*", help="task to run once (one-shot mode)")
    p.add_argument("-p", "--print-task", dest="print_task", metavar="TASK",
                   help='run one task and print the result, e.g. -p "fix the tests"')
    p.add_argument("--provider", help=f"backend: {', '.join(sorted(PRESETS))}")
    p.add_argument("--model", help="model name/id for the provider")
    p.add_argument("--base-url", help="custom OpenAI-compatible base URL")
    p.add_argument("--mode", choices=list(MODES), help="permission mode (default: ask)")
    p.add_argument("--max-turns", type=int, help="max tool-loop steps per task")
    p.add_argument("--cwd", help="workspace directory (default: current directory)")
    p.add_argument("--yes", action="store_true",
                   help="pre-approve everything (bypass mode) — for scripts/CI")
    p.add_argument("--tui", action="store_true",
                   help="full-screen terminal UI (curses) instead of the classic REPL")
    p.add_argument("--attach", action="append", metavar="PATH",
                   help="attach a file/image to the first task (repeatable)")
    p.add_argument("--resume", nargs="?", const="__latest__", metavar="NAME",
                   help="resume a saved session (default: latest)")
    p.add_argument("--continue", dest="continue_", action="store_true",
                   help="resume the most recent session")
    p.add_argument("--no-color", action="store_true")
    p.add_argument("--version", action="version", version=f"nova-code {__version__}")
    args = p.parse_args(argv)
    args.task_text = " ".join(args.task_text).strip() or None
    return chat(args)


if __name__ == "__main__":
    raise SystemExit(main())
