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
import time
import urllib.error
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
            "Replace an exact, unique string in an existing file. "
            "old_text must match exactly once.",
            {"path": {"type": "string"},
             "old_text": {"type": "string"},
             "new_text": {"type": "string"}},
            ["path", "old_text", "new_text"]),
    _schema("bash",
            "Run a shell command in the workspace and return stdout+stderr. "
            "Use for tests, builds, git, package managers. Keep commands "
            "focused; prefer dedicated tools for file ops.",
            {"command": {"type": "string"},
             "timeout": {"type": "integer", "description": "Seconds, default 120"}},
            ["command"]),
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
    _schema("git_diff",
            "Shortcut for `git diff` (optionally staged, optionally one path).",
            {"staged": {"type": "boolean"},
             "path": {"type": "string"}},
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


class ToolRunner:
    def __init__(self, workspace: Path, permissions: PermissionManager,
                 bash_timeout: int = 120, allow_outside: bool = False,
                 mcp_manager=None):
        self.workspace = workspace.resolve()
        self.permissions = permissions
        self.bash_timeout = bash_timeout
        self.allow_outside = allow_outside
        self.mcp_manager = mcp_manager
        self.todos: list[dict] = []
        self._checkpoint_dir: Path | None = None
        self._checkpoint_manifest: list[dict] = []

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
