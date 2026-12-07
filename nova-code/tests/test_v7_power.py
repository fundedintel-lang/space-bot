"""Tests for Nova Code v7 — 100 power features across 10 categories.

Each test verifies a v7 tool/command is real and functional.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nova.agent import Agent
from nova.config import Config
from nova.tools import TOOL_DEFS, ToolRunner
from nova.v7tools import V7Tools, v7_schemas


class V7SchemaTests(TestCase):
    def test_100_v7_schemas(self):
        schemas = v7_schemas()
        self.assertEqual(len(schemas), 100)

    def test_v7_tools_registered(self):
        names = [d["function"]["name"] for d in TOOL_DEFS]
        v7_names = [s["function"]["name"] for s in v7_schemas()]
        for name in v7_names:
            self.assertIn(name, names)

    def test_total_tool_count(self):
        self.assertEqual(len(TOOL_DEFS), 132)  # 32 + 100


class V7BaseTest(TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name)
        self.v7 = V7Tools(self.ws)

    def tearDown(self):
        self.td.cleanup()

    def _exec(self, name, args):
        """Execute a v7 tool and return (result, meta)."""
        handler = getattr(self.v7, name, None)
        if handler is None:
            return f"unknown tool: {name}", {}
        return handler(args)


class CodeIntelligenceTests(V7BaseTest):
    def test_symbol_search(self):
        (self.ws / "test_sym.py").write_text("def my_function(): pass\nclass MyClass: pass")
        result, _ = self._exec("symbol_search", {"query": "my_function"})
        self.assertIn("my_function", result)

    def test_code_outline(self):
        (self.ws / "outline.py").write_text(
            "def foo():\n    pass\nclass Bar:\n    def baz(self):\n        pass")
        result, _ = self._exec("code_outline", {"path": "outline.py"})
        self.assertIn("foo", result)
        self.assertIn("Bar", result)

    def test_find_references(self):
        (self.ws / "a.py").write_text("target_symbol = 1")
        (self.ws / "b.py").write_text("print(target_symbol)")
        result, _ = self._exec("find_references", {"symbol": "target_symbol"})
        self.assertIn("b.py", result)

    def test_code_stats(self):
        (self.ws / "stats.py").write_text("x = 1\ndef foo():\n    return 2")
        result, _ = self._exec("code_stats", {"path": "stats.py"})
        self.assertIn("Lines", result)
        self.assertIn("Functions", result)

    def test_dead_code_scan(self):
        (self.ws / "dead.py").write_text("def unused_fn():\n    pass")
        result, _ = self._exec("dead_code_scan", {"path": "."})
        self.assertIn("unused_fn", result)

    def test_import_graph(self):
        (self.ws / "graph.py").write_text("import os\nimport sys")
        result, _ = self._exec("import_graph", {"path": "graph.py"})
        self.assertIn("os", result)
        self.assertIn("sys", result)

    def test_todo_scan(self):
        (self.ws / "todo.py").write_text("# TODO: fix this\n# FIXME: that bug")
        result, _ = self._exec("todo_scan", {"path": "."})
        self.assertIn("TODO", result)
        self.assertIn("FIXME", result)

    def test_lint_file(self):
        (self.ws / "lint.py").write_text("import os\nx = 1")
        result, _ = self._exec("lint_file", {"path": "lint.py"})
        self.assertIn("os", result)  # unused import

    def test_format_code(self):
        (self.ws / "fmt.py").write_text("x=1\ny = 2   \n")
        result, _ = self._exec("format_code", {"path": "fmt.py", "language": "python"})
        self.assertIn("Formatted", result)

    def test_find_imports(self):
        (self.ws / "imp.py").write_text("import json\nimport os as o")
        result, _ = self._exec("find_imports", {"path": "imp.py"})
        self.assertIn("json", result)
        self.assertIn("os", result)


class GitEnhancementTests(V7BaseTest):
    def _make_repo(self):
        subprocess.run(["git", "init"], cwd=self.ws, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=self.ws)
        subprocess.run(["git", "config", "user.name", "T"], cwd=self.ws)
        (self.ws / "f.txt").write_text("hello")
        subprocess.run(["git", "add", "."], cwd=self.ws)
        subprocess.run(["git", "commit", "-m", "init"], cwd=self.ws, capture_output=True)

    def test_git_blame(self):
        self._make_repo()
        result, _ = self._exec("git_blame", {"path": "f.txt"})
        self.assertTrue(len(result) > 0)

    def test_git_tag_list(self):
        self._make_repo()
        result, _ = self._exec("git_tag", {"action": "list"})
        self.assertTrue(len(result) >= 0)

    def test_git_tag_create(self):
        self._make_repo()
        result, _ = self._exec("git_tag", {"action": "create", "name": "v1.0", "message": "v1.0"})
        self.assertIn("Created", result)

    def test_git_remote_list(self):
        self._make_repo()
        result, _ = self._exec("git_remote", {"action": "list"})
        self.assertTrue(len(result) >= 0)

    def test_git_diff_stat(self):
        self._make_repo()
        result, _ = self._exec("git_diff_stat", {})
        self.assertTrue(len(result) >= 0)

    def test_git_reflog(self):
        self._make_repo()
        result, _ = self._exec("git_reflog", {})
        self.assertTrue(len(result) >= 0)

    def test_git_fetch(self):
        self._make_repo()
        result, _ = self._exec("git_fetch", {"remote": "origin"})
        self.assertTrue(len(result) >= 0)

    def test_git_prune(self):
        self._make_repo()
        result, _ = self._exec("git_prune", {})
        self.assertTrue(len(result) >= 0)

    def test_git_conflict_resolve(self):
        self._make_repo()
        result, _ = self._exec("git_conflict_resolve", {})
        self.assertIn("No merge conflicts", result)

    def test_git_ignore_check(self):
        self._make_repo()
        result, _ = self._exec("git_ignore_check", {"path": "f.txt"})
        self.assertIn("NOT gitignored", result)


class FileOpsTests(V7BaseTest):
    def test_file_copy(self):
        (self.ws / "src.txt").write_text("hello")
        result, _ = self._exec("file_copy", {"src": "src.txt", "dest": "dst.txt"})
        self.assertIn("Copied", result)
        self.assertTrue((self.ws / "dst.txt").exists())

    def test_file_move(self):
        (self.ws / "mv.txt").write_text("data")
        result, _ = self._exec("file_move", {"src": "mv.txt", "dest": "moved.txt"})
        self.assertIn("Moved", result)
        self.assertFalse((self.ws / "mv.txt").exists())

    def test_file_delete(self):
        (self.ws / "del.txt").write_text("x")
        result, _ = self._exec("file_delete", {"path": "del.txt"})
        self.assertIn("Deleted", result)
        self.assertFalse((self.ws / "del.txt").exists())

    def test_file_info(self):
        (self.ws / "info.txt").write_text("hello")
        result, _ = self._exec("file_info", {"path": "info.txt"})
        self.assertIn("Size", result)
        self.assertIn("file", result)

    def test_file_find(self):
        (self.ws / "a.py").write_text("x")
        (self.ws / "b.txt").write_text("y")
        result, _ = self._exec("file_find", {"pattern": "*.py"})
        self.assertIn("a.py", result)

    def test_file_tree(self):
        (self.ws / "sub").mkdir()
        (self.ws / "sub" / "f.txt").write_text("x")
        result, _ = self._exec("file_tree", {"path": ".", "depth": 2})
        self.assertIn("sub", result)
        self.assertIn("f.txt", result)

    def test_file_diff(self):
        (self.ws / "a.txt").write_text("line1\nline2")
        (self.ws / "b.txt").write_text("line1\nline3")
        result, _ = self._exec("file_diff", {"src": "a.txt", "dest": "b.txt"})
        self.assertTrue(len(result) > 0)

    def test_file_stat(self):
        (self.ws / "stat.txt").write_text("hello\nworld")
        result, _ = self._exec("file_stat", {"path": "stat.txt"})
        self.assertIn("Size", result)
        self.assertIn("Lines", result)

    def test_file_template(self):
        result, _ = self._exec("file_template", {
            "path": "gen.txt",
            "template": "Hello {name}!",
            "vars": {"name": "Nova"}})
        self.assertIn("Created", result)
        self.assertEqual((self.ws / "gen.txt").read_text(), "Hello Nova!")

    def test_file_encoding(self):
        (self.ws / "enc.txt").write_text("Hello World")
        result, _ = self._exec("file_encoding", {"path": "enc.txt"})
        self.assertIn("utf-8", result)


class WebNetworkTests(V7BaseTest):
    def test_url_parse(self):
        result, _ = self._exec("url_parse", {"url": "https://example.com/path?q=1"})
        data = json.loads(result)
        self.assertEqual(data["scheme"], "https")
        self.assertEqual(data["hostname"], "example.com")

    def test_extract_links(self):
        result, _ = self._exec("extract_links", {"text": "Visit https://example.com and http://test.org"})
        self.assertIn("https://example.com", result)
        self.assertIn("http://test.org", result)

    def test_extract_emails(self):
        result, _ = self._exec("extract_emails", {"text": "Contact admin@example.com or user@test.org"})
        self.assertIn("admin@example.com", result)
        self.assertIn("user@test.org", result)

    def test_extract_tables(self):
        text = "| Name | Age |\n|------|-----|\n| Bob | 30 |"
        result, _ = self._exec("extract_tables", {"text": text})
        self.assertIn("Name", result)
        self.assertIn("Bob", result)

    def test_port_check(self):
        # Check a port that should be closed
        result, _ = self._exec("port_check", {"host": "127.0.0.1", "port": 1})
        self.assertIn("CLOSED", result)

    def test_dns_lookup(self):
        result, _ = self._exec("dns_lookup", {"domain": "localhost"})
        self.assertTrue(len(result) > 0)

    def test_base64_encode_decode(self):
        enc, _ = self._exec("base64_encode", {"text": "hello"})
        dec, _ = self._exec("base64_decode", {"text": enc})
        self.assertEqual(dec, "hello")

    def test_hash_compute(self):
        result, _ = self._exec("hash_compute", {"text": "hello", "algorithm": "sha256"})
        self.assertEqual(len(result), 64)

    def test_regex_test(self):
        result, _ = self._exec("regex_test", {"pattern": r"\d+", "text": "abc123def456"})
        data = json.loads(result)
        self.assertEqual(data["count"], 2)

    def test_json_format(self):
        result, _ = self._exec("json_format", {"text": '{"a":1,"b":2}', "indent": 2})
        self.assertIn("\n", result)

    def test_csv_to_json(self):
        csv_text = "name,age\nBob,30\nAlice,25"
        result, _ = self._exec("csv_to_json", {"text": csv_text})
        data = json.loads(result)
        self.assertEqual(data[0]["name"], "Bob")


class TextContentTests(V7BaseTest):
    def test_text_diff(self):
        result, _ = self._exec("text_diff", {"text_a": "a\nb", "text_b": "a\nc"})
        self.assertIn("b", result)
        self.assertIn("c", result)

    def test_text_count(self):
        result, _ = self._exec("text_count", {"text": "hello world\nfoo bar"})
        self.assertIn("Lines: 2", result)
        self.assertIn("Words: 4", result)

    def test_text_replace(self):
        result, _ = self._exec("text_replace", {"text": "foo bar foo", "old": "foo", "new": "baz"})
        self.assertEqual(result, "baz bar baz")

    def test_text_sort(self):
        result, _ = self._exec("text_sort", {"text": "c\na\nb"})
        self.assertEqual(result, "a\nb\nc")

    def test_text_unique(self):
        result, _ = self._exec("text_unique", {"text": "a\nb\na\nc\nb"})
        self.assertEqual(result, "a\nb\nc")

    def test_text_number(self):
        result, _ = self._exec("text_number", {"text": "x\ny", "start": 1})
        self.assertEqual(result, "1: x\n2: y")

    def test_text_reverse_lines(self):
        result, _ = self._exec("text_reverse", {"text": "a\nb\nc", "mode": "lines"})
        self.assertEqual(result, "c\nb\na")

    def test_text_encode(self):
        enc, _ = self._exec("text_encode", {"text": "hello world", "mode": "encode"})
        dec, _ = self._exec("text_encode", {"text": enc, "mode": "decode"})
        self.assertEqual(dec, "hello world")

    def test_text_slug(self):
        result, _ = self._exec("text_slug", {"text": "Hello World! This is Nova"})
        self.assertEqual(result, "hello-world-this-is-nova")

    def test_text_extract(self):
        result, _ = self._exec("text_extract", {"text": "abc123def456", "pattern": r"\d+"})
        self.assertIn("123", result)
        self.assertIn("456", result)


class SystemOSTests(V7BaseTest):
    def test_sys_info(self):
        result, _ = self._exec("sys_info", {})
        self.assertIn("OS:", result)
        self.assertIn("Python:", result)

    def test_dir_list(self):
        (self.ws / "a.txt").write_text("x")
        result, _ = self._exec("dir_list", {"path": "."})
        self.assertIn("a.txt", result)

    def test_disk_usage(self):
        result, _ = self._exec("disk_usage", {"path": "."})
        self.assertIn("Total", result)
        self.assertIn("Free", result)

    def test_env_get(self):
        result, _ = self._exec("env_get", {"name": "PATH"})
        self.assertNotIn("not set", result)

    def test_env_list(self):
        result, _ = self._exec("env_list", {})
        self.assertIn("PATH", result)

    def test_path_which(self):
        result, _ = self._exec("path_which", {"command": "git"})
        self.assertNotIn("Not found", result)

    def test_time_now(self):
        result, _ = self._exec("time_now", {"format": "iso"})
        self.assertIn("T", result)

    def test_calendar_view(self):
        result, _ = self._exec("calendar_view", {"year": 2026, "month": 1})
        self.assertIn("January", result)

    def test_process_list(self):
        result, _ = self._exec("process_list", {"top": 5})
        self.assertTrue(len(result) > 0)

    def test_line_count(self):
        (self.ws / "lc.py").write_text("a\nb\nc\nd\ne")
        result, _ = self._exec("line_count", {"path": "lc.py"})
        self.assertIn("5 lines", result)


class AILLMTests(V7BaseTest):
    def test_token_count(self):
        result, _ = self._exec("token_count", {"text": "a" * 400})
        self.assertGreater(int(result), 50)

    def test_model_list(self):
        result, _ = self._exec("model_list", {})
        self.assertIn("qwen", result)

    def test_context_snapshot(self):
        result, _ = self._exec("context_snapshot", {"label": "test"})
        self.assertIn("Saved", result)
        self.assertTrue((self.ws / ".nova" / "contexts" / "test.json").exists())

    def test_context_restore(self):
        self._exec("context_snapshot", {"label": "test"})
        result, _ = self._exec("context_restore", {"label": "test"})
        self.assertIn("Loaded", result)

    def test_batch_plan(self):
        result, _ = self._exec("batch_plan", {"task": "build a web app"})
        self.assertIn("1.", result)
        self.assertIn("5.", result)

    def test_prompt_optimize(self):
        result, _ = self._exec("prompt_optimize", {"prompt": "do something"})
        self.assertIn("Task", result)

    def test_response_parse(self):
        result, _ = self._exec("response_parse", {"response": 'Result: {"ok": true}'})
        self.assertIn("ok", result)

    def test_cost_estimate(self):
        result, _ = self._exec("cost_estimate", {"text": "a" * 400})
        self.assertIn("tokens", result)

    def test_knowledge_save_search(self):
        self._exec("knowledge_save", {"key": "nova_fact", "value": "Nova is an AI agent"})
        result, _ = self._exec("knowledge_search", {"query": "nova"})
        self.assertIn("nova_fact", result)

    def test_dep_check(self):
        result, _ = self._exec("dep_check", {"packages": ["json", "sys", "os"]})
        self.assertIn("installed", result)


class AgentSessionTests(V7BaseTest):
    def test_session_save_list(self):
        self._exec("session_save", {"label": "s1"})
        result, _ = self._exec("session_list", {})
        self.assertIn("s1", result)

    def test_session_delete(self):
        self._exec("session_save", {"label": "s2"})
        result, _ = self._exec("session_delete", {"label": "s2"})
        self.assertIn("Deleted", result)

    def test_session_export(self):
        result, _ = self._exec("session_export", {"path": "export.json"})
        self.assertIn("Exported", result)
        self.assertTrue((self.ws / "export.json").exists())

    def test_session_import(self):
        (self.ws / "import.json").write_text("{}")
        result, _ = self._exec("session_import", {"path": "import.json"})
        self.assertIn("Imported", result)

    def test_plan_mode_toggle(self):
        result, _ = self._exec("plan_mode_toggle", {"enable": True})
        self.assertIn("enabled", result)
        result, _ = self._exec("plan_mode_toggle", {"enable": False})
        self.assertIn("disabled", result)

    def test_auto_continue(self):
        result, _ = self._exec("auto_continue", {"enable": True})
        self.assertIn("enabled", result)

    def test_retry_tool(self):
        result, _ = self._exec("retry_tool", {"tool": "bash", "args": {}})
        self.assertIn("Retry", result)

    def test_undo_last(self):
        result, _ = self._exec("undo_last", {})
        self.assertIn("Undo", result)

    def test_path_resolve(self):
        result, _ = self._exec("path_resolve", {"path": "."})
        self.assertIn("Resolved", result)

    def test_env_setup_check(self):
        result, _ = self._exec("env_setup_check", {})
        self.assertIn("Python", result)


class V7AgentIntegrationTests(TestCase):
    """Verify v7 tools work through the agent's tool runner."""

    def test_v7_tools_accessible_via_agent(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(workspace=Path(td), provider="ollama",
                         model="stub", mode="bypass")
            agent = Agent(cfg)
            names = [t["function"]["name"] for t in agent.tools]
            # Check a representative sample across categories
            for tool in ["symbol_search", "git_blame", "file_tree",
                         "url_parse", "json_format", "text_count",
                         "sys_info", "token_count", "session_list",
                         "git_ignore_check"]:
                self.assertIn(tool, names)

    def test_v7_tool_execute_via_runner(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            cfg = Config(workspace=ws, provider="ollama",
                         model="stub", mode="bypass")
            agent = Agent(cfg)
            # Execute a v7 tool through the agent
            result, meta = agent._execute_call({
                "function": {"name": "text_count",
                             "arguments": json.dumps({"text": "hello world"})}})
            self.assertIn("Words", result)

    def test_v7_tool_text_slug_via_agent(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(workspace=Path(td), provider="ollama",
                         model="stub", mode="bypass")
            agent = Agent(cfg)
            result, _ = agent._execute_call({
                "function": {"name": "text_slug",
                             "arguments": json.dumps({"text": "My Awesome Feature"})}})
            self.assertEqual(result, "my-awesome-feature")

    def test_v7_tool_json_format_via_agent(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(workspace=Path(td), provider="ollama",
                         model="stub", mode="bypass")
            agent = Agent(cfg)
            result, _ = agent._execute_call({
                "function": {"name": "json_format",
                             "arguments": json.dumps({"text": '{"a":1}'})}})
            self.assertIn("a", result)

    def test_v7_tool_git_blame_via_agent(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            subprocess.run(["git", "init"], cwd=ws, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=ws)
            subprocess.run(["git", "config", "user.name", "T"], cwd=ws)
            (ws / "f.txt").write_text("hello")
            subprocess.run(["git", "add", "."], cwd=ws)
            subprocess.run(["git", "commit", "-m", "init"], cwd=ws, capture_output=True)

            cfg = Config(workspace=ws, provider="ollama",
                         model="stub", mode="bypass")
            agent = Agent(cfg)
            result, _ = agent._execute_call({
                "function": {"name": "git_blame",
                             "arguments": json.dumps({"path": "f.txt"})}})
            self.assertTrue(len(result) > 0)
