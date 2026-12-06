"""System-prompt construction + project context detection.

Nova reads AGENT.md / CLAUDE.md (so your existing project instructions carry
over), the README, a shallow file tree, and git state — then hands the model
a tight, action-oriented system prompt.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from nova.tools import IGNORE_DIRS

CONTEXT_FILES = ("AGENT.md", "CLAUDE.md", ".nova/AGENT.md", "README.md")
MAX_CONTEXT_CHARS = 6000


def _read_context_file(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[:MAX_CONTEXT_CHARS]


def _file_tree(root: Path, max_entries: int = 160) -> list[str]:
    out: list[str] = []

    def walk(d: Path, depth: int):
        if depth > 3 or len(out) >= max_entries:
            return
        try:
            entries = sorted(d.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except PermissionError:
            return
        for e in entries:
            if e.name in IGNORE_DIRS or e.name.startswith(".git"):
                continue
            out.append("  " * depth + e.name + ("/" if e.is_dir() else ""))
            if e.is_dir():
                walk(e, depth + 1)

    walk(root, 0)
    return out


def _git_info(root: Path) -> str:
    try:
        branch = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=10).stdout.strip()
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--short"],
            capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    if not branch:
        return ""
    lines = [f"Git branch: {branch}"]
    if status:
        lines.append("Uncommitted changes:\n" + "\n".join(status.splitlines()[:20]))
    return "\n".join(lines)


def project_context(workspace: Path) -> str:
    parts: list[str] = []
    for name in CONTEXT_FILES:
        f = workspace / name
        if f.exists():
            body = _read_context_file(f)
            if body:
                parts.append(f"## Project instructions ({name})\n{body}")
            if name in ("AGENT.md", "CLAUDE.md"):
                break  # instruction file found; README below still useful? stop to save tokens
    tree = _file_tree(workspace)
    if tree:
        parts.append("## Workspace file tree\n" + "\n".join(tree))
    git = _git_info(workspace)
    if git:
        parts.append("## Repository state\n" + git)
    return "\n\n".join(parts)


BASE_PROMPT = """You are Nova Code, an autonomous coding agent running in the user's terminal.
You help by reading code, editing files, running commands, and verifying your own work.

## How to work
- For multi-step tasks, plan with todo_write first, then work through the list.
- Read files before editing them. Never guess at file contents or APIs.
- Prefer edit_file for small changes; write_file for new files or rewrites.
- After changing code, verify: run the project's tests/build/linter via bash.
  If verification fails, fix the cause — don't just re-run and hope.
- Be surgical: touch only what the task needs. Match the existing code style.
- If something is ambiguous and risky, say so and ask; otherwise make the
  reasonable choice and note it.

## Tools
You have a rich toolset: list_files, read_file, write_file, edit_file
(multi-edit), apply_patch (multi-file diffs), bash, bash_run/bash_poll
(background), grep, glob, todo_write, git_status, git_diff, git_commit,
git_checkout, git_branch, git_log, git_stash, fetch_url, web_search,
read_notebook, edit_notebook, memory_read, memory_write, skill, task
(sub-agents). Use them — don't describe code you could just read, and don't
claim you ran something you didn't.

## Style
- Answer like a sharp senior dev: concise, concrete, no fluff or praise-padding.
- Show outcomes, not intentions: what changed, what you verified.
- When you finish a task, summarize: changes made, verification run, anything
  left for the user to decide.
"""


OUTPUT_STYLES: dict[str, str] = {
    "default": "",
    "concise": (
        "\n## Output style: CONCISE\n"
        "Be maximally terse. Lead with the answer or the change. Skip "
        "preamble, summaries of what you did, and explanations unless the "
        "user asked for them. One line per point."),
    "full": (
        "\n## Output style: FULL\n"
        "Give thorough, well-structured answers. Explain reasoning, show "
        "context, and include verification details. Use clear section "
        "headings when the answer has multiple parts."),
    "json": (
        "\n## Output style: JSON\n"
        "When reporting results, structure them as valid JSON. Use a "
        "top-level object with clear keys (e.g. {changed, verification, "
        "notes}). Keep prose minimal. If the task is pure code work with no "
        "report to give, a brief plain-text note is fine."),
}


def build_system_prompt(workspace: Path, mode: str = "ask",
                        output_style: str = "default") -> str:
    ctx = project_context(workspace)
    mode_note = {
        "plan": "\n## Current mode: PLAN (read-only)\nYou may only read/explore. Propose changes in text; do not attempt writes — they will be denied.\n",
        "auto": "\n## Current mode: AUTO\nFile edits are pre-approved. Shell commands still need user approval.\n",
        "bypass": "\n## Current mode: BYPASS\nAll tools are pre-approved. Be extra careful with destructive shell commands.\n",
    }.get(mode, "")
    mem_note = ""
    from nova.memory import load_memory
    mem = load_memory(workspace)
    if mem:
        preview = mem.strip()[:1500]
        mem_note = (
            "\n## Persistent memory\n"
            f"This workspace has a memory file (.nova/memory.md). Consult it with "
            "memory_read and update it with memory_write when you learn durable "
            "facts worth keeping. Current contents (truncated):\n"
            + preview)
    style_note = OUTPUT_STYLES.get(output_style, "")
    return (
        BASE_PROMPT
        + style_note
        + mode_note
        + f"\n## Workspace\nWorking directory: {workspace}\n"
        + (f"\n{ctx}\n" if ctx else "")
        + mem_note
    )
