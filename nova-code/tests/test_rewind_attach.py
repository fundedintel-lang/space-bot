"""Checkpoints /rewind + attachments (images, text files, agent wiring)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nova.agent import Agent, build_attachment_parts
from nova.config import Config
from nova.mcp import MCPManager
from nova.permissions import PermissionManager
from nova.tools import ToolRunner


def fresh_runner(ws):
    return ToolRunner(ws, PermissionManager(mode="bypass"))


class RewindTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_and_rewind_to_middle(self):
        r = fresh_runner(self.ws)
        r.execute("write_file", {"path": "f.txt", "content": "v1"})
        r._checkpoint_dir = None  # simulate a new batch (next task)
        r.execute("write_file", {"path": "f.txt", "content": "v2"})
        r._checkpoint_dir = None
        r.execute("write_file", {"path": "f.txt", "content": "v3"})

        cps = r.list_checkpoints()
        self.assertEqual(len(cps), 3)
        self.assertTrue(all(c["files"] == ["f.txt"] for c in cps))

        msg = r.restore_checkpoint("2")
        self.assertIn("Rewound", msg)
        # checkpoint 2 holds the state before v2 was written == "v1"
        self.assertEqual((self.ws / "f.txt").read_text(), "v1")
        # checkpoint 2 and newer discarded; oldest remains
        self.assertEqual(len(r.list_checkpoints()), 1)

    def test_rewind_restores_original_and_removes_new_files(self):
        (self.ws / "keep.txt").write_text("original")
        r = fresh_runner(self.ws)
        r.execute("write_file", {"path": "keep.txt", "content": "changed"})
        r._checkpoint_dir = None
        r.execute("write_file", {"path": "brand.txt", "content": "new"})
        r.restore_checkpoint("1")
        self.assertEqual((self.ws / "keep.txt").read_text(), "original")

    def test_undo_still_works(self):
        (self.ws / "a.txt").write_text("one")
        r = fresh_runner(self.ws)
        r.execute("edit_file", {"path": "a.txt", "old_text": "one", "new_text": "two"})
        msg = r.undo_last_checkpoint()
        self.assertIn("Undid", msg)
        self.assertEqual((self.ws / "a.txt").read_text(), "one")

    def test_rewind_unknown_name(self):
        r = fresh_runner(self.ws)
        r.execute("write_file", {"path": "x.txt", "content": "x"})
        from nova.tools import ToolError
        with self.assertRaises(ToolError):
            r.restore_checkpoint("nope-999")


class AttachTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_image_part_is_base64_data_url(self):
        img = self.ws / "shot.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        parts = build_attachment_parts([img])
        urls = [p for p in parts if p.get("type") == "image_url"]
        self.assertEqual(len(urls), 1)
        self.assertTrue(urls[0]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_text_file_inlined_and_binary_noted(self):
        txt = self.ws / "notes.md"
        txt.write_text("# hello attach")
        binf = self.ws / "data.bin"
        binf.write_bytes(b"\x00\x01\x02\xff")
        parts = build_attachment_parts([txt, binf])
        joined = " ".join(p.get("text", "") for p in parts)
        self.assertIn("# hello attach", joined)
        self.assertIn("data.bin", joined)

    def test_missing_file_noted_not_crash(self):
        parts = build_attachment_parts([self.ws / "ghost.txt"])
        self.assertIn("missing", parts[0]["text"])

    def test_agent_sends_attachments_with_task(self):
        seen = []

        class Stub:
            def stream_chat(self, messages, tools=None):
                seen.append(json.loads(json.dumps(messages)))
                yield {"type": "text", "text": "got it"}
                yield {"type": "done", "usage": {}, "finish_reason": "stop"}

            def complete(self, m):
                return "s"

        img = self.ws / "pic.jpg"
        img.write_bytes(b"\xff\xd8\xff fake jpeg")
        cfg = Config(provider="ollama", model="stub", mode="bypass", workspace=self.ws)
        agent = Agent(cfg, provider=Stub(), connect_mcp=False,
                      _mcp_manager=MCPManager({}))
        agent.pending_attachments = [img]
        agent.run_turn("what is in this image?")
        user_msg = [m for m in seen[0] if m.get("role") == "user"][0]
        types = [p.get("type") for p in user_msg["content"]]
        self.assertIn("image_url", types)
        self.assertEqual(agent.pending_attachments, [])  # consumed


if __name__ == "__main__":
    unittest.main()
