"""v4 features: hooks, permission rules, git workflow, memory,
custom slash commands, output styles, themes."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nova.commands import CustomCommand, load_commands
from nova.hooks import HookRunner, load_hooks
from nova.memory import Memory, append_memory, load_memory, replace_section
from nova.permissions import PermissionManager
from nova.prompt import OUTPUT_STYLES, build_system_prompt
from nova.themes import THEMES, apply_theme
from nova.tools import ToolRunner, ToolError


class HooksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_hooks(self, hooks):
        (self.ws / ".nova").mkdir(exist_ok=True)
        (self.ws / ".nova" / "hooks.json").write_text(json.dumps(hooks))

    def test_pre_tool_use_blocks(self):
        self._write_hooks({"hooks": {"PreToolUse": [
            {"matcher": "bash", "command": "exit 1"}]}})
        runner = HookRunner(self.ws)
        result = runner.fire("PreToolUse", tool="bash", summary="ls")
        self.assertTrue(result.blocked)

    def test_pre_tool_use_passes(self):
        self._write_hooks({"hooks": {"PreToolUse": [
            {"matcher": "bash", "command": "echo ok"}]}})
        runner = HookRunner(self.ws)
        result = runner.fire("PreToolUse", tool="bash", summary="ls")
        self.assertFalse(result.blocked)
        self.assertTrue(result.notes)

    def test_matcher_filters(self):
        self._write_hooks({"hooks": {"PreToolUse": [
            {"matcher": "read_file", "command": "exit 1"}]}})
        runner = HookRunner(self.ws)
        # bash doesn't match the read_file matcher
        result = runner.fire("PreToolUse", tool="bash", summary="ls")
        self.assertFalse(result.blocked)

    def test_post_tool_use_runs(self):
        self._write_hooks({"hooks": {"PostToolUse": [
            {"matcher": "write_file", "command": "echo done"}]}})
        runner = HookRunner(self.ws)
        result = runner.fire("PostToolUse", tool="write_file", summary="x")
        self.assertFalse(result.blocked)
        self.assertTrue(result.notes)

    def test_load_hooks_project_wins(self):
        (self.ws / ".nova").mkdir()
        (self.ws / ".nova" / "hooks.json").write_text(json.dumps(
            {"hooks": {"PreToolUse": [{"matcher": "", "command": "echo p"}]}}))
        hooks = load_hooks(self.ws)
        self.assertIn("PreToolUse", hooks)


class PermissionRulesTests(unittest.TestCase):
    def test_denied_tools_hard_block(self):
        perms = PermissionManager(mode="ask", denied_tools={"bash"})
        self.assertTrue(perms.is_hard_denied("bash"))
        self.assertFalse(perms.check("bash", "ls"))

    def test_allowed_tools_never_ask(self):
        perms = PermissionManager(mode="ask", allowed_tools={"bash"})
        self.assertFalse(perms.needs_ask("bash"))
        # no confirmer needed because allowed
        self.assertTrue(perms.check("bash", "ls"))

    def test_deny_beats_allow(self):
        perms = PermissionManager(mode="ask",
                                  allowed_tools={"bash"},
                                  denied_tools={"bash"})
        self.assertTrue(perms.is_hard_denied("bash"))
        self.assertFalse(perms.check("bash", "ls"))


class GitToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _git(self, *args):
        import subprocess
        subprocess.run(["git", "init", "-q"], cwd=self.ws, check=True)
        subprocess.run(["git", "config", "user.email", "t@t.co"], cwd=self.ws, check=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=self.ws, check=True)
        for a in args:
            subprocess.run(a, cwd=self.ws, check=True,
                           capture_output=True)

    def test_git_status_and_log(self):
        self._git()
        (self.ws / "a.txt").write_text("x")
        r = ToolRunner(self.ws, PermissionManager(mode="bypass"))
        out, _ = r.execute("git_status", {})
        self.assertIn("a.txt", out)
        r.execute("git_commit", {"message": "init", "paths": ["a.txt"]})
        out, _ = r.execute("git_log", {"count": 5})
        self.assertIn("init", out)

    def test_git_commit(self):
        self._git()
        (self.ws / "a.txt").write_text("x")
        r = ToolRunner(self.ws, PermissionManager(mode="bypass"))
        out, meta = r.execute("git_commit", {"message": "first", "paths": ["a.txt"]})
        self.assertEqual(meta["exit_code"], 0)
        # now log shows the commit
        out, _ = r.execute("git_log", {"count": 5})
        self.assertIn("first", out)

    def test_git_branch(self):
        self._git()
        (self.ws / "a.txt").write_text("x")
        r = ToolRunner(self.ws, PermissionManager(mode="bypass"))
        r.execute("git_commit", {"message": "init", "paths": ["a.txt"]})
        r.execute("git_branch", {"name": "feature"})
        out, _ = r.execute("git_branch", {})
        self.assertIn("feature", out)

    def test_git_stash(self):
        self._git()
        (self.ws / "a.txt").write_text("x")
        r = ToolRunner(self.ws, PermissionManager(mode="bypass"))
        r.execute("git_commit", {"message": "init", "paths": ["a.txt"]})
        (self.ws / "a.txt").write_text("modified")
        r.execute("git_stash", {"action": "push"})
        out, _ = r.execute("git_stash", {"action": "list"})
        self.assertIn("stash", out.lower())


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_and_read(self):
        mem = Memory(self.ws)
        mem.write("remember this fact")
        text = mem.read()
        self.assertIn("remember this fact", text)
        self.assertIn("Nova Memory", text)

    def test_section_replace(self):
        mem = Memory(self.ws)
        mem.write("original", section="prefs")
        self.assertTrue(replace_section(self.ws, "prefs", "updated"))
        self.assertIn("updated", mem.read())
        self.assertNotIn("original", mem.read())

    def test_section_missing_appends(self):
        mem = Memory(self.ws)
        mem.write("new section content", section="brand-new")
        self.assertIn("brand-new", mem.read())

    def test_memory_tools_via_runner(self):
        r = ToolRunner(self.ws, PermissionManager(mode="bypass"))
        r.execute("memory_write", {"text": "durable fact"})
        out, _ = r.execute("memory_read", {})
        self.assertIn("durable fact", out)


class CustomCommandsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_cmd(self, name, body):
        d = self.ws / ".nova" / "commands"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.md").write_text(body)

    def test_load_and_parse(self):
        self._write_cmd("review", "---\ndescription: review a file\nagent: subagent\n---\n\nReview $1 carefully.")
        cmds = load_commands(self.ws)
        self.assertIn("review", cmds)
        self.assertEqual(cmds["review"].description, "review a file")
        self.assertEqual(cmds["review"].agent, "subagent")

    def test_render_args(self):
        c = CustomCommand(name="review", description="d",
                          body="Review $1 and $2 now.")
        out = c.render(["foo.py", "again"])
        self.assertIn("foo.py", out)
        self.assertIn("again", out)

    def test_render_leftover_stripped(self):
        c = CustomCommand(name="x", description="d", body="do $1 $2")
        out = c.render(["only"])
        # $2 unmatched -> stripped
        self.assertNotIn("$2", out)


class OutputStyleTests(unittest.TestCase):
    def test_styles_defined(self):
        for name in ("default", "concise", "full", "json"):
            self.assertIn(name, OUTPUT_STYLES)

    def test_concise_in_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            prompt = build_system_prompt(Path(td), "ask", "concise")
            self.assertIn("CONCISE", prompt)

    def test_json_in_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            prompt = build_system_prompt(Path(td), "ask", "json")
            self.assertIn("JSON", prompt)

    def test_default_no_style(self):
        with tempfile.TemporaryDirectory() as td:
            prompt = build_system_prompt(Path(td), "ask", "default")
            self.assertNotIn("Output style", prompt)


class ThemesTests(unittest.TestCase):
    def test_all_themes_defined(self):
        for name in ("default", "dark", "light", "mono"):
            self.assertIn(name, THEMES)

    def test_apply_theme_colored(self):
        t = apply_theme(True, "dark")
        self.assertTrue(all(v for v in t.values()))

    def test_apply_theme_no_color(self):
        t = apply_theme(False, "dark")
        self.assertTrue(all(v == "" for v in t.values()))


if __name__ == "__main__":
    unittest.main()
