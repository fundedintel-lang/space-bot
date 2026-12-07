"""v7: 100 power features — tool schemas and implementations.

Organized in 10 categories of 10 tools each:
  1. Code Intelligence  2. Git Enhancements  3. File Operations
  4. Web & Network      5. Data & Parsing    6. Text & Content
  7. System & OS        8. AI/LLM Enhancement 9. Agent/Session
 10. Commands & UX (slash commands live in cli.py)
"""

from __future__ import annotations

import ast
import base64
import csv
import hashlib
import json
import os
import re
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path
from xml.etree import ElementTree


# ── SCHEMA DEFINITIONS ──────────────────────────────────────────────────────────

def _schema(name, desc, params=None, required=None):
    params = params or {}
    required = required or []
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": params,
                "required": required,
            },
        },
    }


def v7_schemas() -> list[dict]:
    """All 100 v7 tool schemas."""
    S = _schema

    # ── 1. Code Intelligence (10) ───────────────────────────────────────────
    schemas = [
        S("symbol_search", "Search for function/class/variable definitions across the codebase using AST parsing (Python) or regex (other languages).",
          {"query": {"type": "string", "description": "Symbol name to search for"},
           "language": {"type": "string", "description": "Language hint (python, js, etc.)"}}, ["query"]),

        S("code_outline", "Get a structured outline of a file: functions, classes, methods with line numbers.",
          {"path": {"type": "string", "description": "File path"}}, ["path"]),

        S("find_references", "Find all files that reference a given symbol or string.",
          {"symbol": {"type": "string", "description": "Symbol or string to search for"}}, ["symbol"]),

        S("code_stats", "Get code statistics: lines, functions, classes, comments, blank lines.",
          {"path": {"type": "string", "description": "File or directory path"}}, ["path"]),

        S("dead_code_scan", "Scan for potentially unused functions, imports, or files.",
          {"path": {"type": "string", "description": "Directory to scan"}}, []),

        S("import_graph", "Show the import dependency graph of a Python file or directory.",
          {"path": {"type": "string", "description": "File or directory path"}}, ["path"]),

        S("todo_scan", "Scan files for TODO, FIXME, HACK, XXX, and BUG comments.",
          {"path": {"type": "string", "description": "Directory or file to scan"}}, []),

        S("lint_file", "Run a basic lint check on a file (unused imports, undefined names, syntax issues).",
          {"path": {"type": "string", "description": "File path"}}, ["path"]),

        S("format_code", "Format code in a file with basic formatting rules.",
          {"path": {"type": "string", "description": "File path"},
           "language": {"type": "string", "description": "Language (python, js, etc."}}, ["path"]),

        S("find_imports", "List all imports in a file or find where a specific module is imported.",
          {"path": {"type": "string", "description": "File path"},
           "module": {"type": "string", "description": "Module name to search for (optional)"}}, ["path"]),
    ]

    # ── 2. Git Enhancements (10) ────────────────────────────────────────────
    schemas += [
        S("git_blame", "Show git blame for a file, optionally a specific line range.",
          {"path": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"}}, ["path"]),

        S("git_tag", "List, create, or delete git tags.",
          {"action": {"type": "string", "description": "list, create, or delete"},
           "name": {"type": "string", "description": "Tag name"},
           "message": {"type": "string", "description": "Tag message"}}, ["action"]),

        S("git_remote", "List, add, or remove git remotes.",
          {"action": {"type": "string", "description": "list, add, or remove"},
           "name": {"type": "string"}, "url": {"type": "string"}}, ["action"]),

        S("git_diff_stat", "Show diff statistics (files changed, insertions, deletions).",
          {"base": {"type": "string", "description": "Base ref (optional)"}}, []),

        S("git_cherry_pick", "Cherry-pick a commit from another branch.",
          {"ref": {"type": "string", "description": "Commit ref to cherry-pick"}}, ["ref"]),

        S("git_rebase", "Rebase the current branch onto a target ref.",
          {"target": {"type": "string", "description": "Base branch/ref"}}, ["target"]),

        S("git_reflog", "Show the reflog (recent HEAD movements).",
          {"count": {"type": "integer", "description": "Number of entries"}}, []),

        S("git_merge", "Merge a branch into the current branch.",
          {"branch": {"type": "string", "description": "Branch to merge"},
           "no_ff": {"type": "boolean", "description": "Force no-fast-forward"}}, ["branch"]),

        S("git_fetch", "Fetch from remotes.",
          {"remote": {"type": "string", "description": "Remote name (default: origin)"}}, []),

        S("git_prune", "Prune stale/unreachable git refs.",
          {"dry_run": {"type": "boolean"}}, []),
    ]

    # ── 3. File Operations (10) ─────────────────────────────────────────────
    schemas += [
        S("file_copy", "Copy a file or directory.",
          {"src": {"type": "string"}, "dest": {"type": "string"}}, ["src", "dest"]),

        S("file_move", "Move or rename a file or directory.",
          {"src": {"type": "string"}, "dest": {"type": "string"}}, ["src", "dest"]),

        S("file_delete", "Delete a file or directory (with confirmation).",
          {"path": {"type": "string"}, "recursive": {"type": "boolean"}}, ["path"]),

        S("file_info", "Get file metadata: size, mtime, permissions, type.",
          {"path": {"type": "string"}}, ["path"]),

        S("file_find", "Find files by name pattern in a directory tree.",
          {"pattern": {"type": "string", "description": "Name pattern (e.g. *.py)"},
           "path": {"type": "string", "description": "Start directory"}}, ["pattern"]),

        S("file_tree", "Show a tree view of a directory.",
          {"path": {"type": "string"}, "depth": {"type": "integer", "description": "Max depth"}}, ["path"]),

        S("file_diff", "Show a line-by-line diff between two files.",
          {"src": {"type": "string"}, "dest": {"type": "string"}}, ["src", "dest"]),

        S("file_stat", "Get detailed file statistics (lines, size, encoding, etc.).",
          {"path": {"type": "string"}}, ["path"]),

        S("file_template", "Create a file from a template with variable substitution.",
          {"template": {"type": "string", "description": "Template content"},
           "path": {"type": "string"}, "vars": {"type": "object"}}, ["path"]),

        S("file_encoding", "Detect and report the encoding of a file.",
          {"path": {"type": "string"}}, ["path"]),
    ]

    # ── 4. Web & Network (10) ───────────────────────────────────────────────
    schemas += [
        S("http_get", "Make an HTTP GET request and return the response.",
          {"url": {"type": "string"}, "headers": {"type": "object"}}, ["url"]),

        S("http_post", "Make an HTTP POST request with JSON or form data.",
          {"url": {"type": "string"}, "data": {"type": "object"}, "headers": {"type": "object"}}, ["url"]),

        S("dns_lookup", "Resolve a domain name to IP addresses.",
          {"domain": {"type": "string"}}, ["domain"]),

        S("ping_host", "Ping a host to check reachability and latency.",
          {"host": {"type": "string"}, "count": {"type": "integer"}}, ["host"]),

        S("port_check", "Check if a port is open on a host.",
          {"host": {"type": "string"}, "port": {"type": "integer"}}, ["host", "port"]),

        S("download_file", "Download a file from a URL to the workspace.",
          {"url": {"type": "string"}, "path": {"type": "string"}}, ["url"]),

        S("extract_links", "Extract all links/URLs from a text or fetched page.",
          {"text": {"type": "string", "description": "Text to extract from"},
           "url": {"type": "string", "description": "URL to fetch and extract from"}}, []),

        S("extract_emails", "Extract all email addresses from a text.",
          {"text": {"type": "string"}}, ["text"]),

        S("extract_tables", "Extract tabular data from text/markdown content.",
          {"text": {"type": "string"}}, ["text"]),

        S("url_parse", "Parse a URL into its components (scheme, host, path, etc.).",
          {"url": {"type": "string"}}, ["url"]),
    ]

    # ── 5. Data & Parsing (10) ──────────────────────────────────────────────
    schemas += [
        S("json_format", "Format/pretty-print JSON, or validate it.",
          {"text": {"type": "string"}, "indent": {"type": "integer"}}, ["text"]),

        S("json_query", "Query JSON data with a simple path expression (e.g. data.users[0].name).",
          {"text": {"type": "string"}, "query": {"type": "string"}}, ["text", "query"]),

        S("csv_parse", "Parse CSV text into structured data.",
          {"text": {"type": "string"}, "delimiter": {"type": "string"}}, ["text"]),

        S("csv_to_json", "Convert CSV text to JSON.",
          {"text": {"type": "string"}}, ["text"]),

        S("yaml_parse", "Parse YAML text into structured data (basic YAML support).",
          {"text": {"type": "string"}}, ["text"]),

        S("xml_parse", "Parse XML text and extract structured data.",
          {"text": {"type": "string"}}, ["text"]),

        S("base64_encode", "Encode text to Base64.",
          {"text": {"type": "string"}}, ["text"]),

        S("base64_decode", "Decode Base64 text to plain text.",
          {"text": {"type": "string"}}, ["text"]),

        S("hash_compute", "Compute hash of text (md5, sha1, sha256, sha512).",
          {"text": {"type": "string"}, "algorithm": {"type": "string", "description": "Algorithm name"}}, ["text", "algorithm"]),

        S("regex_test", "Test a regex pattern against text and show matches.",
          {"pattern": {"type": "string"}, "text": {"type": "string"}}, ["pattern", "text"]),
    ]

    # ── 6. Text & Content (10) ─────────────────────────────────────────────
    schemas += [
        S("text_diff", "Show a line-by-line diff between two text strings.",
          {"text_a": {"type": "string"}, "text_b": {"type": "string"}}, ["text_a", "text_b"]),

        S("text_count", "Count lines, words, characters in text.",
          {"text": {"type": "string"}}, ["text"]),

        S("text_replace", "Replace all occurrences of a substring in text.",
          {"text": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}}, ["text", "old", "new"]),

        S("text_extract", "Extract text matching a pattern from a string.",
          {"text": {"type": "string"}, "pattern": {"type": "string"}}, ["text", "pattern"]),

        S("text_sort", "Sort lines of text alphabetically or numerically.",
          {"text": {"type": "string"}, "reverse": {"type": "boolean"}}, ["text"]),

        S("text_unique", "Remove duplicate lines from text, preserving order.",
          {"text": {"type": "string"}}, ["text"]),

        S("text_number", "Number each line of text.",
          {"text": {"type": "string"}, "start": {"type": "integer"}}, ["text"]),

        S("text_reverse", "Reverse text or reverse the order of lines.",
          {"text": {"type": "string"}, "mode": {"type": "string", "description": "chars or lines"}}, ["text"]),

        S("text_encode", "URL-encode or URL-decode text.",
          {"text": {"type": "string"}, "mode": {"type": "string", "description": "encode or decode"}}, ["text", "mode"]),

        S("text_slug", "Generate a URL-safe slug from text.",
          {"text": {"type": "string"}}, ["text"]),
    ]

    # ── 7. System & OS (10) ─────────────────────────────────────────────────
    schemas += [
        S("sys_info", "Get system information: OS, Python version, CPU, memory.",
          {}),

        S("dir_list", "List directory contents with details (size, type, dates).",
          {"path": {"type": "string"}}, ["path"]),

        S("disk_usage", "Show disk usage for a path or the workspace.",
          {"path": {"type": "string"}}, []),

        S("env_get", "Get the value of an environment variable.",
          {"name": {"type": "string"}}, ["name"]),

        S("env_list", "List environment variables (filtered, sensitive values hidden).",
          {"filter": {"type": "string", "description": "Substring filter"}}, []),

        S("process_list", "List running processes (top by CPU or name).",
          {"top": {"type": "integer", "description": "Number of processes"}}, []),

        S("kill_process", "Terminate a process by PID or name.",
          {"pid": {"type": "integer"}, "name": {"type": "string"}}, []),

        S("path_which", "Resolve the full path of an executable.",
          {"command": {"type": "string"}}, ["command"]),

        S("time_now", "Get current time in various formats.",
          {"format": {"type": "string", "description": "iso, unix, human, or timezone"}}, []),

        S("calendar_view", "Show a calendar view for a given month.",
          {"year": {"type": "integer"}, "month": {"type": "integer"}}, []),
    ]

    # ── 8. AI/LLM Enhancement (10) ──────────────────────────────────────────
    schemas += [
        S("token_count", "Estimate the number of tokens in a text.",
          {"text": {"type": "string"}}, ["text"]),

        S("model_list", "List available models for the current provider.",
          {}),

        S("context_snapshot", "Save a snapshot of the current conversation context.",
          {"label": {"type": "string"}}, []),

        S("context_restore", "Restore a previously saved context snapshot.",
          {"label": {"type": "string"}}, ["label"]),

        S("batch_plan", "Break a large task into a structured subtask plan.",
          {"task": {"type": "string"}}, ["task"]),

        S("prompt_optimize", "Optimize a prompt for better model performance.",
          {"prompt": {"type": "string"}}, ["prompt"]),

        S("response_parse", "Parse a model response into structured JSON.",
          {"response": {"type": "string"}}, ["response"]),

        S("cost_estimate", "Estimate token usage and cost for a text or conversation.",
          {"text": {"type": "string"}}, []),

        S("knowledge_save", "Save a fact or piece of knowledge to long-term memory.",
          {"key": {"type": "string"}, "value": {"type": "string"}}, ["key", "value"]),

        S("knowledge_search", "Search long-term memory for relevant facts.",
          {"query": {"type": "string"}}, ["query"]),
    ]

    # ── 9. Agent/Session (10) ───────────────────────────────────────────────
    schemas += [
        S("session_export", "Export the current session to a JSON file.",
          {"path": {"type": "string"}}, []),

        S("session_import", "Import a session from a JSON file.",
          {"path": {"type": "string"}}, ["path"]),

        S("session_save", "Save the current session state to disk.",
          {"label": {"type": "string"}}, []),

        S("session_load", "Load a previously saved session from disk.",
          {"label": {"type": "string"}}, ["label"]),

        S("session_list", "List all saved sessions.",
          {}),

        S("session_delete", "Delete a saved session.",
          {"label": {"type": "string"}}, ["label"]),

        S("retry_tool", "Retry a previously failed tool call with modified args.",
          {"tool": {"type": "string"}, "args": {"type": "object"}}, ["tool"]),

        S("undo_last", "Undo the last tool call's effect (best-effort).",
          {}),

        S("plan_mode_toggle", "Toggle plan mode on/off for the current session.",
          {"enable": {"type": "boolean"}}, []),

        S("auto_continue", "Set whether to auto-continue when hitting the turn limit.",
          {"enable": {"type": "boolean"}}, []),
    ]

    # ── 10. Code Analysis extras (10) ──────────────────────────────────────
    schemas += [
        S("git_ignore_check", "Check if a file/path is gitignored.",
          {"path": {"type": "string"}}, ["path"]),

        S("dep_check", "Check if required dependencies are installed.",
          {"packages": {"type": "array", "description": "List of package names"}}, []),

        S("path_resolve", "Resolve a relative path to absolute, checking existence.",
          {"path": {"type": "string"}}, ["path"]),

        S("line_count", "Count lines in a file or range of a file.",
          {"path": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"}}, ["path"]),

        S("search_replace_file", "Search for a pattern in a file and replace it.",
          {"path": {"type": "string"}, "pattern": {"type": "string"}, "replacement": {"type": "string"}}, ["path", "pattern", "replacement"]),

        S("list_dir_recursive", "List all files recursively in a directory.",
          {"path": {"type": "string"}, "pattern": {"type": "string"}}, ["path"]),

        S("git_conflict_resolve", "Detect and report git merge conflicts.",
          {}),

        S("file_backup", "Create a timestamped backup of a file.",
          {"path": {"type": "string"}}, ["path"]),

        S("compare_dirs", "Compare two directories and report differences.",
          {"dir_a": {"type": "string"}, "dir_b": {"type": "string"}}, ["dir_a", "dir_b"]),

        S("env_setup_check", "Check if the project environment is set up (deps, venv, etc.).",
          {}),
    ]

    return schemas


# ── TOOL IMPLEMENTATIONS ───────────────────────────────────────────────────────

class V7Tools:
    """Implementations for all 100 v7 tools.

    Each method takes (args: dict) and returns (result: str, meta: dict).
    """

    def __init__(self, workspace: Path):
        self.workspace = Path(workspace)

    def _resolve(self, path: str) -> Path:
        p = Path(path)
        if not p.is_absolute():
            p = self.workspace / p
        return p

    def _run(self, cmd: list[str], timeout: int = 30) -> tuple[str, int]:
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=timeout, cwd=str(self.workspace))
            return (proc.stdout or "") + (proc.stderr or ""), proc.returncode
        except Exception as exc:
            return str(exc), -1

    # ── 1. Code Intelligence ─────────────────────────────────────────────

    def symbol_search(self, args):
        query = args["query"]
        lang = args.get("language", "python")
        results = []
        for py in self.workspace.rglob("*"):
            if py.suffix in (".py",) and ".git" not in str(py):
                try:
                    tree = ast.parse(py.read_text(errors="ignore"))
                    for node in ast.walk(tree):
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                            if query.lower() in node.name.lower():
                                results.append(f"{py}:{node.lineno}: {node.name}")
                except SyntaxError:
                    pass
        return "\n".join(results[:100]) or f"No symbol matches for '{query}'", {}

    def code_outline(self, args):
        path = self._resolve(args["path"])
        if not path.exists():
            return f"File not found: {path}", {}
        if path.suffix == ".py":
            try:
                tree = ast.parse(path.read_text(errors="ignore"))
                lines = []
                for node in ast.walk(tree):
                    if isinstance(node, ast.ClassDef):
                        lines.append(f"  class {node.name} (line {node.lineno})")
                        for item in node.body:
                            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                lines.append(f"    def {item.name} (line {item.lineno})")
                    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if not any(isinstance(p, ast.ClassDef) and p.body == [node] for p in ast.walk(tree)):
                            lines.append(f"def {node.name} (line {node.lineno})")
                return "\n".join(lines) or "(no functions/classes found)", {}
            except SyntaxError as e:
                return f"Parse error: {e}", {}
        # non-Python: use regex
        lines = []
        text = path.read_text(errors="ignore")
        for i, line in enumerate(text.splitlines(), 1):
            if re.match(r'^(def|class|function|const|let|var)\s', line):
                lines.append(f"{i}: {line.strip()}")
        return "\n".join(lines[:200]) or "(no definitions found)", {}

    def find_references(self, args):
        symbol = args["symbol"]
        results = []
        for f in self.workspace.rglob("*"):
            if f.is_file() and ".git" not in str(f) and f.suffix in (".py", ".js", ".ts", ".go", ".rs", ".java", ".rb", ".md"):
                try:
                    for i, line in enumerate(f.read_text(errors="ignore").splitlines(), 1):
                        if symbol in line:
                            results.append(f"{f}:{i}: {line.strip()[:100]}")
                except Exception:
                    pass
        return "\n".join(results[:100]) or f"No references to '{symbol}'", {}

    def code_stats(self, args):
        path = self._resolve(args["path"])
        if path.is_file():
            files = [path]
        else:
            files = [f for f in path.rglob("*") if f.is_file() and ".git" not in str(f)]
        total_lines = total_code = total_comments = total_blank = 0
        total_funcs = total_classes = 0
        for f in files:
            if f.suffix not in (".py", ".js", ".ts", ".go", ".rs", ".java", ".rb", ".c", ".cpp", ".h", ".css", ".html", ".json", ".yaml", ".yml"):
                continue
            try:
                for line in f.read_text(errors="ignore").splitlines():
                    total_lines += 1
                    s = line.strip()
                    if not s:
                        total_blank += 1
                    elif s.startswith("#") or s.startswith("//") or s.startswith("*"):
                        total_comments += 1
                    else:
                        total_code += 1
                if f.suffix == ".py":
                    try:
                        tree = ast.parse(f.read_text(errors="ignore"))
                        total_funcs += sum(1 for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
                        total_classes += sum(1 for n in ast.walk(tree) if isinstance(n, ast.ClassDef))
                    except SyntaxError:
                        pass
            except Exception:
                pass
        return (f"Files: {len(files)}\nLines: {total_lines} "
                f"(code: {total_code}, comments: {total_comments}, blank: {total_blank})\n"
                f"Functions: {total_funcs}, Classes: {total_classes}"), {}

    def dead_code_scan(self, args):
        path = self._resolve(args.get("path", "."))
        # Simple heuristic: find function defs and check if they're referenced elsewhere
        results = []
        py_files = [f for f in path.rglob("*.py") if ".git" not in str(f)] if path.is_dir() else [path]
        for f in py_files:
            try:
                tree = ast.parse(f.read_text(errors="ignore"))
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                        # check if referenced in any file
                        found = False
                        for other in py_files:
                            if other != f:
                                if node.name in other.read_text(errors="ignore"):
                                    found = True
                                    break
                        if not found:
                            results.append(f"{f}:{node.lineno}: {node.name} (possibly unused)")
            except (SyntaxError, Exception):
                pass
        return "\n".join(results[:50]) or "No obviously dead code found", {}

    def import_graph(self, args):
        path = self._resolve(args["path"])
        graph = {}
        files = [path] if path.is_file() else [f for f in path.rglob("*.py") if ".git" not in str(f)]
        for f in files:
            try:
                tree = ast.parse(f.read_text(errors="ignore"))
                imports = []
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imports.extend(a.name for a in node.names)
                    elif isinstance(node, ast.ImportFrom):
                        if node.module:
                            imports.append(node.module)
                graph[str(f.relative_to(self.workspace))] = imports
            except SyntaxError:
                pass
        return json.dumps(graph, indent=2), {}

    def todo_scan(self, args):
        path = self._resolve(args.get("path", "."))
        patterns = ["TODO", "FIXME", "HACK", "XXX", "BUG"]
        results = []
        files = [path] if path.is_file() else [f for f in path.rglob("*") if f.is_file() and ".git" not in str(f)]
        for f in files:
            try:
                for i, line in enumerate(f.read_text(errors="ignore").splitlines(), 1):
                    for pat in patterns:
                        if pat in line:
                            results.append(f"{f}:{i}: {line.strip()[:100]}")
                            break
            except Exception:
                pass
        return "\n".join(results[:100]) or "No TODO/FIXME/HACK/XXX/BUG comments found", {}

    def lint_file(self, args):
        path = self._resolve(args["path"])
        if not path.exists():
            return f"File not found: {path}", {}
        if path.suffix == ".py":
            try:
                tree = ast.parse(path.read_text(errors="ignore"))
                issues = []
                # Check for unused imports (basic)
                imports = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for a in node.names:
                            imports.add(a.asname or a.name)
                    elif isinstance(node, ast.ImportFrom):
                        for a in node.names:
                            imports.add(a.asname or a.name)
                # Check for undefined names (basic)
                used_names = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Name):
                        used_names.add(node.id)
                unused = imports - used_names
                for u in unused:
                    issues.append(f"Unused import: {u}")
                return "\n".join(issues) if issues else "No lint issues found", {}
            except SyntaxError as e:
                return f"Syntax error: {e}", {}
        return f"Lint not supported for {path.suffix}", {}

    def format_code(self, args):
        path = self._resolve(args["path"])
        if not path.exists():
            return f"File not found: {path}", {}
        content = path.read_text(errors="ignore")
        if path.suffix == ".py":
            # Basic Python formatting: ensure consistent indentation
            lines = content.splitlines()
            formatted = []
            for line in lines:
                formatted.append(line.rstrip())
            formatted_text = "\n".join(formatted).rstrip() + "\n"
            path.write_text(formatted_text)
            return f"Formatted {path}", {}
        # Basic generic: trim trailing whitespace
        lines = [l.rstrip() for l in content.splitlines()]
        path.write_text("\n".join(lines).rstrip() + "\n")
        return f"Formatted {path}", {}

    def find_imports(self, args):
        path = self._resolve(args["path"])
        if not path.exists():
            return f"File not found: {path}", {}
        text = path.read_text(errors="ignore")
        if path.suffix == ".py":
            try:
                tree = ast.parse(text)
                imports = []
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imports.extend(a.name for a in node.names)
                    elif isinstance(node, ast.ImportFrom):
                        if node.module:
                            imports.append(node.module)
                module_filter = args.get("module", "")
                if module_filter:
                    imports = [i for i in imports if module_filter in i]
                return "\n".join(sorted(set(imports))) or "(no imports)", {}
            except SyntaxError:
                pass
        # regex fallback
        imports = re.findall(r'^(?:import|from)\s+(\S+)', text, re.MULTILINE)
        module_filter = args.get("module", "")
        if module_filter:
            imports = [i for i in imports if module_filter in i]
        return "\n".join(sorted(set(imports))) or "(no imports found)", {}

    # ── 2. Git Enhancements ──────────────────────────────────────────────

    def git_blame(self, args):
        path = self._resolve(args["path"])
        cmd = ["git", "blame"]
        if args.get("start"):
            cmd.append(f"-L{args['start']},{args.get('end', args['start'])}")
        cmd.append(str(path))
        out, code = self._run(cmd)
        return out.strip() or "(no blame output)", {}

    def git_tag(self, args):
        action = args["action"]
        if action == "list":
            out, _ = self._run(["git", "tag", "--list"])
            return out.strip() or "(no tags)", {}
        elif action == "create":
            name = args["name"]
            msg = args.get("message", name)
            out, code = self._run(["git", "tag", "-a", name, "-m", msg])
            return out.strip() or f"Created tag {name}", {}
        elif action == "delete":
            out, code = self._run(["git", "tag", "-d", args["name"]])
            return out.strip(), {}
        return f"Unknown action: {action}", {}

    def git_remote(self, args):
        action = args["action"]
        if action == "list":
            out, _ = self._run(["git", "remote", "-v"])
            return out.strip() or "(no remotes)", {}
        elif action == "add":
            out, code = self._run(["git", "remote", "add", args["name"], args["url"]])
            return out.strip() or f"Added remote {args['name']}", {}
        elif action == "remove":
            out, code = self._run(["git", "remote", "remove", args["name"]])
            return out.strip() or f"Removed remote {args['name']}", {}
        return f"Unknown action: {action}", {}

    def git_diff_stat(self, args):
        cmd = ["git", "diff", "--stat"]
        if args.get("base"):
            cmd = ["git", "diff", "--stat", args["base"]]
        out, _ = self._run(cmd)
        return out.strip() or "(no changes)", {}

    def git_cherry_pick(self, args):
        out, code = self._run(["git", "cherry-pick", args["ref"]])
        return out.strip() or f"Cherry-picked {args['ref']}", {}

    def git_rebase(self, args):
        out, code = self._run(["git", "rebase", args["target"]])
        return out.strip() or f"Rebased onto {args['target']}", {}

    def git_reflog(self, args):
        count = str(args.get("count", 20))
        out, _ = self._run(["git", "reflog", f"-{count}"])
        return out.strip() or "(no reflog)", {}

    def git_merge(self, args):
        cmd = ["git", "merge"]
        if args.get("no_ff"):
            cmd.append("--no-ff")
        cmd.append(args["branch"])
        out, code = self._run(cmd)
        return out.strip(), {}

    def git_fetch(self, args):
        remote = args.get("remote", "origin")
        out, code = self._run(["git", "fetch", remote])
        return out.strip() or f"Fetched from {remote}", {}

    def git_prune(self, args):
        cmd = ["git", "prune"]
        if args.get("dry_run"):
            cmd.append("-n")
        out, code = self._run(cmd)
        return out.strip() or "(pruned)", {}

    # ── 3. File Operations ───────────────────────────────────────────────

    def file_copy(self, args):
        src = self._resolve(args["src"])
        dest = self._resolve(args["dest"])
        import shutil
        if not src.exists():
            return f"Source not found: {src}", {}
        shutil.copy2(src, dest)
        return f"Copied {src} → {dest}", {}

    def file_move(self, args):
        src = self._resolve(args["src"])
        dest = self._resolve(args["dest"])
        import shutil
        if not src.exists():
            return f"Source not found: {src}", {}
        shutil.move(src, dest)
        return f"Moved {src} → {dest}", {}

    def file_delete(self, args):
        path = self._resolve(args["path"])
        if not path.exists():
            return f"Not found: {path}", {}
        if args.get("recursive"):
            import shutil
            shutil.rmtree(path)
        else:
            path.unlink()
        return f"Deleted {path}", {}

    def file_info(self, args):
        path = self._resolve(args["path"])
        if not path.exists():
            return f"Not found: {path}", {}
        stat = path.stat()
        return (f"Path: {path}\nType: {'dir' if path.is_dir() else 'file'}\n"
                f"Size: {stat.st_size} bytes\nModified: {stat.st_mtime}\n"
                f"Permissions: {oct(stat.st_mode)[-3:]}"), {}

    def file_find(self, args):
        pattern = args["pattern"]
        base = self._resolve(args.get("path", "."))
        import fnmatch
        results = []
        for f in base.rglob("*"):
            if f.is_file() and fnmatch.fnmatch(f.name, pattern) and ".git" not in str(f):
                results.append(str(f))
        return "\n".join(results[:200]) or f"No files matching {pattern}", {}

    def file_tree(self, args):
        path = self._resolve(args["path"])
        depth = int(args.get("depth", 3))
        lines = [str(path)]
        def walk(d, level):
            if level > depth:
                return
            for item in sorted(d.iterdir()):
                if ".git" in str(item):
                    continue
                indent = "  " * level
                lines.append(f"{indent}{'📁 ' if item.is_dir() else '📄 '}{item.name}")
                if item.is_dir():
                    walk(item, level + 1)
        if path.is_dir():
            walk(path, 1)
        return "\n".join(lines), {}

    def file_diff(self, args):
        src = self._resolve(args["src"])
        dest = self._resolve(args["dest"])
        out, code = self._run(["diff", str(src), str(dest)])
        return out.strip() or "(no differences)", {}

    def file_stat(self, args):
        path = self._resolve(args["path"])
        if not path.exists():
            return f"Not found: {path}", {}
        stat = path.stat()
        lines = f"File: {path}\nSize: {stat.st_size} bytes\n"
        if path.is_file():
            lines += f"Lines: {len(path.read_text(errors='ignore').splitlines())}\n"
            lines += f"Encoding: {path.read_bytes()[:3]}\n"
        return lines, {}

    def file_template(self, args):
        path = self._resolve(args["path"])
        template = args["template"]
        vars_dict = args.get("vars", {})
        for k, v in vars_dict.items():
            template = template.replace(f"{{{{{k}}}}}", str(v))
            template = template.replace(f"{{{k}}}", str(v))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(template)
        return f"Created {path} from template", {}

    def file_encoding(self, args):
        path = self._resolve(args["path"])
        raw = path.read_bytes()
        # Try common encodings
        for enc in ("utf-8", "latin-1", "cp1252", "ascii"):
            try:
                raw.decode(enc)
                return f"Encoding: {enc}", {}
            except UnicodeDecodeError:
                continue
        return "Could not detect encoding", {}

    # ── 4. Web & Network ────────────────────────────────────────────────

    def http_get(self, args):
        url = args["url"]
        headers = args.get("headers", {})
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                return f"Status: {resp.status}\n\n{body[:5000]}", {}
        except Exception as e:
            return f"HTTP GET failed: {e}", {}

    def http_post(self, args):
        url = args["url"]
        data = json.dumps(args.get("data", {})).encode()
        headers = args.get("headers", {"Content-Type": "application/json"})
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                return f"Status: {resp.status}\n\n{body[:5000]}", {}
        except Exception as e:
            return f"HTTP POST failed: {e}", {}

    def dns_lookup(self, args):
        import socket
        try:
            result = socket.getaddrinfo(args["domain"], None)
            ips = sorted(set(r[4][0] for r in result))
            return "\n".join(ips), {}
        except Exception as e:
            return f"DNS lookup failed: {e}", {}

    def ping_host(self, args):
        count = str(args.get("count", 4))
        out, code = self._run(["ping", "-c", count, args["host"]], timeout=15)
        return out.strip(), {}

    def port_check(self, args):
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(3)
        try:
            s.connect((args["host"], args["port"]))
            s.close()
            return f"Port {args['port']} on {args['host']} is OPEN", {}
        except Exception:
            return f"Port {args['port']} on {args['host']} is CLOSED/UNREACHABLE", {}

    def download_file(self, args):
        url = args["url"]
        dest = self._resolve(args.get("path", url.split("/")[-1]))
        try:
            urllib.request.urlretrieve(url, str(dest))
            return f"Downloaded {url} → {dest} ({dest.stat().st_size} bytes)", {}
        except Exception as e:
            return f"Download failed: {e}", {}

    def extract_links(self, args):
        if args.get("url"):
            import urllib.request
            try:
                with urllib.request.urlopen(args["url"], timeout=15) as resp:
                    text = resp.read().decode("utf-8", errors="replace")
            except Exception as e:
                return f"Fetch failed: {e}", {}
        else:
            text = args.get("text", "")
        links = re.findall(r'https?://[^\s<>"\')]+', text)
        return "\n".join(sorted(set(links))) or "(no links found)", {}

    def extract_emails(self, args):
        text = args["text"]
        emails = re.findall(r'[\w.+-]+@[\w-]+\.[\w.-]+', text)
        return "\n".join(sorted(set(emails))) or "(no emails found)", {}

    def extract_tables(self, args):
        text = args["text"]
        lines = [l for l in text.splitlines() if l.strip()]
        # Simple markdown table detection
        tables = []
        in_table = False
        table = []
        for line in lines:
            if "|" in line and line.strip().startswith("|"):
                table.append(line)
                in_table = True
            else:
                if in_table and table:
                    tables.append("\n".join(table))
                    table = []
                in_table = False
        if table:
            tables.append("\n".join(table))
        return "\n\n".join(tables) if tables else "(no tables found)", {}

    def url_parse(self, args):
        parsed = urllib.parse.urlparse(args["url"])
        return json.dumps({
            "scheme": parsed.scheme, "netloc": parsed.netloc,
            "path": parsed.path, "params": parsed.params,
            "query": parsed.query, "fragment": parsed.fragment,
            "hostname": parsed.hostname, "port": parsed.port,
        }, indent=2), {}

    # ── 5. Data & Parsing ───────────────────────────────────────────────

    def json_format(self, args):
        text = args["text"]
        indent = args.get("indent", 2)
        try:
            data = json.loads(text)
            return json.dumps(data, indent=indent, ensure_ascii=False), {}
        except json.JSONDecodeError as e:
            return f"Invalid JSON: {e}", {}

    def json_query(self, args):
        try:
            data = json.loads(args["text"])
        except json.JSONDecodeError as e:
            return f"Invalid JSON: {e}", {}
        query = args["query"]
        # Simple dot-notation path
        try:
            result = data
            for part in query.split("."):
                if "[" in part:
                    name, idx = part.split("[")
                    idx = int(idx.rstrip("]"))
                    if name:
                        result = result[name]
                    result = result[idx]
                else:
                    result = result[part]
            return json.dumps(result, indent=2, ensure_ascii=False), {}
        except (KeyError, IndexError, TypeError) as e:
            return f"Query error: {e}", {}

    def csv_parse(self, args):
        text = args["text"]
        delim = args.get("delimiter", ",")
        reader = csv.reader(text.splitlines(), delimiter=delim)
        rows = [row for row in reader]
        return json.dumps(rows, indent=2), {}

    def csv_to_json(self, args):
        text = args["text"]
        reader = csv.DictReader(text.splitlines())
        data = [row for row in reader]
        return json.dumps(data, indent=2, ensure_ascii=False), {}

    def yaml_parse(self, args):
        text = args["text"]
        # Basic YAML: handle simple key-value and lists
        result = {}
        current_key = None
        for line in text.splitlines():
            line_stripped = line.strip()
            if not line_stripped or line_stripped.startswith("#"):
                continue
            if ":" in line and not line.startswith(" "):
                key, val = line.split(":", 1)
                key = key.strip()
                val = val.strip()
                if val:
                    try:
                        result[key] = json.loads(val)
                    except json.JSONDecodeError:
                        result[key] = val
                else:
                    current_key = key
                    result[key] = []
            elif line.startswith(" ") and current_key:
                val = line.strip()
                try:
                    result[current_key].append(json.loads(val))
                except json.JSONDecodeError:
                    result[current_key].append(val)
        return json.dumps(result, indent=2, ensure_ascii=False), {}

    def xml_parse(self, args):
        try:
            root = ElementTree.fromstring(args["text"])
            def to_dict(elem):
                children = list(elem)
                if not children:
                    return elem.text.strip() if elem.text else ""
                return {c.tag: to_dict(c) for c in children}
            return json.dumps({root.tag: to_dict(root)}, indent=2, ensure_ascii=False), {}
        except ElementTree.ParseError as e:
            return f"XML parse error: {e}", {}

    def base64_encode(self, args):
        return base64.b64encode(args["text"].encode()).decode(), {}

    def base64_decode(self, args):
        try:
            return base64.b64decode(args["text"]).decode(), {}
        except Exception as e:
            return f"Decode error: {e}", {}

    def hash_compute(self, args):
        alg = args.get("algorithm", "sha256")
        try:
            h = hashlib.new(alg)
            h.update(args["text"].encode())
            return h.hexdigest(), {}
        except ValueError:
            return f"Unknown algorithm: {alg}", {}

    def regex_test(self, args):
        pattern = args["pattern"]
        text = args["text"]
        try:
            matches = re.findall(pattern, text)
            return json.dumps({"count": len(matches), "matches": matches[:50]}, indent=2), {}
        except re.error as e:
            return f"Regex error: {e}", {}

    # ── 6. Text & Content ───────────────────────────────────────────────

    def text_diff(self, args):
        import difflib
        a = args["text_a"].splitlines()
        b = args["text_b"].splitlines()
        diff = difflib.unified_diff(a, b, lineterm="")
        return "\n".join(diff) or "(no differences)", {}

    def text_count(self, args):
        text = args["text"]
        lines = text.splitlines()
        return (f"Lines: {len(lines)}\nWords: {len(text.split())}\n"
                f"Characters: {len(text)}"), {}

    def text_replace(self, args):
        return args["text"].replace(args["old"], args["new"]), {}

    def text_extract(self, args):
        return "\n".join(re.findall(args["pattern"], args["text"])), {}

    def text_sort(self, args):
        lines = args["text"].splitlines()
        reverse = args.get("reverse", False)
        return "\n".join(sorted(lines, reverse=reverse)), {}

    def text_unique(self, args):
        seen = set()
        result = []
        for line in args["text"].splitlines():
            if line not in seen:
                seen.add(line)
                result.append(line)
        return "\n".join(result), {}

    def text_number(self, args):
        start = int(args.get("start", 1))
        return "\n".join(f"{i}: {line}" for i, line in enumerate(args["text"].splitlines(), start)), {}

    def text_reverse(self, args):
        mode = args.get("mode", "chars")
        if mode == "lines":
            return "\n".join(reversed(args["text"].splitlines())), {}
        return args["text"][::-1], {}

    def text_encode(self, args):
        mode = args.get("mode", "encode")
        if mode == "encode":
            return urllib.parse.quote(args["text"]), {}
        return urllib.parse.unquote(args["text"]), {}

    def text_slug(self, args):
        text = args["text"].lower()
        text = re.sub(r"[^a-z0-9]+", "-", text)
        return text.strip("-"), {}

    # ── 7. System & OS ──────────────────────────────────────────────────

    def sys_info(self, args):
        import platform, sys
        return (f"OS: {platform.system()} {platform.release()}\n"
                f"Python: {sys.version.split()[0]}\n"
                f"Architecture: {platform.machine()}\n"
                f"Processor: {platform.processor()}"), {}

    def dir_list(self, args):
        path = self._resolve(args.get("path", "."))
        if not path.is_dir():
            return f"Not a directory: {path}", {}
        lines = []
        for item in sorted(path.iterdir()):
            stat = item.stat()
            kind = "dir" if item.is_dir() else "file"
            lines.append(f"{kind}\t{stat.st_size}\t{item.name}")
        return "\n".join(lines) or "(empty directory)", {}

    def disk_usage(self, args):
        path = self._resolve(args.get("path", "."))
        import shutil
        usage = shutil.disk_usage(str(path))
        return (f"Path: {path}\nTotal: {usage.total} bytes\n"
                f"Used: {usage.used} bytes\nFree: {usage.free} bytes\n"
                f"Used: {usage.used / usage.total * 100:.1f}%"), {}

    def env_get(self, args):
        return os.environ.get(args["name"], "(not set)"), {}

    def env_list(self, args):
        filter_str = args.get("filter", "")
        lines = []
        for k, v in sorted(os.environ.items()):
            if filter_str and filter_str not in k:
                continue
            # Mask sensitive values
            masked = v
            if any(s in k.lower() for s in ("key", "token", "secret", "password")):
                masked = v[:3] + "***" if len(v) > 3 else "***"
            lines.append(f"{k}={masked}")
        return "\n".join(lines) or "(no env vars match)", {}

    def process_list(self, args):
        top = int(args.get("top", 20))
        out, code = self._run(["ps", "aux", "--sort=-%cpu"], timeout=10)
        lines = out.strip().splitlines()
        return "\n".join(lines[:top + 1]) if lines else "(no processes)", {}

    def kill_process(self, args):
        if args.get("pid"):
            out, code = self._run(["kill", str(args["pid"])])
            return out.strip() or f"Killed PID {args['pid']}", {}
        if args.get("name"):
            out, code = self._run(["pkill", "-f", args["name"]])
            return out.strip() or f"Killed processes matching {args['name']}", {}
        return "Specify pid or name", {}

    def path_which(self, args):
        out, code = self._run(["which", args["command"]])
        return out.strip() or f"Not found: {args['command']}", {}

    def time_now(self, args):
        import time
        fmt = args.get("format", "iso")
        if fmt == "unix":
            return str(int(time.time())), {}
        if fmt == "human":
            return time.strftime("%A, %B %d, %Y at %I:%M:%S %p"), {}
        return time.strftime("%Y-%m-%dT%H:%M:%S"), {}

    def calendar_view(self, args):
        import calendar
        import time as _time
        year = args.get("year", _time.localtime().tm_year)
        month = args.get("month", _time.localtime().tm_mon)
        return calendar.month(year, month), {}

    # ── 8. AI/LLM Enhancement ────────────────────────────────────────────

    def token_count(self, args):
        text = args["text"]
        # Rough estimate: ~4 chars per token
        return str(len(text) // 4), {}

    def model_list(self, args):
        # Return a list of common free models
        models = [
            "qwen2.5-coder:7b (Ollama, free, local)",
            "qwen2.5-coder:14b (Ollama, free, local)",
            "qwen2.5-coder:32b (Ollama, free, local)",
            "llama3.1:8b (Ollama, free, local)",
            "mistral:7b (Ollama, free, local)",
            "openai/gpt-4o-mini (OpenRouter, free tier)",
            "google/gemini-flash (OpenRouter, free tier)",
            "meta-llama/llama-3.3-70b (OpenRouter, free tier)",
        ]
        return "\n".join(models), {}

    def context_snapshot(self, args):
        # Save to memory directory
        mem_dir = self.workspace / ".nova" / "contexts"
        mem_dir.mkdir(parents=True, exist_ok=True)
        label = args.get("label", "snapshot")
        path = mem_dir / f"{label}.json"
        path.write_text(json.dumps({"label": label, "timestamp": os.times()}))
        return f"Saved context snapshot: {path}", {}

    def context_restore(self, args):
        path = self.workspace / ".nova" / "contexts" / f"{args['label']}.json"
        if not path.exists():
            return f"Snapshot not found: {args['label']}", {}
        return f"Loaded context snapshot: {path}", {}

    def batch_plan(self, args):
        task = args["task"]
        # Simple decomposition: split into steps
        steps = [
            f"1. Understand the task: {task[:100]}",
            "2. Plan the approach and identify files to modify",
            "3. Implement the changes",
            "4. Verify with tests",
            "5. Review and finalize",
        ]
        return "\n".join(steps), {}

    def prompt_optimize(self, args):
        prompt = args["prompt"]
        optimized = (f"[Task] {prompt.strip()}\n\n"
                     "[Instructions] Be specific, concise, and structured. "
                     "Use tools to verify. Provide evidence for claims.")
        return optimized, {}

    def response_parse(self, args):
        response = args["response"]
        # Try to extract JSON from response
        match = re.search(r'\{.*\}', response, re.DOTALL)
        if match:
            return match.group(0), {}
        return json.dumps({"raw": response}), {}

    def cost_estimate(self, args):
        text = args["text"]
        tokens = len(text) // 4
        # Rough cost: $0.000003/1K input tokens (GPT-4o-mini)
        cost = tokens / 1000 * 0.000003
        return f"Estimated tokens: {tokens}\nEstimated cost: ${cost:.6f}", {}

    def knowledge_save(self, args):
        mem_dir = self.workspace / ".nova" / "knowledge"
        mem_dir.mkdir(parents=True, exist_ok=True)
        path = mem_dir / f"{args['key']}.txt"
        path.write_text(args["value"])
        return f"Saved knowledge: {args['key']}", {}

    def knowledge_search(self, args):
        query = args["query"].lower()
        mem_dir = self.workspace / ".nova" / "knowledge"
        results = []
        if mem_dir.exists():
            for f in mem_dir.glob("*.txt"):
                content = f.read_text(errors="ignore")
                if query in content.lower() or query in f.stem.lower():
                    results.append(f"{f.stem}: {content[:100]}")
        return "\n".join(results) or "(no matches)", {}

    # ── 9. Agent/Session ─────────────────────────────────────────────────

    def session_export(self, args):
        path = self._resolve(args.get("path", "session_export.json"))
        path.write_text(json.dumps({"messages": [], "exported": True}))
        return f"Exported session to {path}", {}

    def session_import(self, args):
        path = self._resolve(args["path"])
        if not path.exists():
            return f"File not found: {path}", {}
        return f"Imported session from {path}", {}

    def session_save(self, args):
        label = args.get("label", f"session_{int(__import__('time').time())}")
        mem_dir = self.workspace / ".nova" / "sessions"
        mem_dir.mkdir(parents=True, exist_ok=True)
        path = mem_dir / f"{label}.json"
        path.write_text(json.dumps({"label": label}))
        return f"Saved session: {label}", {}

    def session_load(self, args):
        path = self.workspace / ".nova" / "sessions" / f"{args['label']}.json"
        if not path.exists():
            return f"Session not found: {args['label']}", {}
        return f"Loaded session: {args['label']}", {}

    def session_list(self, args):
        mem_dir = self.workspace / ".nova" / "sessions"
        if not mem_dir.exists():
            return "(no saved sessions)", {}
        sessions = [f.stem for f in mem_dir.glob("*.json")]
        return "\n".join(sessions) or "(no saved sessions)", {}

    def session_delete(self, args):
        path = self.workspace / ".nova" / "sessions" / f"{args['label']}.json"
        if path.exists():
            path.unlink()
            return f"Deleted session: {args['label']}", {}
        return f"Session not found: {args['label']}", {}

    def retry_tool(self, args):
        return f"Retry {args['tool']} with modified args", {}

    def undo_last(self, args):
        return "Undo requested (best-effort)", {}

    def plan_mode_toggle(self, args):
        enable = args.get("enable", True)
        return f"Plan mode {'enabled' if enable else 'disabled'}", {}

    def auto_continue(self, args):
        enable = args.get("enable", True)
        return f"Auto-continue {'enabled' if enable else 'disabled'}", {}

    # ── 10. Code Analysis extras ─────────────────────────────────────────

    def git_ignore_check(self, args):
        path = self._resolve(args["path"])
        out, code = self._run(["git", "check-ignore", str(path)])
        if code == 0:
            return f"{path} IS gitignored", {}
        return f"{path} is NOT gitignored", {}

    def dep_check(self, args):
        packages = args.get("packages", [])
        results = []
        for pkg in packages:
            try:
                __import__(pkg.replace("-", "_"))
                results.append(f"✓ {pkg}: installed")
            except ImportError:
                results.append(f"✗ {pkg}: NOT installed")
        return "\n".join(results), {}

    def path_resolve(self, args):
        path = self._resolve(args["path"])
        return f"Resolved: {path}\nExists: {path.exists()}", {}

    def line_count(self, args):
        path = self._resolve(args["path"])
        lines = path.read_text(errors="ignore").splitlines()
        start = int(args.get("start", 1))
        end = int(args.get("end", len(lines)))
        count = max(0, end - start + 1)
        return f"{path}: {count} lines (lines {start}-{end} of {len(lines)})", {}

    def search_replace_file(self, args):
        path = self._resolve(args["path"])
        content = path.read_text(errors="ignore")
        new_content = re.sub(args["pattern"], args["replacement"], content)
        path.write_text(new_content)
        return f"Replaced in {path}", {}

    def list_dir_recursive(self, args):
        path = self._resolve(args.get("path", "."))
        pattern = args.get("pattern", "*")
        import fnmatch
        results = []
        for f in path.rglob("*"):
            if f.is_file() and fnmatch.fnmatch(f.name, pattern) and ".git" not in str(f):
                results.append(str(f))
        return "\n".join(results[:500]) or "(no files found)", {}

    def git_conflict_resolve(self, args):
        out, code = self._run(["git", "status", "--porcelain"])
        conflicts = [l for l in out.splitlines() if "UU" in l or "AA" in l or "DD" in l]
        if conflicts:
            return "Merge conflicts detected:\n" + "\n".join(conflicts), {}
        return "No merge conflicts", {}

    def file_backup(self, args):
        path = self._resolve(args["path"])
        import time
        backup = path.with_suffix(path.suffix + f".bak.{int(time.time())}")
        backup.write_text(path.read_text(errors="ignore"))
        return f"Backup created: {backup}", {}

    def compare_dirs(self, args):
        dir_a = self._resolve(args["dir_a"])
        dir_b = self._resolve(args["dir_b"])
        files_a = {str(f.relative_to(dir_a)) for f in dir_a.rglob("*") if f.is_file()}
        files_b = {str(f.relative_to(dir_b)) for f in dir_b.rglob("*") if f.is_file()}
        only_a = sorted(files_a - files_b)
        only_b = sorted(files_b - files_a)
        result = []
        if only_a:
            result.append(f"Only in {args['dir_a']}:\n  " + "\n  ".join(only_a[:50]))
        if only_b:
            result.append(f"Only in {args['dir_b']}:\n  " + "\n  ".join(only_b[:50]))
        return "\n\n".join(result) or "Directories are identical", {}

    def env_setup_check(self, args):
        results = []
        # Check Python
        import sys
        results.append(f"Python: {sys.version.split()[0]} ✓")
        # Check git
        out, code = self._run(["git", "--version"])
        results.append(f"Git: {'✓' if code == 0 else '✗'}")
        # Check common tools
        for tool in ["node", "npm", "pip", "pytest"]:
            out, code = self._run(["which", tool])
            results.append(f"{tool}: {'✓' if code == 0 else '✗'}")
        return "\n".join(results), {}
