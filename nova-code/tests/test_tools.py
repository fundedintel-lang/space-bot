"""Tools: file ops, sandboxing, permissions, checkpoints/undo."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nova.permissions import PermissionManager
from nova.tools import ToolError, ToolRunner


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        self.perms = PermissionManager(mode="bypass")
        self.runner = ToolRunner(self.ws, self.perms)

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_read_edit_roundtrip(self):
        out, meta = self.runner.execute("write_file",
                                        {"path": "a.txt", "content": "hello\nworld\n"})
        self.assertIn("Wrote", out)
        text, _ = self.runner.execute("read_file", {"path": "a.txt"})
        self.assertIn("hello", text)
        self.assertIn("1 | hello", text)
        out, meta = self.runner.execute("edit_file", {
            "path": "a.txt", "old_text": "world", "new_text": "nova"})
        self.assertIn("Edited", out)
        self.assertIn("+nova", meta["diff"])
        self.assertEqual((self.ws / "a.txt").read_text(), "hello\nnova\n")

    def test_edit_requires_unique_match(self):
        (self.ws / "b.py").write_text("x = 1\nx = 1\n")
        with self.assertRaises(ToolError):
            self.runner.execute("edit_file",
                                {"path": "b.py", "old_text": "x = 1", "new_text": "x = 2"})
        with self.assertRaises(ToolError):
            self.runner.execute("edit_file",
                                {"path": "b.py", "old_text": "missing", "new_text": "y"})

    def test_path_escape_blocked(self):
        with self.assertRaises(ToolError):
            self.runner.execute("read_file", {"path": "../outside.txt"})
        with self.assertRaises(ToolError):
            self.runner.execute("write_file", {"path": "/tmp/evil.txt", "content": "x"})

    def test_grep_and_glob_and_list(self):
        (self.ws / "src").mkdir()
        (self.ws / "src" / "m.py").write_text("def magic():\n    return 42\n")
        (self.ws / "README.md").write_text("# magic project\n")
        hits, _ = self.runner.execute("grep", {"pattern": "magic", "glob": "*.py"})
        self.assertIn("m.py:1", hits)
        found, _ = self.runner.execute("glob", {"pattern": "src/**/*.py"})
        self.assertIn("m.py", found)
        tree, _ = self.runner.execute("list_files", {})
        self.assertIn("src/", tree)

    def test_bash_runs_in_workspace(self):
        (self.ws / "marker.txt").write_text("here")
        out, meta = self.runner.execute("bash", {"command": "cat marker.txt"})
        self.assertIn("here", out)
        self.assertEqual(meta["exit_code"], 0)

    def test_undo_restores_and_removes(self):
        (self.ws / "keep.txt").write_text("original")
        self.runner.execute("write_file", {"path": "keep.txt", "content": "changed"})
        self.runner.execute("write_file", {"path": "new.txt", "content": "brand new"})
        msg = self.runner.undo_last_checkpoint()
        self.assertIn("restored", msg)
        self.assertEqual((self.ws / "keep.txt").read_text(), "original")
        self.assertFalse((self.ws / "new.txt").exists())

    def test_plan_mode_denies_writes(self):
        plan = PermissionManager(mode="plan")
        runner = ToolRunner(self.ws, plan)
        with self.assertRaises(ToolError) as cm:
            runner.execute("write_file", {"path": "x.txt", "content": "x"})
        self.assertIn("plan mode", str(cm.exception))
        # reads still fine
        (self.ws / "y.txt").write_text("data")
        out, _ = runner.execute("read_file", {"path": "y.txt"})
        self.assertIn("data", out)

    def test_ask_mode_uses_confirmer(self):
        answers = iter([False, True])
        perms = PermissionManager(mode="ask", confirmer=lambda t, s: next(answers))
        runner = ToolRunner(self.ws, perms)
        with self.assertRaises(ToolError):
            runner.execute("write_file", {"path": "z.txt", "content": "z"})
        runner.execute("write_file", {"path": "z.txt", "content": "z"})
        self.assertTrue((self.ws / "z.txt").exists())


if __name__ == "__main__":
    unittest.main()
