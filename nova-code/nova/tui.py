"""Full-screen TUI for Nova Code (stdlib curses — still zero dependencies).

Layout:
    ┌──────────────────────────────────────────────┐
    │ ✦ Nova Code · provider · model · mode        │  header
    │  transcript (scrollable, PgUp/PgDn)          │
    │                                              │
    │ ❯ input line here_                           │  prompt
    │ status: idle · ~1234 tokens · mode=ask      │  status bar
    └──────────────────────────────────────────────┘

The agent runs in a worker thread; everything it prints flows through
:class:`TUIAdapter` into a queue the curses loop renders. Permission
prompts appear in the input area — press y / n / a. Ctrl-C cancels the
running turn; Ctrl-D (empty input) or /exit leaves.

Windows: curses is not in the stdlib there. `nova --tui` detects that and
falls back to the classic REPL with a clear message (or install
``windows-curses`` from PyPI to get the TUI on Windows).
"""

from __future__ import annotations

import queue
import textwrap
import threading
import time

try:
    import curses
except ImportError:  # Windows without windows-curses
    curses = None  # type: ignore[assignment]

_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def tui_available() -> bool:
    return curses is not None


# ---------------------------------------------------------------------------
# Adapter: same surface the Agent/UI code uses, but renders into the TUI.
# ---------------------------------------------------------------------------

class TUIAdapter:
    def __init__(self):
        self.events: queue.Queue = queue.Queue()
        self._confirm_event = threading.Event()
        self._confirm_result: bool | str = False
        self._stream_open = False
        self.color = True

    def set_theme(self, theme: str):
        """No-op for TUI (curses handles its own colors); accepted for API parity."""
        return None

    # -- helpers used by cli.handle_command etc. --------------------------------
    def println(self, text: str = "", **_kw):
        for line in str(text).splitlines() or [""]:
            self.events.put(("line", line, ""))

    def error(self, text):
        self.events.put(("line", f"✗ {text}", "red"))

    def warn(self, text):
        self.events.put(("line", f"⚠ {text}", "yellow"))

    def success(self, text):
        self.events.put(("line", f"✓ {text}", "green"))

    def bold(self, t): return t
    def dim(self, t): return t
    def red(self, t): return t
    def green(self, t): return t
    def yellow(self, t): return t
    def cyan(self, t): return t
    def magenta(self, t): return t

    def banner(self, *a, **kw):
        pass

    # -- spinner -> status text ----------------------------------------------------
    def start_spinner(self, label="thinking"):
        self.events.put(("status", label))

    def stop_spinner(self):
        self.events.put(("status", ""))

    # -- streamed text ----------------------------------------------------------------
    def begin_text(self):
        if not self._stream_open:
            self._stream_open = True
            self.events.put(("begin_stream",))

    def text_delta(self, delta: str):
        if delta:
            self.events.put(("stream_text", delta))

    def end_text(self, final_text: str):
        self._stream_open = False
        self.events.put(("end_stream",))

    # -- tools ----------------------------------------------------------------------------
    def tool_call(self, name, args_summary):
        self.events.put(("line", f"● {name} {args_summary}", "cyan"))

    def tool_result(self, name, result, meta):
        diff = (meta or {}).get("diff")
        if diff:
            for line in diff.splitlines():
                if line.startswith("+") and not line.startswith("+++"):
                    self.events.put(("line", f"    {line}", "green"))
                elif line.startswith("-") and not line.startswith("---"):
                    self.events.put(("line", f"    {line}", "red"))
                elif line.startswith("@@"):
                    self.events.put(("line", f"    {line}", "dim"))
        if name == "bash" and meta and meta.get("exit_code") not in (0, None):
            self.events.put(("line", f"    (exit {meta['exit_code']})", "red"))
        if name == "todo_write" and meta and meta.get("todos"):
            for t in meta["todos"]:
                mark = {"completed": "✓", "in_progress": "▸", "pending": "·"}.get(
                    t.get("status"), "·")
                attr = "green" if t.get("status") == "completed" else "dim"
                self.events.put(("line", f"    {mark} {t.get('content', '')}", attr))

    # -- permission prompt (blocks the worker until a key is pressed) -----------------------
    def confirm(self, tool: str, summary: str) -> bool | str:
        self._confirm_event.clear()
        self.events.put(("confirm", tool, summary))
        self._confirm_event.wait()
        return self._confirm_result

    def resolve_confirm(self, value: bool | str):
        self._confirm_result = value
        self._confirm_event.set()


# ---------------------------------------------------------------------------
# Transcript model (pure logic, unit-testable without a terminal)
# ---------------------------------------------------------------------------

class Transcript:
    """Logical lines with attributes; wrapping happens at render time."""

    def __init__(self):
        self.lines: list[tuple[str, str]] = []   # (text, attr)
        self._stream_buf = ""

    def add_line(self, text: str, attr: str = ""):
        for part in str(text).splitlines() or [""]:
            self.lines.append((part, attr))

    def begin_stream(self):
        self._stream_buf = ""
        self.lines.append(("", ""))

    def stream_text(self, delta: str):
        if not self.lines:
            self.lines.append(("", ""))
        self._stream_buf += delta
        # Materialise completed lines; keep the partial tail as the last line.
        parts = self._stream_buf.split("\n")
        base = self.lines[:-1]
        self.lines = base + [(p, "") for p in parts]

    def end_stream(self):
        self._stream_buf = ""

    def wrapped(self, width: int) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        w = max(10, width - 2)
        for text, attr in self.lines:
            if text == "":
                out.append(("", attr))
            else:
                out.extend((ln, attr) for ln in textwrap.wrap(
                    text, width=w, replace_whitespace=False,
                    drop_whitespace=False) or [""])
        return out


# ---------------------------------------------------------------------------
# The curses app
# ---------------------------------------------------------------------------

def run_tui(agent, adapter: TUIAdapter) -> int:
    if curses is None:
        return -1
    return curses.wrapper(_main, agent, adapter)


def _main(stdscr, agent, adapter: TUIAdapter) -> int:
    from nova import __version__
    from nova.agent import AgentCancelled
    from nova.cli import handle_command
    from nova.providers import ProviderError

    curses.curs_set(1)
    try:
        curses.start_color()
        curses.use_default_colors()
        for i, color in enumerate(
                [curses.COLOR_RED, curses.COLOR_GREEN, curses.COLOR_YELLOW,
                 curses.COLOR_BLUE, curses.COLOR_MAGENTA, curses.COLOR_CYAN], 1):
            curses.init_pair(i, color, -1)
    except curses.error:
        pass
    attr_map = {
        "": curses.A_NORMAL,
        "red": curses.color_pair(1), "green": curses.color_pair(2),
        "yellow": curses.color_pair(3) | curses.A_BOLD,
        "blue": curses.color_pair(4), "magenta": curses.color_pair(5) | curses.A_BOLD,
        "cyan": curses.color_pair(6),
        "dim": curses.A_DIM, "bold": curses.A_BOLD,
    }

    cfg = agent.config
    transcript = Transcript()
    transcript.add_line(
        f"✦ Nova Code v{__version__} — {cfg.provider} · {cfg.effective_model()} · {cfg.workspace}",
        "magenta")
    transcript.add_line("Type a task and press Enter. /help for commands · "
                        "PgUp/PgDn scroll · Ctrl-C cancels · Ctrl-D exits", "dim")
    transcript.add_line("")

    state = {
        "input": "", "cursor": 0, "busy": False, "exit": False,
        "status": "", "scroll": 0, "confirm": None,  # (tool, summary)
    }
    stdscr.timeout(100)

    def submit(text: str):
        state["busy"] = True
        state["scroll"] = 0
        transcript.add_line(f"❯ {text}", "bold")

        def worker():
            try:
                if text.startswith("/"):
                    if handle_command(agent, adapter, text):
                        adapter.events.put(("exit",))
                else:
                    agent.run_turn(text)
            except AgentCancelled:
                adapter.events.put(("line", "⚠ cancelled", "yellow"))
            except ProviderError as exc:
                adapter.events.put(("line", f"✗ {exc}", "red"))
            except Exception as exc:  # never let the worker die silently
                adapter.events.put(("line", f"✗ unexpected error: {exc}", "red"))
            finally:
                try:
                    agent.session.save()
                except OSError:
                    pass
                adapter.events.put(("done",))

        threading.Thread(target=worker, daemon=True).start()

    def drain_events():
        while True:
            try:
                ev = adapter.events.get_nowait()
            except queue.Empty:
                return
            kind = ev[0]
            if kind == "line":
                transcript.add_line(ev[1], ev[2])
            elif kind == "status":
                state["status"] = ev[1]
            elif kind == "begin_stream":
                transcript.begin_stream()
            elif kind == "stream_text":
                transcript.stream_text(ev[1])
            elif kind == "end_stream":
                transcript.end_stream()
            elif kind == "confirm":
                state["confirm"] = (ev[1], ev[2])
            elif kind == "done":
                state["busy"] = False
                state["status"] = ""
            elif kind == "exit":
                state["exit"] = True

    def draw():
        h, w = stdscr.getmaxyx()
        if h < 6 or w < 20:
            stdscr.erase()
            stdscr.addstr(0, 0, "terminal too small")
            stdscr.refresh()
            return
        stdscr.erase()
        header = (f"✦ Nova Code · {cfg.provider} · {cfg.effective_model()} "
                  f"· mode={cfg.mode}")
        try:
            stdscr.addstr(0, 0, header[:w - 1], attr_map["magenta"] | curses.A_BOLD)
        except curses.error:
            pass  # terminal too narrow for header; body still renders

        body_h = h - 4
        wrapped = transcript.wrapped(w)
        if state["scroll"] == 0:
            view = wrapped[-body_h:]
        else:
            end = max(0, len(wrapped) - state["scroll"])
            view = wrapped[max(0, end - body_h):end]
        for i, (text, attr) in enumerate(view):
            try:
                stdscr.addstr(1 + i, 1, text[:w - 2], attr_map.get(attr, curses.A_NORMAL))
            except curses.error:
                pass

        # prompt / confirm area
        prompt_row = h - 3
        if state["confirm"]:
            tool, summary = state["confirm"]
            msg = f"⚠ {tool} {summary} — allow? [y]es [n]o [a]lways"
            try:
                stdscr.addstr(prompt_row, 1, msg[:w - 2], attr_map["yellow"])
            except curses.error:
                pass
        else:
            line = "❯ " + state["input"]
            try:
                stdscr.addstr(prompt_row, 1, line[:w - 2], attr_map["bold"])
                stdscr.move(prompt_row, 1 + 2 + state["cursor"])
            except curses.error:
                pass

        # status bar
        frame = _FRAMES[int(time.time() * 10) % len(_FRAMES)]
        if state["busy"]:
            status = f"{frame} {state['status'] or 'working'}…  (Ctrl-C to cancel)"
        else:
            status = "idle"
        attach_note = ""
        if agent.pending_attachments:
            names = ", ".join(p.name for p in agent.pending_attachments)
            attach_note = f" · 📎 {names}"
        status += (f" · ~{agent.session.tokens_estimate()} tokens{attach_note}"
                   f" · /help for commands")
        try:
            stdscr.addstr(h - 1, 0, status[:w - 1], curses.A_REVERSE)
        except curses.error:
            pass
        stdscr.refresh()

    while not state["exit"]:
        drain_events()
        draw()
        try:
            ch = stdscr.get_wch()
        except curses.error:
            continue
        if isinstance(ch, int):  # special key
            if ch == curses.KEY_RESIZE:
                continue
            if ch == curses.KEY_PPAGE:
                state["scroll"] += 10
                continue
            if ch == curses.KEY_NPAGE:
                state["scroll"] = max(0, state["scroll"] - 10)
                continue
            if ch in (curses.KEY_BACKSPACE, 127, 8):
                if not state["confirm"] and state["cursor"] > 0:
                    i = state["cursor"]
                    state["input"] = state["input"][:i - 1] + state["input"][i:]
                    state["cursor"] -= 1
                continue
            if ch == curses.KEY_DC:
                i = state["cursor"]
                state["input"] = state["input"][:i] + state["input"][i + 1:]
                continue
            if ch == curses.KEY_LEFT:
                state["cursor"] = max(0, state["cursor"] - 1)
                continue
            if ch == curses.KEY_RIGHT:
                state["cursor"] = min(len(state["input"]), state["cursor"] + 1)
                continue
            if ch == curses.KEY_HOME:
                state["cursor"] = 0
                continue
            if ch == curses.KEY_END:
                state["cursor"] = len(state["input"])
                continue
            continue

        # printable / control characters (str from get_wch)
        if state["confirm"]:
            if ch in ("y", "Y"):
                state["confirm"] = None
                adapter.resolve_confirm(True)
            elif ch in ("n", "N"):
                state["confirm"] = None
                adapter.resolve_confirm(False)
            elif ch in ("a", "A"):
                state["confirm"] = None
                adapter.resolve_confirm("always")
            elif ch == "\x03":  # Ctrl-C during confirm = no
                state["confirm"] = None
                adapter.resolve_confirm(False)
            continue

        if ch == "\x03":  # Ctrl-C
            if state["busy"]:
                agent.cancel()
            else:
                state["input"], state["cursor"] = "", 0
            continue
        if ch == "\x04":  # Ctrl-D
            if not state["busy"] and not state["input"]:
                state["exit"] = True
            continue
        if ch in ("\n", "\r"):
            text = state["input"].strip()
            state["input"], state["cursor"] = "", 0
            if text and not state["busy"]:
                submit(text)
            continue
        if ch == "\x15":  # Ctrl-U clears line
            state["input"], state["cursor"] = "", 0
            continue
        if ch >= " ":
            i = state["cursor"]
            state["input"] = state["input"][:i] + ch + state["input"][i:]
            state["cursor"] += 1

    try:
        agent.session.save()
    except OSError:
        pass
    return 0
