"""Terminal UI: colour, streaming text, spinners, diffs, permission prompts.

Zero dependencies — ANSI escapes + a spinner thread. Colours auto-disable
when stdout is not a TTY (piped output stays clean) or NO_COLOR is set.
"""

from __future__ import annotations

import os
import sys
import threading
import time

_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


class UI:
    def __init__(self, color: bool | None = None, stream: bool = True,
                 theme: str = "default"):
        if color is None:
            color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
        self.color = color
        self.stream = stream          # stream tokens live (REPL) vs print final (pipe)
        from nova.themes import apply_theme
        self._theme = apply_theme(color, theme)
        self._spinner_stop = threading.Event()
        self._spinner_thread: threading.Thread | None = None
        self._in_stream = False
        self._print_lock = threading.Lock()   # parallel sub-agents print safely

    def set_theme(self, theme: str):
        from nova.themes import apply_theme
        self._theme = apply_theme(self.color, theme)

    # -- paint helpers ---------------------------------------------------------
    def _c(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if (self.color and code) else text

    def _role(self, role: str):
        return self._theme.get(role, "")

    def bold(self, t): return self._c(self._role("bold"), t)
    def dim(self, t): return self._c(self._role("dim"), t)
    def red(self, t): return self._c(self._role("error"), t)
    def green(self, t): return self._c(self._role("success"), t)
    def yellow(self, t): return self._c(self._role("warn"), t)
    def cyan(self, t): return self._c(self._role("tool"), t)
    def magenta(self, t): return self._c(self._role("header"), t)

    def println(self, text: str = "", *, file=None):
        with self._print_lock:
            print(text, file=file or sys.stdout, flush=True)

    def error(self, text: str):
        self.println(self.red(f"✗ {text}"), file=sys.stderr)

    def warn(self, text: str):
        self.println(self.yellow(f"⚠ {text}"))

    def success(self, text: str):
        self.println(self.green(f"✓ {text}"))

    # -- spinner -----------------------------------------------------------------
    def start_spinner(self, label: str = "thinking"):
        if not (self.color and sys.stdout.isatty()):
            return
        self.stop_spinner()
        self._spinner_stop.clear()

        def spin():
            i = 0
            while not self._spinner_stop.is_set():
                frame = _FRAMES[i % len(_FRAMES)]
                sys.stdout.write(f"\r{self.dim(frame + ' ' + label + '…')}   ")
                sys.stdout.flush()
                i += 1
                time.sleep(0.08)
            sys.stdout.write("\r" + " " * (len(label) + 6) + "\r")
            sys.stdout.flush()

        self._spinner_thread = threading.Thread(target=spin, daemon=True)
        self._spinner_thread.start()

    def stop_spinner(self):
        self._spinner_stop.set()
        if self._spinner_thread is not None:
            self._spinner_thread.join(timeout=1)
            self._spinner_thread = None

    # -- streamed assistant text ----------------------------------------------------
    def begin_text(self):
        self.stop_spinner()
        if self.stream:
            self._in_stream = True

    def text_delta(self, delta: str):
        if self.stream:
            sys.stdout.write(delta)
            sys.stdout.flush()

    def end_text(self, final_text: str):
        """Finish a streamed block (or print it whole when not streaming)."""
        if self.stream and self._in_stream:
            if not final_text.endswith("\n"):
                sys.stdout.write("\n")
            sys.stdout.flush()
        elif not self.stream and final_text.strip():
            self.println(final_text)
        self._in_stream = False

    # -- tool calls --------------------------------------------------------------------
    def tool_call(self, name: str, args_summary: str):
        self.stop_spinner()
        self.println(f"  {self.cyan('●')} {self.bold(name)} {self.dim(args_summary)}")

    def tool_result(self, name: str, result: str, meta: dict):
        diff = meta.get("diff") if meta else None
        if diff:
            for line in diff.splitlines():
                if line.startswith("+") and not line.startswith("+++"):
                    self.println("    " + self.green(line))
                elif line.startswith("-") and not line.startswith("---"):
                    self.println("    " + self.red(line))
                elif line.startswith("@@"):
                    self.println("    " + self.dim(line))
        if name == "bash" and meta and meta.get("exit_code") not in (0, None):
            self.println(f"    {self.red('(exit ' + str(meta['exit_code']) + ')')}")
        if name == "todo_write" and meta and meta.get("todos"):
            for t in meta["todos"]:
                mark = {"completed": "✓", "in_progress": "▸", "pending": "·"}.get(
                    t.get("status"), "·")
                colour = self.green if t.get("status") == "completed" else self.dim
                self.println(f"    {colour(mark)} {t.get('content', '')}")

    # -- permission prompt (the confirmer) ----------------------------------------------
    def confirm(self, tool: str, summary: str) -> bool | str:
        self.stop_spinner()
        self.println(f"  {self.yellow('⚠')} {self.bold(tool)} {self.dim(summary)}")
        try:
            while True:
                ans = input(self.dim("    allow? [y]es / [n]o / [a]lways allow this tool: ")).strip().lower()
                if ans in ("y", "yes", ""):
                    return True
                if ans in ("n", "no"):
                    return False
                if ans in ("a", "always"):
                    return "always"
                self.println("    please answer y, n, or a")
        except (EOFError, KeyboardInterrupt):
            self.println("")
            return False

    # -- misc ------------------------------------------------------------------------------
    def banner(self, version: str, provider: str, model: str, workspace: str):
        if not sys.stdout.isatty():
            return
        self.println(self.bold(self.magenta("✦ Nova Code")) + self.dim(f" v{version}"))
        self.println(self.dim(f"  {provider} · {model} · {workspace}"))
        self.println(self.dim("  type a task, or /help for commands · Ctrl-C cancels · Ctrl-D exits"))
        self.println("")
