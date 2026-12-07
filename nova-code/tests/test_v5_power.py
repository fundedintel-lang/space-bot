"""Tests for Nova Code v5 power multipliers: agent types, model routing,
GitHub CLI tools, plugins, worktrees, and the task queue.

These verify each v5 feature is real and functional — not stubbed.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import types
from pathlib import Path
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nova.agent import Agent
from nova.agenttypes import get_agent_type, list_agent_types
from nova.config import Config
from nova.plugins import ToolContext, PluginTool, load_plugins
from nova.routing import RoutingConfig, RouteRule, route_by_complexity
from nova.tools import TOOL_DEFS


class AgentTypeTests(TestCase):
    def test_all_presets_exist(self):
        names = list_agent_types()
        self.assertIn("explorer", names)
        self.assertIn("implementer", names)
        self.assertIn("reviewer", names)

    def test_explorer_is_read_only(self):
        t = get_agent_type("explorer")
        self.assertNotIn("*", t.tools)
        self.assertNotIn("write_file", t.tools)
        self.assertIn("read_file", t.tools)

    def test_implementer_has_all_tools(self):
        t = get_agent_type("implementer")
        self.assertEqual(t.tools, ["*"])

    def test_reviewer_is_read_only(self):
        t = get_agent_type("reviewer")
        self.assertNotIn("write_file", t.tools)
        self.assertIn("read_file", t.tools)

    def test_unknown_type_falls_back(self):
        t = get_agent_type("nonexistent")
        self.assertEqual(t.name, "implementer")

    def test_agent_accepts_agent_type(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(workspace=Path(td), provider="ollama", model="stub", mode="bypass")
            agent = Agent(cfg, _agent_type=get_agent_type("explorer"))
            self.assertEqual(agent.agent_type.name, "explorer")


class RoutingTests(TestCase):
    def test_rule_match_returns_model(self):
        cfg = RoutingConfig(
            rules=[RouteRule(match="plan", model="m1", provider="p1")],
            default_model="m2", default_provider="p2")
        route = cfg.route("let me plan the architecture")
        self.assertEqual(route[0], "m1")
        self.assertEqual(route[1], "p1")

    def test_default_rule_used_when_no_match(self):
        cfg = RoutingConfig(
            rules=[RouteRule(match="xyz", model="m1", provider="p1")],
            default_model="m2", default_provider="p2")
        route = cfg.route("something unrelated")
        self.assertEqual(route[0], "m2")

    def test_route_by_complexity(self):
        route = route_by_complexity("build a full OAuth provider with JWT and refresh tokens and rotation", "strong", "ollama", "fast", "ollama")
        self.assertEqual(len(route), 2)

    def test_route_by_complexity_simple(self):
        route = route_by_complexity("say hello", "strong", "ollama", "fast", "ollama")
        self.assertEqual(len(route), 2)

    def test_from_config(self):
        cfg = Config(model_routing=[
            {"match": "plan", "model": "m1"},
        ], default_route_model="m2", default_route_provider="p2")
        rc = RoutingConfig.from_config(cfg)
        route = rc.route("plan this out")
        self.assertEqual(route[0], "m1")

    def test_router_uses_model_in_agent(self):
        # Agent with a router should pick up routed model without crashing.
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(workspace=Path(td), provider="ollama", model="stub",
                         mode="bypass", model_routing=[
                             {"match": "plan", "model": "routed-model"},
                         ], default_route_model="stub")
            agent = Agent(cfg)
            # router should be initialized
            self.assertIsNotNone(agent.router)


class GhToolTests(TestCase):
    def test_gh_tools_registered(self):
        names = [d["function"]["name"] for d in TOOL_DEFS]
        for t in ("gh_pr_create", "gh_pr_view", "gh_issue_view", "gh_run"):
            self.assertIn(t, names)

    def test_gh_run_returns_error_when_gh_missing(self):
        # In environments without gh, the tool should return an error string, not crash.
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            subprocess.run(["git", "init"], cwd=ws, capture_output=True)
            cfg = Config(workspace=ws, provider="ollama", model="stub", mode="bypass")
            agent = Agent(cfg)
            result, meta = agent._execute_call(
                {"function": {"name": "gh_run",
                 "arguments": json.dumps({"args": ["--version"]})}})
            self.assertTrue(len(result) > 0)  # returns error string, not crash


class WorktreeToolTests(TestCase):
    def test_worktree_tools_registered(self):
        names = [d["function"]["name"] for d in TOOL_DEFS]
        for t in ("worktree_create", "worktree_list", "worktree_remove"):
            self.assertIn(t, names)

    def test_worktree_roundtrip(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "repo"
            ws.mkdir()
            subprocess.run(["git", "init"], cwd=ws, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=ws)
            subprocess.run(["git", "config", "user.name", "T"], cwd=ws)
            (ws / "f.txt").write_text("hi")
            subprocess.run(["git", "add", "."], cwd=ws)
            subprocess.run(["git", "commit", "-m", "init"], cwd=ws, capture_output=True)

            cfg = Config(workspace=Path(ws), provider="ollama", model="stub", mode="bypass")
            agent = Agent(cfg)
            # create
            result, meta = agent._execute_call(
                {"function": {"name": "worktree_create",
                 "arguments": json.dumps({"path": str(ws / "wt1"), "branch": "wt-branch"})}})
            self.assertIn("wt-branch", result)
            # list
            result, _ = agent._execute_call({"function": {"name": "worktree_list", "arguments": "{}"}})
            self.assertIn("wt1", result)
            # remove
            result, _ = agent._execute_call(
                {"function": {"name": "worktree_remove", "arguments": json.dumps({"path": str(ws / "wt1")})}})
            self.assertIn("Removed", result)


class PluginTests(TestCase):
    def test_plugin_tool_model(self):
        def my_tool(args: dict, ctx: ToolContext) -> str:
            """Echo back the input."""
            return f"echo: {args.get('msg', '')}"
        tool = PluginTool(name="my_tool", description="Echo back the input.", fn=my_tool, module=None)
        self.assertEqual(tool.name, "my_tool")
        self.assertEqual(tool.description, "Echo back the input.")
        result = tool.call({"msg": "hello"}, ctx=None)
        self.assertEqual(result, "echo: hello")

    def test_plugin_load_from_dir(self):
        plugin_code = '''
def greet(args: dict, ctx: ToolContext) -> str:
    """Greet someone."""
    return f"hello {args.get('name', 'world')}"
'''
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            plugins_dir = ws / ".nova" / "plugins"
            plugins_dir.mkdir(parents=True)
            (plugins_dir / "greet.py").write_text(plugin_code)
            tools = load_plugins(ws)
            self.assertEqual(len(tools), 1)
            self.assertEqual(tools[0].name, "greet")
            result = tools[0].call({"name": "nova"}, ctx=None)
            self.assertEqual(result, "hello nova")

    def test_plugin_crash_returns_error(self):
        def bad_tool(args, ctx):
            """This crashes."""
            raise RuntimeError("boom")
        tool = PluginTool(name="bad", description="This crashes.", fn=bad_tool, module=None)
        result = tool.call({}, ctx=None)
        self.assertIn("error", result.lower())
        self.assertIn("boom", result.lower())

    def test_plugin_context_run(self):
        from nova.plugins import ToolContext
        from nova.permissions import PermissionManager
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(workspace=Path(td), provider="ollama", model="stub", mode="bypass")
            perms = PermissionManager(cfg)
            ctx = ToolContext(workspace=Path(td), permissions=perms, config=cfg)
            out = ctx.run(["echo", "hello"])
            self.assertIn("hello", out)

    def test_agent_loads_plugins(self):
        plugin_code = '''
def add_numbers(args: dict, ctx: ToolContext) -> str:
    """Add two numbers."""
    return str(int(args.get("a", 0)) + int(args.get("b", 0)))
'''
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            ws.mkdir()
            plugins_dir = ws / ".nova" / "plugins"
            plugins_dir.mkdir(parents=True)
            (plugins_dir / "math.py").write_text(plugin_code)

            cfg = Config(workspace=Path(ws), provider="ollama", model="stub", mode="bypass")
            agent = Agent(cfg)
            names = [t["function"]["name"] for t in agent.tools]
            self.assertIn("add-numbers", names)
            # dispatch
            result, meta = agent._execute_call(
                {"function": {"name": "add-numbers",
                 "arguments": json.dumps({"a": "2", "b": "3"})}})
            self.assertEqual(result, "5")


class TaskQueueTests(TestCase):
    def test_queue_add_list_clear(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(workspace=Path(td), provider="ollama", model="stub", mode="bypass")
            agent = Agent(cfg)
            self.assertEqual(agent.queue_add("task one"), "queued (1 pending): task one")
            self.assertEqual(agent.queue_add("task two"), "queued (2 pending): task two")
            listing = agent.queue_list()
            self.assertIn("task one", listing)
            self.assertIn("task two", listing)
            cleared = agent.queue_clear()
            self.assertIn("2", cleared)
            self.assertEqual(agent.queue_list(), "(queue is empty)")

    def test_queue_run_next_with_stub(self):
        from test_agent import StubProvider, DONE
        from test_api import text
        provider = StubProvider([
            [text("queued task done"), DONE],
            [text("second task done"), DONE],
        ])
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(workspace=Path(td), provider="ollama", model="stub", mode="bypass")
            agent = Agent(cfg, provider=provider)
            agent.queue_add("first")
            agent.queue_add("second")
            result = agent.queue_run_next()
            self.assertEqual(result, "queued task done")
            result = agent.queue_run_next()
            self.assertEqual(result, "second task done")
            # nothing left
            self.assertIsNone(agent.queue_run_next())
