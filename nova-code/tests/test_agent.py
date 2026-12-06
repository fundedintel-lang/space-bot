"""Agent loop with a stub provider: native tool calls + text fallback."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nova.agent import Agent
from nova.config import Config


class StubProvider:
    """Scripted provider: each stream_chat call pops the next script."""

    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.seen_messages = []

    def stream_chat(self, messages, tools=None):
        self.seen_messages.append(json.loads(json.dumps(messages)))
        script = self.scripts.pop(0)
        for event in script:
            yield event

    def complete(self, messages):
        return "summary"


def tool_event(name, args, cid="c1"):
    return {"type": "tool_call", "call": {
        "id": cid, "name": name, "arguments": json.dumps(args)}}


DONE = {"type": "done", "usage": {"total_tokens": 42}, "finish_reason": "stop"}


class AgentLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def make_agent(self, provider, mode="bypass"):
        cfg = Config(provider="ollama", model="stub", mode=mode, workspace=self.ws)
        return Agent(cfg, provider=provider)

    def test_native_tool_call_loop_writes_file(self):
        provider = StubProvider([
            [tool_event("write_file", {"path": "hello.txt", "content": "from nova"})],
            [{"type": "text", "text": "Created hello.txt."}, DONE],
        ])
        agent = self.make_agent(provider)
        final = agent.run_turn("create hello.txt saying from nova")
        self.assertEqual((self.ws / "hello.txt").read_text(), "from nova")
        self.assertEqual(final, "Created hello.txt.")
        # second request must carry the tool result back to the model
        second = provider.seen_messages[1]
        tool_msgs = [m for m in second if m.get("role") == "tool"]
        self.assertTrue(tool_msgs and "Wrote" in tool_msgs[0]["content"])
        self.assertEqual(agent.session.total_usage["total_tokens"], 42)

    def test_text_fallback_tool_protocol(self):
        provider = StubProvider([
            [{"type": "text", "text":
              'Sure!\n```nova-tool\n{"name": "write_file", "arguments": '
              '{"path": "fb.txt", "content": "fallback works"}}\n```'}],
            [{"type": "text", "text": "done via fallback"}, DONE],
        ])
        agent = self.make_agent(provider)
        final = agent.run_turn("write fb.txt via fallback protocol")
        self.assertEqual((self.ws / "fb.txt").read_text(), "fallback works")
        self.assertEqual(final, "done via fallback")

    def test_plain_answer_no_tools(self):
        provider = StubProvider([
            [{"type": "text", "text": "It is a test file."}, DONE],
        ])
        agent = self.make_agent(provider)
        self.assertEqual(agent.run_turn("what is this?"), "It is a test file.")

    def test_plan_mode_blocks_model_write(self):
        provider = StubProvider([
            [tool_event("write_file", {"path": "nope.txt", "content": "x"})],
            [{"type": "text", "text": "Understood, plan only — no file written."}, DONE],
        ])
        agent = self.make_agent(provider, mode="plan")
        agent.run_turn("write nope.txt")
        self.assertFalse((self.ws / "nope.txt").exists())
        tool_msgs = [m for m in provider.seen_messages[1] if m.get("role") == "tool"]
        self.assertIn("plan mode", tool_msgs[0]["content"])


if __name__ == "__main__":
    unittest.main()
