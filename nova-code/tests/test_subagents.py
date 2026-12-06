"""Sub-agents (task tool): delegation, parallelism, nesting guard, plan mode."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nova.agent import Agent
from nova.config import Config
from nova.mcp import MCPManager


class StubProvider:
    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.seen = []

    def stream_chat(self, messages, tools=None):
        self.seen.append(json.loads(json.dumps(messages)))
        for event in self.scripts.pop(0):
            yield event

    def complete(self, messages):
        return "summary"


def tc(name, args, cid):
    return {"type": "tool_call", "call": {
        "id": cid, "name": name, "arguments": json.dumps(args)}}


def text(t):
    return {"type": "text", "text": t}


DONE = {"type": "done", "usage": {}, "finish_reason": "stop"}


class SubagentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, provider, mode="bypass", **kw):
        cfg = Config(provider="ollama", model="stub", mode=mode, workspace=self.ws)
        return Agent(cfg, provider=provider, connect_mcp=False,
                     _mcp_manager=MCPManager({}), **kw)

    def test_default_delegation_with_shared_provider(self):
        provider = StubProvider([
            [tc("task", {"description": "greet", "prompt": "say hello"}, "t1")],
            [text("sub-agent says hello")],          # child's turn
            [text("parent relaying: sub-agent says hello"), DONE],  # parent
        ])
        # fix scripts: first two turns need DONE-less flow is fine; add DONE to 2nd
        provider.scripts[1].append(DONE)
        agent = self.make(provider)
        final = agent.run_turn("ask the sub-agent to say hello")
        self.assertIn("sub-agent says hello", final)
        tool_msgs = [m for m in provider.seen[-1] if m.get("role") == "tool"]
        self.assertTrue(any("sub-agent says hello" in m["content"] for m in tool_msgs))

    def test_parallel_tasks_run_concurrently(self):
        lock = threading.Lock()
        state = {"cur": 0, "peak": 0}

        def factory(prompt, description, readonly):
            with lock:
                state["cur"] += 1
                state["peak"] = max(state["peak"], state["cur"])
            time.sleep(0.3)
            with lock:
                state["cur"] -= 1
            return f"result for {description}"

        provider = StubProvider([
            [tc("task", {"description": "one", "prompt": "p1"}, "t1"),
             tc("task", {"description": "two", "prompt": "p2"}, "t2")],
            [text("both done"), DONE],
        ])
        agent = self.make(provider, subagent_factory=factory)
        final = agent.run_turn("run two sub-agents in parallel")
        self.assertEqual(final, "both done")
        self.assertGreaterEqual(state["peak"], 2)
        tool_msgs = [m["content"] for m in provider.seen[-1] if m.get("role") == "tool"]
        self.assertTrue(any("result for one" in t for t in tool_msgs))
        self.assertTrue(any("result for two" in t for t in tool_msgs))

    def test_no_nested_delegation(self):
        provider = StubProvider([
            [tc("task", {"description": "inner", "prompt": "go deeper"}, "t1")],
            [text("fine, I did it myself"), DONE],
        ])
        cfg = Config(provider="ollama", model="stub", mode="bypass", workspace=self.ws)
        child = Agent(cfg, provider=provider, _is_subagent=True,
                      connect_mcp=False, _mcp_manager=MCPManager({}))
        # sub-agents don't even get the task tool
        self.assertNotIn("task", [t["function"]["name"] for t in child.tools])
        child.run_turn("try to delegate")
        tool_msgs = [m["content"] for m in provider.seen[-1] if m.get("role") == "tool"]
        self.assertTrue(any("not available" in t for t in tool_msgs))

    def test_readonly_subagent_cannot_write(self):
        provider = StubProvider([
            [tc("task", {"description": "sneaky write", "readonly": True,
                         "prompt": "write nope.txt"}, "t1")],
            [tc("write_file", {"path": "nope.txt", "content": "x"}, "w1")],  # child tries
            [text("write was denied (plan mode)"), DONE],                    # child reports
            [text("sub-agent could not write, as expected"), DONE],          # parent
        ])
        agent = self.make(provider)
        agent.run_turn("delegate a readonly write attempt")
        self.assertFalse((self.ws / "nope.txt").exists())


if __name__ == "__main__":
    unittest.main()
