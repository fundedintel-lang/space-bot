"""Headless Python API (nova.api.Nova)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nova.api import Nova
from nova.mcp import MCPManager


class StubProvider:
    def __init__(self, scripts):
        self.scripts = list(scripts)
        self._calls = 0

    def stream_chat(self, messages, tools=None):
        self._calls += 1
        for event in self.scripts[min(self._calls - 1, len(self.scripts) - 1)]:
            yield event

    def complete(self, m):
        return "summary"


def tool_call(name, args, cid):
    return {"type": "tool_call", "call": {
        "id": cid, "name": name, "arguments": json.dumps(args)}}


def text(t):
    return {"type": "text", "text": t}


DONE = {"type": "done", "usage": {}, "finish_reason": "stop"}


class HeadlessAPITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_run_returns_final_text(self):
        stub = StubProvider([
            [text("the answer is 42")],
        ])
        nova = Nova(workspace=self.ws, provider="ollama", model="stub", mode="bypass")
        nova.agent.provider = stub
        result = nova.run("what is the answer")
        self.assertEqual(result, "the answer is 42")

    def test_run_with_tool_then_answer(self):
        (self.ws / "file.txt").write_text("hello")
        stub = StubProvider([
            [tool_call("read_file", {"path": "file.txt"}, "c1"),
             {"type": "done", "usage": {}, "finish_reason": "tool_calls"}],
            [text("file says hello"), DONE],
        ])
        nova = Nova(workspace=self.ws, provider="ollama", model="stub", mode="bypass")
        nova.agent.provider = stub
        result = nova.run("read the file")
        self.assertEqual(result, "file says hello")

    def test_tools_property_includes_v3(self):
        nova = Nova(workspace=self.ws, provider="ollama", model="stub", mode="bypass")
        names = {t["function"]["name"] for t in nova.tools}
        for expected in ("apply_patch", "web_search", "bash_run",
                         "bash_poll", "read_notebook", "edit_notebook",
                         "task", "skill"):
            self.assertIn(expected, names)

    def test_skills_property(self):
        d = self.ws / ".nova" / "skills" / "demo"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(
            "---\nname: demo\ndescription: a demo skill\n---\nbody")
        nova = Nova(workspace=self.ws, provider="ollama", model="stub", mode="bypass")
        skills = nova.skills()
        self.assertIn("demo", skills)
        self.assertEqual(skills["demo"]["description"], "a demo skill")

    def test_stream_yields_events(self):
        (self.ws / "f.txt").write_text("data")
        stub = StubProvider([
            [tool_call("read_file", {"path": "f.txt"}, "c1"),
             {"type": "done", "usage": {}, "finish_reason": "tool_calls"}],
            [text("streamed answer"), DONE],
        ])
        nova = Nova(workspace=self.ws, provider="ollama", model="stub", mode="bypass")
        nova.agent.provider = stub
        events = list(nova.stream("read f"))
        types = [e["type"] for e in events]
        self.assertIn("tool_call", types)
        self.assertIn("done", types)
        done = [e for e in events if e["type"] == "done"][0]
        self.assertEqual(done["final"], "streamed answer")

    def test_rewind_via_api(self):
        (self.ws / "x.txt").write_text("one")
        stub = StubProvider([
            [tool_call("edit_file", {"path": "x.txt", "old_text": "one",
                                     "new_text": "two"}, "c1"),
             {"type": "done", "usage": {}, "finish_reason": "tool_calls"}],
            [text("done"), DONE],
        ])
        nova = Nova(workspace=self.ws, provider="ollama", model="stub", mode="bypass")
        nova.agent.provider = stub
        nova.run("edit x")
        self.assertEqual((self.ws / "x.txt").read_text(), "two")
        msg = nova.rewind()
        self.assertIn("Rewound", msg)
        self.assertEqual((self.ws / "x.txt").read_text(), "one")


if __name__ == "__main__":
    unittest.main()
