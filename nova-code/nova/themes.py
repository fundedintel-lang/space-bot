"""Themes — color schemes for the REPL and TUI (Claude Code style).

A theme maps logical roles (header, prompt, tool, diff-add, diff-del,
success, warn, error, dim) to ANSI color codes. Themes are selected via
``theme`` in config (default | dark | light | mono) or ``/theme <name>``.

Roles:
  header, prompt, tool, diff_add, diff_del, success, warn, error, dim,
  bold

Each theme is a dict of role -> ANSI SGR code (without the leading escape).
The ``apply_theme`` helper returns a UI-compatible attr resolver.
"""

from __future__ import annotations

THEMES: dict[str, dict[str, str]] = {
    "default": {
        "header": "1;35",    # bold magenta
        "prompt": "1;36",    # bold cyan
        "tool": "36",        # cyan
        "diff_add": "32",    # green
        "diff_del": "31",    # red
        "success": "32",     # green
        "warn": "1;33",      # bold yellow
        "error": "31",       # red
        "dim": "2",          # dim
        "bold": "1",
    },
    "dark": {
        "header": "1;38;5;13",   # bold bright magenta
        "prompt": "1;38;5;39",   # bold bright cyan
        "tool": "38;5;39",
        "diff_add": "38;5;84",
        "diff_del": "38;5;203",
        "success": "38;5;84",
        "warn": "1;38;5;179",
        "error": "38;5;203",
        "dim": "2;38;5;245",
        "bold": "1",
    },
    "light": {
        "header": "1;35",
        "prompt": "1;34",
        "tool": "34",
        "diff_add": "32",
        "diff_del": "31",
        "success": "32",
        "warn": "1;33",
        "error": "31",
        "dim": "2",
        "bold": "1",
    },
    "mono": {
        # no color, only bold/dim weight
        "header": "1",
        "prompt": "1",
        "tool": "1",
        "diff_add": "1",
        "diff_del": "2",
        "success": "1",
        "warn": "1",
        "error": "1",
        "dim": "2",
        "bold": "1",
    },
}


def apply_theme(color: bool, theme: str = "default") -> dict[str, str]:
    """Return the resolved theme. If color is False, all roles become plain."""
    t = THEMES.get(theme, THEMES["default"])
    if not color:
        return {role: "" for role in t}
    return dict(t)


def available() -> list[str]:
    return sorted(THEMES)
