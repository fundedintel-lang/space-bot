"""Tools the agent can call. All file tools are sandboxed to the workspace
(unless allow_outside_workspace is set); bash is gated by permissions.

Every write/edit first snapshots the original into
``<workspace>/.nova/checkpoints/<ts>/`` so `/undo` can restore it — your
safety net when an enthusiastic model goes rogue.

Tool results are strings returned to the model. ``meta`` carries extras for
the UI (e.g. a diff to display) and is not sent to the model.
"""

from __future__ import annotations

import difflib
import fnmatch
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from nova.permissions import PermissionManager

IGNORE_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache",
    ".pytest_cache", "dist", "build", "target", ".next", ".cache", ".nova",
}
MAX_RESULT_CHARS = 14_000


class ToolError(RuntimeError):
    """Error whose message is fed back to the model as the tool result."""


def _truncate(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    tail = limit // 3
    return (text[:head]
            + f"\n\n…[truncated {len(text) - limit} chars]…\n\n"
            + text[-tail:])


def _schema(name, description, properties, required):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


TOOL_DEFS: list[dict] = [
    _schema("list_files",
            "List files in the workspace as a tree. Respects common ignore dirs.",
            {"path": {"type": "string", "description": "Subdirectory, default '.'"},
             "max_depth": {"type": "integer", "description": "Default 3"}},
            []),
    _schema("read_file",
            "Read a text file with line numbers. Use offset/limit for large files.",
            {"path": {"type": "string"},
             "offset": {"type": "integer", "description": "1-based first line"},
             "limit": {"type": "integer", "description": "Max lines (default 2000)"}},
            ["path"]),
    _schema("write_file",
            "Create or overwrite a file. Parent directories are created. "
            "Prefer edit_file for small changes to existing files.",
            {"path": {"type": "string"},
             "content": {"type": "string"}},
            ["path", "content"]),
    _schema("edit_file",
            "Replace exact strings in an existing file. Either one old_text/"
            "new_text pair, or an array of {old_text,new_text} edits applied "
            "in order (each must be unique at the time it is applied).",
            {"path": {"type": "string"},
             "old_text": {"type": "string", "description": "Single-edit mode"},
             "new_text": {"type": "string", "description": "Single-edit mode"},
             "edits": {"type": "array", "description": "Multi-edit mode: "
                          "[{old_text, new_text}, ...] applied in order",
                          "items": {"type": "object",
                                    "properties": {
                                        "old_text": {"type": "string"},
                                        "new_text": {"type": "string"}},
                                    "required": ["old_text", "new_text"]}}},
            ["path"]),
    _schema("apply_patch",
            "Apply a unified-diff style patch to one or many files in one "
            "atomic call. Use this for multi-hunk or multi-file edits — "
            "faster and more reliable than many separate edit_file calls. "
            "The patch body uses *** Begin Patch / *** Update File: <path> / "
            "@@ hunks with -old / +new lines / *** End Patch markers.",
            {"patch": {"type": "string",
                       "description": "Patch text with Begin/Update/End markers"}},
            ["patch"]),
    _schema("web_search",
            "Search the web for current information. Returns titles, URLs and "
            "snippets. Use for facts, recent events, packages, or anything "
            "beyond the local workspace.",
            {"query": {"type": "string"},
             "max_results": {"type": "integer", "description": "Default 5"}},
            ["query"]),
    _schema("read_notebook",
            "Read a Jupyter notebook (.ipynb) as a readable summary of its "
            "cells (index, type, and code/markdown text). Use instead of "
            "read_file for notebooks.",
            {"path": {"type": "string"}},
            ["path"]),
    _schema("edit_notebook",
            "Edit a Jupyter notebook cell by index. Set new cell source text, "
            "or clear a cell. Read the notebook first to get cell indices.",
            {"path": {"type": "string"},
             "cell_index": {"type": "integer", "description": "0-based cell index"},
             "new_source": {"type": "string", "description": "New cell source"}},
            ["path", "cell_index"]),
    _schema("bash",
            "Run a shell command in the workspace and return stdout+stderr. "
            "Use for tests, builds, git, package managers. Keep commands "
            "focused; prefer dedicated tools for file ops.",
            {"command": {"type": "string"},
             "timeout": {"type": "integer", "description": "Seconds, default 120"}},
            ["command"]),
    _schema("bash_run",
            "Start a long-running shell command in the background and return "
            "a job id immediately (does NOT block). Use for builds, test "
            "suites, servers, or anything that takes too long for one bash "
            "call. Poll progress with bash_poll.",
            {"command": {"type": "string"}},
            ["command"]),
    _schema("bash_poll",
            "Check a background bash job started by bash_run. Returns the new "
            "output since the last poll, whether it is still running, and the "
            "exit code if it finished. Call repeatedly until 'running: false'.",
            {"job_id": {"type": "string"},
             "timeout": {"type": "integer", "description": "Wait seconds, default 10"}},
            ["job_id"]),
    _schema("grep",
            "Search file contents with a regex. Returns path:line:match. "
            "Skips binary files and ignored directories.",
            {"pattern": {"type": "string"},
             "path": {"type": "string", "description": "Subdir to search, default '.'"},
             "glob": {"type": "string", "description": "Filename filter, e.g. '*.py'"},
             "case_insensitive": {"type": "boolean"}},
            ["pattern"]),
    _schema("glob",
            "Find files matching a glob pattern, e.g. 'src/**/*.py'.",
            {"pattern": {"type": "string"},
             "path": {"type": "string", "description": "Base subdir, default '.'"}},
            ["pattern"]),
    _schema("todo_write",
            "Maintain a task list for multi-step work. Pass the full list each "
            "time with statuses pending|in_progress|completed.",
            {"todos": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "content": {"type": "string"},
                    "status": {"type": "string",
                               "enum": ["pending", "in_progress", "completed"]},
                },
                "required": ["content", "status"],
            }}},
            ["todos"]),
    _schema("git_status",
            "Shortcut for `git status --short --branch` in the workspace.",
            {}, []),
    _schema("git_commit",
            "Stage files (if paths given) and create a git commit with the "
            "given message. Returns the commit output.",
            {"message": {"type": "string", "description": "Commit message"},
             "paths": {"type": "array", "items": {"type": "string"},
                       "description": "Files to stage (default: all staged)"}},
            ["message"]),
    _schema("git_checkout",
            "Checkout a branch, or restore a file to its committed state.",
            {"branch": {"type": "string", "description": "Branch name"},
             "path": {"type": "string", "description": "Restore a single file"},
             "new_branch": {"type": "boolean", "description": "Create branch if missing"}},
            []),
    _schema("git_branch",
            "List branches, or create/delete a branch.",
            {"name": {"type": "string"},
             "delete": {"type": "boolean", "description": "Delete the branch"},
             "current": {"type": "boolean", "description": "Mark current branch"}},
            []),
    _schema("git_log",
            "Show recent commit history.",
            {"count": {"type": "integer", "description": "Number of commits (default 10)"}},
            []),
    _schema("git_stash",
            "Stash or pop working-tree changes.",
            {"action": {"type": "string", "enum": ["push", "pop", "list"]}},
            []),
    _schema("git_diff",
            "Shortcut for `git diff` (optionally staged, optionally one path).",
            {"staged": {"type": "boolean"},
             "path": {"type": "string"}},
            []),
    _schema("worktree_create",
            "Create a git worktree at a new path for isolated parallel work. "
            "Returns the worktree path. Useful for running tasks in parallel "
            "on separate branches without conflicts.",
            {"path": {"type": "string", "description": "Where to create the worktree"},
             "branch": {"type": "string", "description": "Branch name (created if missing)"}},
            ["path"]),
    _schema("worktree_list",
            "List all git worktrees in the repository.",
            {},
            []),
    _schema("worktree_remove",
            "Remove a git worktree by path.",
            {"path": {"type": "string"}},
            ["path"]),
    _schema("verify",
            "Run the project's test suite and report results. Use after "
            "making code changes to verify nothing broke. Returns pass/fail "
            "with test output.",
            {"timeout": {"type": "integer", "description": "Test timeout in seconds (default 120)"}},
            []),
    _schema("memory_read",
            "Read the persistent memory file (.nova/memory.md) for this "
            "workspace. Use to recall facts, preferences, or decisions from "
            "earlier sessions.",
            {},
            []),
    _schema("memory_write",
            "Write a note to persistent memory so it survives across "
            "sessions. Pass a section name to update a specific section, "
            "or omit it to append a dated entry.",
            {"text": {"type": "string", "description": "The note to remember"},
             "section": {"type": "string", "description": "Optional section heading to update"}},
            ["text"]),
    _schema("gh_pr_create",
            "Create a GitHub pull request using the gh CLI. Requires gh "
            "authenticated. Pass a title and body; base/head default to the "
            "repo default branch and current branch.",
            {"title": {"type": "string"},
             "body": {"type": "string", "description": "PR description"},
             "base": {"type": "string", "description": "Base branch"},
             "head": {"type": "string", "description": "Head branch"},
             "draft": {"type": "boolean"}},
            ["title"]),
    _schema("gh_pr_view",
            "View a GitHub pull request (status, diff summary) using gh.",
            {"number": {"type": "integer"}},
            ["number"]),
    _schema("gh_issue_view",
            "View a GitHub issue using gh.",
            {"number": {"type": "integer"}},
            ["number"]),
    _schema("gh_run",
            "List or trigger GitHub Actions workflow runs using gh.",
            {"list": {"type": "boolean", "description": "List recent runs"},
             "workflow": {"type": "string", "description": "Workflow name/ID to trigger"},
             "status": {"type": "string", "enum": ["completed", "in_progress", "queued"]}},
            []),
    _schema("fetch_url",
            "Fetch a URL and return its text content (truncated). "
            "Useful for docs/errors. Does not execute JavaScript.",
            {"url": {"type": "string"},
             "max_chars": {"type": "integer"}},
            ["url"]),
]


def tool_summary(name: str, args: dict) -> str:
    """One-line human summary for permission prompts / UI."""
    if name in ("read_file", "write_file", "edit_file", "list_files", "glob", "git_diff"):
        return str(args.get('path') or args.get('pattern') or '').strip()
    if name == "bash":
        return f"bash: {str(args.get('command', ''))[:160]}"
    if name == "grep":
        return f"grep {args.get('pattern', '')!r} in {args.get('path') or '.'}"
    if name == "fetch_url":
        return f"fetch {args.get('url', '')}"
    if name == "todo_write":
        todos = args.get("todos") or []
        done = sum(1 for t in todos if t.get("status") == "completed")
        return f"todo_write ({done}/{len(todos)} done)"
    return name


# v7: 100 power features — merge schemas into TOOL_DEFS
from nova.v7tools import v7_schemas as _v7_schemas
TOOL_DEFS.extend(_v7_schemas())


class ToolRunner:
    def __init__(self, workspace: Path, permissions: PermissionManager,
                 bash_timeout: int = 120, allow_outside: bool = False,
                 mcp_manager=None):
        from nova.v7tools import V7Tools
        self._v7 = V7Tools(workspace)
        self.workspace = workspace.resolve()
        self.permissions = permissions
        self.bash_timeout = bash_timeout
        self.allow_outside = allow_outside
        self.mcp_manager = mcp_manager
        self.todos: list[dict] = []
        self._checkpoint_dir: Path | None = None
        self._checkpoint_manifest: list[dict] = []
        self._jobs: dict[str, dict] = {}   # background bash jobs
        self._job_lock = threading.Lock()

    # -- path safety ------------------------------------------------------------
    def _resolve(self, path: str | None) -> Path:
        p = Path(path or ".")
        if not p.is_absolute():
            p = self.workspace / p
        resolved = p.resolve()
        if not self.allow_outside:
            try:
                resolved.relative_to(self.workspace)
            except ValueError:
                raise ToolError(
                    f"path '{path}' escapes the workspace ({self.workspace}). "
                    "Refusing to touch files outside the project.")
        return resolved

    # -- checkpoints / undo -------------------------------------------------------
    def _snapshot(self, target: Path) -> None:
        if self._checkpoint_dir is None:
            # Unique suffix: parallel sub-agents must not share a checkpoint dir.
            stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
            self._checkpoint_dir = self.workspace / ".nova" / "checkpoints" / stamp
            self._checkpoint_dir.mkdir(parents=True, exist_ok=True)
            self._checkpoint_manifest = []
            (self._checkpoint_dir / "created").write_text(
                str(time.time_ns()), encoding="utf-8")
        entry = {"path": str(target), "existed": target.exists(), "backup": None}
        if target.is_file():
            rel = target.relative_to(self.workspace) if not self.allow_outside else Path(target.name)
            backup = self._checkpoint_dir / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
            entry["backup"] = str(backup)
        self._checkpoint_manifest.append(entry)
        (self._checkpoint_dir / "manifest.json").write_text(
            json.dumps(self._checkpoint_manifest, indent=2), encoding="utf-8")

    def _checkpoint_base(self) -> Path:
        return self.workspace / ".nova" / "checkpoints"

    def _checkpoint_dirs(self) -> list[Path]:
        """Checkpoints oldest-first, by nanosecond creation stamp."""
        base = self._checkpoint_base()
        if not base.exists():
            return []
        dirs = [p for p in base.iterdir() if p.is_dir()]
        dirs.sort(key=lambda d: (
            int((d / "created").read_text()) if (d / "created").exists()
            else 0, d.name))
        return dirs

    def list_checkpoints(self) -> list[dict]:
        base = self._checkpoint_base()
        if not base.exists():
            return []
        out = []
        for d in self._checkpoint_dirs():
            files = []
            manifest_path = d / "manifest.json"
            if manifest_path.exists():
                try:
                    for e in json.loads(manifest_path.read_text(encoding="utf-8")):
                        p = Path(e.get("path", ""))
                        try:
                            files.append(str(p.relative_to(self.workspace)))
                        except ValueError:
                            files.append(str(p))
                except (json.JSONDecodeError, OSError):
                    pass
            out.append({"name": d.name, "files": files})
        return out

    def restore_checkpoint(self, name: str | None = None) -> str:
        """Restore a checkpoint (default: latest) and drop it + all newer ones."""
        dirs = self._checkpoint_dirs()
        if not dirs:
            raise ToolError("no checkpoints yet — nothing to restore.")
        if name is None:
            target = dirs[-1]
        elif name.isdigit() and 1 <= int(name) <= len(dirs):
            target = dirs[int(name) - 1]
        else:
            matches = [d for d in dirs if d.name == name or d.name.startswith(name)]
            if not matches:
                raise ToolError(
                    f"checkpoint '{name}' not found. "
                    "Run /rewind to list checkpoints.")
            target = matches[0]
        target_idx = dirs.index(target)
        # Rewind to checkpoint N = undo checkpoints N..end, newest-first,
        # so the workspace ends up exactly as it was right before N.
        restored: list[str] = []
        for d in reversed(dirs[target_idx:]):
            manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
            for entry in manifest:
                t = Path(entry["path"])
                if entry["existed"] and entry["backup"] and Path(entry["backup"]).exists():
                    t.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(entry["backup"], t)
                    restored.append(f"restored {self._display(t)}")
                elif not entry["existed"] and t.exists():
                    t.unlink()
                    restored.append(f"removed {self._display(t)}")
        # Rewind = discard this checkpoint and everything after it.
        for d in dirs[target_idx:]:
            shutil.rmtree(d, ignore_errors=True)
        if self._checkpoint_dir is not None and not self._checkpoint_dir.exists():
            self._checkpoint_dir = None
            self._checkpoint_manifest = []
        seen: set[str] = set()
        uniq = []
        for line in restored:
            if line not in seen:
                seen.add(line)
                uniq.append(line)
        return (f"Rewound to checkpoint {target.name}:\n"
                + ("\n".join(uniq) or "  (no file changes)"))

    def _display(self, p: Path) -> str:
        try:
            return str(p.relative_to(self.workspace))
        except ValueError:
            return str(p)

    def undo_last_checkpoint(self) -> str:
        try:
            return self.restore_checkpoint(None).replace(
                "Rewound to checkpoint", "Undid last checkpoint", 1)
        except ToolError:
            return "Nothing to undo — no checkpoints yet."

    # -- dispatch -------------------------------------------------------------------
    def execute(self, name: str, args: dict) -> tuple[str, dict]:
        """Returns (result_text_for_model, meta_for_ui)."""
        summary = tool_summary(name, args)
        if not self.permissions.check(name, summary):
            if self.permissions.is_hard_denied(name):
                raise ToolError(
                    f"Permission denied: '{name}' is blocked in plan mode "
                    "(read-only). Tell the user, or ask them to switch mode "
                    "with /mode auto|ask|bypass.")
            raise ToolError(
                f"Permission denied by the user for '{name}' ({summary}). "
                "Do not retry the same call; explain and ask how to proceed.")
        if name.startswith("mcp__"):
            if self.mcp_manager is None:
                raise ToolError(f"MCP tool '{name}' called but no MCP manager is attached.")
            return self.mcp_manager.call(name, args), {}
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            # v7: delegate to V7Tools for the 100 power features
            if getattr(self, "_v7", None) is not None:
                v7_handler = getattr(self._v7, name, None)
                if v7_handler is not None:
                    return v7_handler(args)
            raise ToolError(f"unknown tool '{name}'")
        return handler(args)

    # -- read tools -------------------------------------------------------------------
    def _tool_list_files(self, args):
        root = self._resolve(args.get("path") or ".")
        if not root.exists():
            raise ToolError(f"path does not exist: {args.get('path')}")
        if root.is_file():
            return str(root), {}
        max_depth = int(args.get("max_depth") or 3)
        lines: list[str] = []

        def walk(d: Path, depth: int, prefix: str):
            if depth > max_depth or len(lines) > 400:
                return
            try:
                entries = sorted(d.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
            except PermissionError:
                return
            for i, entry in enumerate(entries):
                if entry.name in IGNORE_DIRS or entry.name.startswith(".git"):
                    continue
                last = i == len(entries) - 1
                branch = "└── " if last else "├── "
                lines.append(prefix + branch + entry.name + ("/" if entry.is_dir() else ""))
                if entry.is_dir():
                    walk(entry, depth + 1, prefix + ("    " if last else "│   "))

        walk(root, 1, "")
        return "\n".join(lines) or "(empty directory)", {}

    def _tool_read_file(self, args):
        target = self._resolve(args["path"])
        if not target.exists():
            raise ToolError(f"file not found: {args['path']}")
        if target.is_dir():
            raise ToolError(f"'{args['path']}' is a directory — use list_files.")
        try:
            text = target.read_text(encoding="utf-8", errors="strict")
        except UnicodeDecodeError:
            raise ToolError(f"'{args['path']}' is not a UTF-8 text file (binary?).")
        lines = text.splitlines()
        offset = max(1, int(args.get("offset") or 1))
        limit = int(args.get("limit") or 2000)
        window = lines[offset - 1: offset - 1 + limit]
        numbered = "\n".join(f"{offset + i:>6} | {ln}" for i, ln in enumerate(window))
        footer = ""
        if offset - 1 + limit < len(lines):
            footer = f"\n…[more lines: {len(lines) - (offset - 1 + limit)} remaining; use offset={offset + limit}]"
        return _truncate(f"{numbered}{footer}"), {}

    def _tool_grep(self, args):
        root = self._resolve(args.get("path") or ".")
        pattern = args["pattern"]
        flags = re.IGNORECASE if args.get("case_insensitive") else 0
        try:
            rx = re.compile(pattern, flags)
        except re.error as exc:
            raise ToolError(f"bad regex: {exc}")
        glob_pat = args.get("glob") or "*"
        hits: list[str] = []
        candidates = [root] if root.is_file() else sorted(root.rglob("*"))
        for f in candidates:
            if not f.is_file() or any(p in IGNORE_DIRS for p in f.parts):
                continue
            if not fnmatch.fnmatch(f.name, glob_pat):
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="strict")
            except (UnicodeDecodeError, PermissionError, OSError):
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    rel = f.relative_to(self.workspace) if not self.allow_outside else f
                    hits.append(f"{rel}:{lineno}: {line.strip()[:200]}")
                    if len(hits) >= 200:
                        break
            if len(hits) >= 200:
                break
        if not hits:
            return "No matches.", {}
        return _truncate("\n".join(hits)), {}

    def _tool_glob(self, args):
        root = self._resolve(args.get("path") or ".")
        pattern = args["pattern"]
        matches = sorted(root.glob(pattern))
        out = []
        for m in matches:
            if any(p in IGNORE_DIRS for p in m.parts):
                continue
            out.append(str(m.relative_to(self.workspace)) if not self.allow_outside else str(m))
            if len(out) >= 500:
                break
        return "\n".join(out) or "No matches.", {}

    def _tool_todo_write(self, args):
        self.todos = list(args.get("todos") or [])
        marks = {"completed": "[x]", "in_progress": "[~]", "pending": "[ ]"}
        lines = [f"{marks.get(t.get('status'), '[ ]')} {t.get('content', '')}"
                 for t in self.todos]
        return "Todo list updated:\n" + "\n".join(lines), {"todos": self.todos}

    def _tool_git_status(self, args):
        return self._run_git(["status", "--short", "--branch"])

    def _tool_git_diff(self, args):
        cmd = ["diff"]
        if args.get("staged"):
            cmd.append("--staged")
        if args.get("path"):
            cmd.append("--")
            cmd.append(str(self._resolve(args["path"])))
        return self._run_git(cmd)

    def _tool_git_commit(self, args):
        msg = args.get("message", "")
        if not msg.strip():
            raise ToolError("git_commit needs a message.")
        paths = args.get("paths")
        if paths:
            for pth in paths:
                self._run_git_proc(["add", "--", str(self._resolve(pth))])
        proc = self._run_git_proc(["commit", "-m", msg])
        out = (proc.stdout or "") + (proc.stderr or "")
        return _truncate(out.strip() or "(no changes to commit)"), {"exit_code": proc.returncode}

    def _tool_git_checkout(self, args):
        if args.get("path"):
            return self._run_git(["checkout", "--", str(self._resolve(args["path"]))])
        branch = args.get("branch", "")
        if not branch:
            raise ToolError("git_checkout needs 'branch' or 'path'.")
        if args.get("new_branch"):
            return self._run_git(["checkout", "-b", branch])
        return self._run_git(["checkout", branch])

    def _tool_git_branch(self, args):
        if args.get("delete"):
            name = args.get("name", "")
            if not name:
                raise ToolError("git_branch delete needs 'name'.")
            return self._run_git(["branch", "-d", name])
        if args.get("name") and not args.get("delete"):
            return self._run_git(["branch", args["name"]])
        out, _ = self._run_git(["branch", "-a", "--verbose"])
        return out, {}

    def _tool_git_log(self, args):
        count = int(args.get("count") or 10)
        return self._run_git(["log", "--oneline", f"-{count}"])

    def _tool_git_stash(self, args):
        action = args.get("action", "list")
        if action == "push":
            return self._run_git(["stash", "push"])
        if action == "pop":
            return self._run_git(["stash", "pop"])
        return self._run_git(["stash", "list"])

    def _tool_memory_read(self, args):
        from nova.memory import Memory
        return Memory(self.workspace).read(), {}

    def _tool_memory_write(self, args):
        from nova.memory import Memory
        text = args.get("text", "")
        section = args.get("section")
        return Memory(self.workspace).write(text, section), {}

    def _run_git(self, cmd):
        try:
            proc = subprocess.run(
                ["git", "-C", str(self.workspace), *cmd],
                capture_output=True, text=True, timeout=30,
                encoding="utf-8", errors="replace")
        except FileNotFoundError:
            raise ToolError("git is not installed or not on PATH.")
        except subprocess.TimeoutExpired:
            raise ToolError("git command timed out.")
        out = (proc.stdout or "") + (proc.stderr or "")
        return _truncate(out.strip() or "(clean / no output)"), {}

    def _run_git_proc(self, cmd):
        import subprocess as _sp
        try:
            return _sp.run(
                ["git", "-C", str(self.workspace), *cmd],
                capture_output=True, text=True, timeout=30,
                encoding="utf-8", errors="replace")
        except FileNotFoundError:
            raise ToolError("git is not installed or not on PATH.")
        except _sp.TimeoutExpired:
            raise ToolError("git command timed out.")

    # -- write tools ------------------------------------------------------------------
    def _tool_write_file(self, args):
        target = self._resolve(args["path"])
        content = args.get("content", "")
        old = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
        self._snapshot(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        diff = ""
        if old:
            diff = "\n".join(difflib.unified_diff(
                old.splitlines(), content.splitlines(),
                fromfile=str(args["path"]), tofile=str(args["path"]), lineterm=""))
        rel = target.relative_to(self.workspace) if not self.allow_outside else target
        return f"Wrote {rel} ({len(content)} chars).", {"diff": diff, "path": str(rel)}

    def _tool_edit_file(self, args):
        target = self._resolve(args["path"])
        if not target.exists():
            raise ToolError(f"file not found: {args['path']} — use write_file to create it.")
        text = target.read_text(encoding="utf-8", errors="strict")
        # multi-edit mode: list of {old_text, new_text}
        if "edits" in args and args["edits"]:
            edits = args["edits"]
            original = text
            for i, ed in enumerate(edits, 1):
                old = ed.get("old_text")
                new = ed.get("new_text")
                if old is None:
                    raise ToolError(f"edit {i} is missing 'old_text'.")
                if text.count(old) == 0:
                    raise ToolError(
                        f"edit {i}: old_text not found in {args['path']}. "
                        "Read the file again and copy exact text.")
                if text.count(old) > 1:
                    raise ToolError(
                        f"edit {i}: old_text appears {text.count(old)} times — "
                        "include more surrounding context to make it unique.")
                text = text.replace(old, new, 1)
            self._snapshot(target)
            target.write_text(text, encoding="utf-8")
            diff = "\n".join(difflib.unified_diff(
                original.splitlines(), text.splitlines(),
                fromfile=str(args["path"]), tofile=str(args["path"]), lineterm=""))
            rel = target.relative_to(self.workspace) if not self.allow_outside else target
            return f"Applied {len(edits)} edits to {rel}.", {"diff": diff, "path": str(rel)}
        # single-edit mode
        old_text, new_text = args["old_text"], args["new_text"]
        count = text.count(old_text)
        if count == 0:
            raise ToolError(
                "old_text not found in file. Read the file again and copy the "
                "exact text (including indentation) before editing.")
        if count > 1:
            raise ToolError(
                f"old_text appears {count} times — make it unique by including "
                "more surrounding context.")
        self._snapshot(target)
        new = text.replace(old_text, new_text, 1)
        target.write_text(new, encoding="utf-8")
        diff = "\n".join(difflib.unified_diff(
            text.splitlines(), new.splitlines(),
            fromfile=str(args["path"]), tofile=str(args["path"]), lineterm=""))
        rel = target.relative_to(self.workspace) if not self.allow_outside else target
        return f"Edited {rel}.", {"diff": diff, "path": str(rel)}

    # -- apply_patch (multi-file unified-diff-style atomic edit) -------------------
    def _tool_apply_patch(self, args):
        patch = args["patch"]
        if "*** Begin Patch" not in patch or "*** End Patch" not in patch:
            raise ToolError(
                "apply_patch expects '*** Begin Patch' ... '*** End Patch' markers.")
        body = patch.split("*** Begin Patch", 1)[1].split("*** End Patch", 1)[0]
        # Split into per-file sections, keeping the marker so we know add vs update
        sections = re.split(r"\*\*\* (Update|Add) File: ", body)
        # sections: [preamble, kind, path+body, kind, path+body, ...]
        plans: list[tuple[Path, bool, str]] = []  # (path, is_add, body_text)
        for k in range(1, len(sections) - 1, 2):
            kind = sections[k]            # "Update" or "Add"
            chunk = sections[k + 1]
            lines = chunk.splitlines()
            path_str = lines[0].strip() if lines else ""
            fpath = self._resolve(path_str)
            body_text = "\n".join(lines[1:])
            plans.append((fpath, kind == "Add", body_text))
        if not plans:
            raise ToolError("patch contained no file sections.")
        files_changed: list[str] = []
        all_diffs: list[str] = []
        # Validate + compute new contents (all or nothing)
        new_contents: dict[Path, str] = {}
        old_contents: dict[Path, str] = {}
        for fpath, is_add, body_text in plans:
            if is_add:
                if fpath.exists():
                    raise ToolError(f"cannot Add File {fpath} — it already exists.")
                add_lines = [l[1:] for l in body_text.splitlines() if l.startswith("+")]
                new_contents[fpath] = "\n".join(add_lines) + "\n"
                old_contents[fpath] = ""
            else:
                if not fpath.exists():
                    raise ToolError(f"cannot Update File {fpath} — file not found.")
                old = fpath.read_text(encoding="utf-8", errors="replace")
                old_contents[fpath] = old
                new_text, err = self._apply_hunks(old, body_text.splitlines(), str(fpath))
                if err:
                    raise ToolError(err)
                new_contents[fpath] = new_text
        # Snapshot + write
        for fpath in new_contents:
            self._snapshot(fpath)
        for fpath, new in new_contents.items():
            fpath.parent.mkdir(parents=True, exist_ok=True)
            fpath.write_text(new, encoding="utf-8")
            rel = fpath.relative_to(self.workspace) if not self.allow_outside else fpath
            files_changed.append(str(rel))
            diff = "\n".join(difflib.unified_diff(
                old_contents[fpath].splitlines(), new.splitlines(),
                fromfile=str(rel), tofile=str(rel), lineterm=""))
            all_diffs.append(diff)
        return (f"Applied patch — {len(files_changed)} file(s) changed: "
                + ", ".join(files_changed)), {"diff": "\n".join(all_diffs), "files": files_changed}

    def _apply_hunks(self, text: str, hunk_lines: list[str], rel_path: str):
        """Apply @@ hunks (unified-diff style) to text. Returns (new_text, error)."""
        lines = text.splitlines()
        hunks: list[tuple[int, list[str]]] = []  # (start_index, lines)
        i = 0
        while i < len(hunk_lines):
            line = hunk_lines[i]
            if line.startswith("@@"):
                m = re.search(r"@@ -\d+(?:[,.]\d+)? \+(\d+)(?:[,.]\d+)? @@", line)
                if not m:
                    return text, f"bad hunk header in {rel_path}: {line!r}"
                start = int(m.group(1)) - 1  # 0-based
                hunk: list[str] = []
                i += 1
                while i < len(hunk_lines) and not hunk_lines[i].startswith("@@"):
                    hunk.append(hunk_lines[i])
                    i += 1
                hunks.append((start, hunk))
            else:
                i += 1
        if not hunks:
            return text, f"no @@ hunks found for {rel_path}."
        result = lines[:]
        # Apply hunks in reverse order so line indices stay valid
        for start, hunk in sorted(hunks, key=lambda h: h[0], reverse=True):
            new_block: list[str] = []
            remove_count = 0
            for hline in hunk:
                if hline.startswith("-"):
                    remove_count += 1
                elif hline.startswith("+"):
                    new_block.append(hline[1:])
                elif hline.startswith(" ") or hline == "":
                    new_block.append(hline[1:] if hline else "")
                elif hline.startswith("\\"):
                    pass  # "\ No newline at end of file" marker
                else:
                    return text, f"bad hunk line in {rel_path}: {hline!r}"
            # Validate context + removed lines match original
            for k, hline in enumerate(hunk):
                if hline.startswith(" ") or hline.startswith("-"):
                    orig_line = hline[1:] if hline else ""
                    if start + k >= len(result):
                        return text, f"hunk goes past end of file in {rel_path}."
                    if result[start + k] != orig_line:
                        return text, (f"hunk context mismatch in {rel_path} at line "
                                      f"{start + k + 1}: expected "
                                      f"{result[start + k]!r}, got {orig_line!r}.")
            result[start:start + remove_count] = new_block
        trailing = "\n" if (text.endswith("\n") or not text) else ""
        return "\n".join(result) + trailing, None

    # -- shell / network ---------------------------------------------------------------
    def _tool_bash(self, args):
        command = args.get("command", "")
        timeout = int(args.get("timeout") or self.bash_timeout)
        try:
            proc = subprocess.run(
                command, shell=True, cwd=str(self.workspace),
                capture_output=True, text=True, timeout=timeout,
                encoding="utf-8", errors="replace",
                env={**os.environ, "TERM": "dumb", "NO_COLOR": "1"})
        except subprocess.TimeoutExpired as exc:
            out = ((exc.stdout or b"").decode("utf-8", "replace")
                   if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
            raise ToolError(f"command timed out after {timeout}s.\n{_truncate(out)}")
        body = (proc.stdout or "") + (proc.stderr or "")
        status = f"exit code {proc.returncode}"
        return _truncate(f"$ {command}\n{status}\n{body.strip()}"), {"exit_code": proc.returncode}

    def _tool_bash_run(self, args):
        """Start a command in the background, return a job id immediately."""
        command = args.get("command", "")
        job_id = "job_" + uuid.uuid4().hex[:8]
        entry: dict = {
            "id": job_id, "command": command, "proc": None,
            "read": 0, "exit_code": None, "done": False,
            "output_file": self.workspace / ".nova" / "jobs" / (job_id + ".log"),
        }
        entry["output_file"].parent.mkdir(parents=True, exist_ok=True)
        fh = open(entry["output_file"], "wb")
        try:
            proc = subprocess.Popen(
                command, shell=True, cwd=str(self.workspace),
                stdout=fh, stderr=subprocess.STDOUT,
                env={**os.environ, "TERM": "dumb", "NO_COLOR": "1"})
        except OSError as exc:
            fh.close()
            raise ToolError(f"could not start background command: {exc}")
        entry["proc"] = proc
        entry["fh"] = fh
        def _waiter():
            proc.wait()
            try:
                fh.close()
            except OSError:
                pass
            entry["done"] = True
            entry["exit_code"] = proc.returncode
        entry["thread"] = threading.Thread(target=_waiter, daemon=True)
        entry["thread"].start()
        with self._job_lock:
            self._jobs[job_id] = entry
        return (f"started background job {job_id} for: {command}\n"
                "call bash_poll with this job_id to check progress."), {}

    def _tool_bash_poll(self, args):
        job_id = args.get("job_id", "")
        wait = float(args.get("timeout") or 10)
        with self._job_lock:
            entry = self._jobs.get(job_id)
        if entry is None:
            raise ToolError(f"unknown job id: {job_id}. Start one with bash_run.")
        # wait up to 'wait' seconds for completion
        proc = entry["proc"]
        deadline = time.time() + wait
        while time.time() < deadline and not entry["done"]:
            time.sleep(0.2)
        # read new bytes since last read
        try:
            size = entry["output_file"].stat().st_size
        except OSError:
            size = 0
        with open(entry["output_file"], "rb") as f:
            f.seek(entry["read"])
            chunk = f.read(size - entry["read"])
            entry["read"] = size
        new_text = chunk.decode("utf-8", "replace")
        still = not entry["done"]
        lines = [f"job {job_id}: {'running' if still else 'finished'}"]
        if entry["exit_code"] is not None:
            lines.append(f"exit code: {entry['exit_code']}")
        if new_text:
            lines.append(_truncate(new_text.strip(), 12000))
        else:
            lines.append("(no new output)")
        return "\n".join(lines), {"running": still, "exit_code": entry["exit_code"]}

    def _tool_fetch_url(self, args):
        url = args["url"]
        max_chars = int(args.get("max_chars") or 8000)
        req = urllib.request.Request(url, headers={"User-Agent": "NovaCode/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read(max_chars * 2).decode("utf-8", "replace")
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
            raise ToolError(f"fetch failed for {url}: {exc}")
        text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n\n", text)
        return _truncate(text.strip(), max_chars), {}

    def _tool_web_search(self, args):
        """Search via DuckDuckGo HTML (no API key). Pure stdlib."""
        query = args.get("query", "").strip()
        if not query:
            raise ToolError("web_search needs a query.")
        max_results = int(args.get("max_results") or 5)
        params = urllib.parse.urlencode({"q": query, "kl": "us-en"})
        url = f"https://html.duckduckgo.com/html/?{params}"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (compatible; NovaCode/0.1)",
            "Accept": "text/html"})
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                html = resp.read(400_000).decode("utf-8", "replace")
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
            raise ToolError(f"web search failed for {query!r}: {exc}")
        results = self._parse_ddg(html, max_results)
        if not results:
            return f"No results found for: {query}", {}
        lines = [f"Search results for: {query}"]
        for i, r in enumerate(results, 1):
            lines.append(f"\n{i}. {r['title']}")
            lines.append(f"   {r['url']}")
            if r.get("snippet"):
                lines.append(f"   {r['snippet']}")
        return "\n".join(lines), {}

    @staticmethod
    def _parse_ddg(html: str, max_results: int) -> list[dict]:
        """Parse DuckDuckGo HTML results."""
        results = []
        # result blocks: <a class="result__a" href="...">title</a> ... <a class="result__snippet"...>snippet</a>
        blocks = re.split(r'<a[^>]+class="result__a"', html)
        for block in blocks[1:]:
            if len(results) >= max_results:
                break
            m_title = re.search(r">(.*?)</a>", block, re.S)
            m_url = re.search(r'href="([^"]+)"', block)
            title = re.sub(r"<[^>]+>", "", m_title.group(1)).strip() if m_title else ""
            url = m_url.group(1) if m_url else ""
            # DDG wraps urls in a redirect; decode
            if "uddg=" in url:
                url = urllib.parse.unquote(url.split("uddg=")[1].split("&")[0])
            # snippet: next result__snippet anchor
            m_snip = re.search(
                r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S)
            snippet = re.sub(r"<[^>]+>", "", m_snip.group(1)).strip() if m_snip else ""
            if title and url:
                results.append({"title": title, "url": url, "snippet": snippet})
        return results

    # -- GitHub CLI (gh) tools -------------------------------------------------------
    def _run_gh(self, cmd: list[str]) -> tuple[str, dict]:
        try:
            proc = subprocess.run(["gh", *cmd],
                                  capture_output=True, text=True, timeout=60,
                                  encoding="utf-8", errors="replace",
                                  cwd=str(self.workspace))
        except FileNotFoundError:
            raise ToolError("gh CLI is not installed or not on PATH. "
                            "Install from https://cli.github.com")
        except subprocess.TimeoutExpired:
            raise ToolError("gh command timed out.")
        out = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0:
            raise ToolError(_truncate(out.strip() or "gh command failed"))
        return _truncate(out.strip() or "(no output)"), {"exit_code": 0}

    def _tool_gh_pr_create(self, args):
        cmd = ["pr", "create", "--title", args["title"]]
        if args.get("body"):
            cmd += ["--body", args["body"]]
        if args.get("base"):
            cmd += ["--base", args["base"]]
        if args.get("head"):
            cmd += ["--head", args["head"]]
        if args.get("draft"):
            cmd.append("--draft")
        return self._run_gh(cmd)

    def _tool_gh_pr_view(self, args):
        return self._run_gh(["pr", "view", str(args["number"])])

    def _tool_gh_issue_view(self, args):
        return self._run_gh(["issue", "view", str(args["number"])])

    def _tool_gh_run(self, args):
        if args.get("list") or not args.get("workflow"):
            return self._run_gh(["run", "list", "--limit", "10"])
        cmd = ["run", "run", args["workflow"]]
        if args.get("status"):
            cmd += ["--status", args["status"]]
        return self._run_gh(cmd)

    # -- git worktree tools ----------------------------------------------------------
    def _tool_worktree_create(self, args):
        wt_path = self._resolve(args["path"])
        branch = args.get("branch", "")
        cmd = ["worktree", "add", "-b", str(wt_path)] if branch else ["worktree", "add", str(wt_path)]
        if branch:
            cmd = ["worktree", "add", "-b", branch, str(wt_path)]
        else:
            cmd = ["worktree", "add", str(wt_path)]
        out, _ = self._run_git(cmd)
        return out, {"path": str(wt_path)}

    def _tool_worktree_list(self, args):
        out, _ = self._run_git(["worktree", "list", "--porcelain"])
        return out, {}

    def _tool_worktree_remove(self, args):
        wt_path = self._resolve(args["path"])
        # force-remove the worktree directory
        self._run_git(["worktree", "remove", "--force", str(wt_path)])
        return f"Removed worktree {wt_path}", {}

    # -- auto-verification tool -------------------------------------------------------
    def _tool_verify(self, args):
        from nova.autoverify import verify_after_changes
        timeout = int(args.get("timeout") or 120)
        result = verify_after_changes(
            self.workspace, changed_files=None, timeout=timeout)
        self._last_verify = result
        return result.summary(), {"passed": result.passed}

    # -- notebook (.ipynb) tools ------------------------------------------------------
    def _load_nb(self, path: Path) -> dict:
        try:
            nb = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise ToolError(f"could not read notebook {path}: {exc}")
        if not isinstance(nb, dict) or "cells" not in nb:
            raise ToolError(f"{path} is not a valid .ipynb notebook.")
        return nb

    def _save_nb(self, path: Path, nb: dict):
        path.write_text(json.dumps(nb, indent=1, ensure_ascii=False), encoding="utf-8")

    def _tool_read_notebook(self, args):
        target = self._resolve(args["path"])
        if not target.exists():
            raise ToolError(f"notebook not found: {args['path']}")
        if target.suffix.lower() != ".ipynb":
            raise ToolError(f"{args['path']} is not a .ipynb notebook.")
        nb = self._load_nb(target)
        lines = [f"Notebook: {args['path']}  (nbformat {nb.get('nbformat', '?')})"]
        for i, cell in enumerate(nb.get("cells", [])):
            ctype = cell.get("cell_type", "?")
            src = cell.get("source", "")
            if isinstance(src, list):
                src = "".join(src)
            first = src.strip().splitlines()[0] if src.strip() else "(empty)"
            lines.append(f"\n[{i}] {ctype}: {first[:80]}")
            if ctype == "code" and cell.get("outputs"):
                lines.append(f"    outputs: {len(cell['outputs'])}")
        return "\n".join(lines), {}

    def _tool_edit_notebook(self, args):
        target = self._resolve(args["path"])
        if not target.exists():
            raise ToolError(f"notebook not found: {args['path']}")
        if target.suffix.lower() != ".ipynb":
            raise ToolError(f"{args['path']} is not a .ipynb notebook.")
        nb = self._load_nb(target)
        cells = nb.get("cells", [])
        idx = int(args["cell_index"])
        if not 0 <= idx < len(cells):
            raise ToolError(f"cell_index {idx} out of range (0..{len(cells) - 1}).")
        self._snapshot(target)
        cells[idx]["source"] = args.get("new_source", "")
        self._save_nb(target, nb)
        return f"Updated cell {idx} of {args['path']}.", {}
