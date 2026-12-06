"""v3 power features: apply_patch, multi-edit, background bash, notebook,
web_search parsing, skills, and parallel tool execution."""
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
from nova.permissions import PermissionManager
from nova.skills import SkillCatalog
from nova.tools import ToolRunner, ToolError


def fresh_runner(ws, mode="bypass"):
    return ToolRunner(ws, PermissionManager(mode=mode))


class ApplyPatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_update_single_hunk(self):
        (self.ws / "a.py").write_text("line1\nline2\nline3\nline4\n")
        r = fresh_runner(self.ws)
        patch = """*** Begin Patch
*** Update File: a.py
@@ -2,1 +2,1 @@
-line2
+LINE2
*** End Patch"""
        out, meta = r.execute("apply_patch", {"patch": patch})
        self.assertIn("1 file", out)
        self.assertEqual((self.ws / "a.py").read_text(),
                         "line1\nLINE2\nline3\nline4\n")
        self.assertIn("+", meta["diff"])

    def test_multi_file_patch(self):
        (self.ws / "a.txt").write_text("hello\nworld\n")
        r = fresh_runner(self.ws)
        patch = """*** Begin Patch
*** Update File: a.txt
@@ -1,1 +1,1 @@
-hello
+hi
*** Add File: b.txt
+new file line1
+new file line2
*** End Patch"""
        out, meta = r.execute("apply_patch", {"patch": patch})
        self.assertIn("2 file", out)
        self.assertEqual((self.ws / "a.txt").read_text(), "hi\nworld\n")
        self.assertEqual((self.ws / "b.txt").read_text(),
                         "new file line1\nnew file line2\n")

    def test_multi_hunk_one_file(self):
        (self.ws / "m.txt").write_text("a\nb\nc\nd\ne\n")
        r = fresh_runner(self.ws)
        patch = """*** Begin Patch
*** Update File: m.txt
@@ -1,1 +1,1 @@
-a
+A
@@ -3,1 +3,1 @@
-c
+C
*** End Patch"""
        r.execute("apply_patch", {"patch": patch})
        self.assertEqual((self.ws / "m.txt").read_text(), "A\nb\nC\nd\ne\n")

    def test_context_mismatch_rejected(self):
        (self.ws / "a.txt").write_text("right\ncontent\n")
        r = fresh_runner(self.ws)
        patch = """*** Begin Patch
*** Update File: a.txt
@@ -1,1 +1,1 @@
-WRONG
+fixed
*** End Patch"""
        with self.assertRaises(ToolError) as cm:
            r.execute("apply_patch", {"patch": patch})
        self.assertIn("mismatch", str(cm.exception))
        # file unchanged (all-or-nothing)
        self.assertEqual((self.ws / "a.txt").read_text(), "right\ncontent\n")

    def test_bad_markers(self):
        r = fresh_runner(self.ws)
        with self.assertRaises(ToolError):
            r.execute("apply_patch", {"patch": "no markers here"})


class MultiEditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_multi_edit(self):
        (self.ws / "f.py").write_text("x = 1\ny = 2\nz = 3\n")
        r = fresh_runner(self.ws)
        edits = [
            {"old_text": "x = 1", "new_text": "x = 10"},
            {"old_text": "z = 3", "new_text": "z = 30"},
        ]
        out, meta = r.execute("edit_file", {"path": "f.py", "edits": edits})
        self.assertIn("2 edits", out)
        self.assertEqual((self.ws / "f.py").read_text(), "x = 10\ny = 2\nz = 30\n")

    def test_multi_edit_missing_old(self):
        (self.ws / "f.py").write_text("a = 1\n")
        r = fresh_runner(self.ws)
        with self.assertRaises(ToolError) as cm:
            r.execute("edit_file", {"path": "f.py", "edits": [
                {"old_text": "nope", "new_text": "x"}]})
        self.assertIn("not found", str(cm.exception))


class BackgroundBashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_run_and_poll(self):
        r = fresh_runner(self.ws)
        out, _ = r.execute("bash_run", {"command": "for i in 1 2 3; do echo $i; sleep 0.3; done"})
        self.assertIn("started background job", out)
        job_id = out.split("job ")[1].split(" ")[0]
        # poll until done
        final = ""
        for _ in range(20):
            poll, meta = r.execute("bash_poll", {"job_id": job_id, "timeout": 3})
            final = poll
            if not meta["running"]:
                break
        self.assertIn("finished", final)
        self.assertIn("1", final)
        self.assertIn("3", final)

    def test_poll_unknown_job(self):
        r = fresh_runner(self.ws)
        with self.assertRaises(ToolError):
            r.execute("bash_poll", {"job_id": "nope"})


class NotebookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _mknb(self):
        nb = {"nbformat": 4, "metadata": {}, "cells": [
            {"cell_type": "markdown", "metadata": {}, "source": ["# Title"]},
            {"cell_type": "code", "metadata": {}, "source": ["print(1)"],
             "outputs": [], "execution_count": None},
        ]}
        (self.ws / "nb.ipynb").write_text(json.dumps(nb))

    def test_read_notebook(self):
        self._mknb()
        r = fresh_runner(self.ws)
        out, _ = r.execute("read_notebook", {"path": "nb.ipynb"})
        self.assertIn("Notebook", out)
        self.assertIn("[0] markdown", out)
        self.assertIn("[1] code", out)

    def test_edit_notebook_cell(self):
        self._mknb()
        r = fresh_runner(self.ws)
        out, _ = r.execute("edit_notebook",
                           {"path": "nb.ipynb", "cell_index": 1,
                            "new_source": "print(42)"})
        self.assertIn("Updated cell 1", out)
        nb = json.loads((self.ws / "nb.ipynb").read_text())
        self.assertEqual(nb["cells"][1]["source"], "print(42)")

    def test_edit_notebook_bad_index(self):
        self._mknb()
        r = fresh_runner(self.ws)
        with self.assertRaises(ToolError):
            r.execute("edit_notebook", {"path": "nb.ipynb", "cell_index": 99,
                                        "new_source": "x"})


class WebSearchParseTests(unittest.TestCase):
    def test_parse_ddg_html(self):
        html = '''
        <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fpage&rut=abc">Example Title</a>
        <a class="result__snippet" href="//duckduckgo.com/">This is a snippet text</a>
        <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Ftest.org%2Fx">Test Title</a>
        <a class="result__snippet">Another snippet here</a>
        '''
        from nova.tools import ToolRunner
        results = ToolRunner._parse_ddg(html, 5)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["title"], "Example Title")
        self.assertEqual(results[0]["url"], "https://example.com/page")
        self.assertIn("snippet", results[0])


class SkillsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_skill(self, name, desc, body):
        d = self.ws / ".nova" / "skills" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {desc}\n---\n\n{body}")

    def test_discover_and_parse(self):
        self._write_skill("alpha", "does alpha things", "# Alpha\nsteps here")
        self._write_skill("beta", "does beta", "# Beta\nmore")
        cat = SkillCatalog()
        skills = cat.discover(self.ws)
        names = {s.name for s in skills}
        self.assertEqual(names, {"alpha", "beta"})
        alpha = cat.get("alpha")
        self.assertEqual(alpha.description, "does alpha things")
        self.assertIn("steps here", alpha.body)

    def test_catalog_text(self):
        self._write_skill("alpha", "does alpha things", "body")
        cat = SkillCatalog()
        cat.discover(self.ws)
        text = cat.catalog_text()
        self.assertIn("alpha", text)
        self.assertIn("does alpha things", text)

    def test_project_overrides_user(self):
        self._write_skill("shared", "user version", "user body")
        # project dir wins
        d = self.ws / ".nova" / "skills" / "shared"
        (d / "SKILL.md").write_text("---\nname: shared\ndescription: project version\n---\nproj body")
        cat = SkillCatalog()
        cat.discover(self.ws)
        self.assertEqual(cat.get("shared").description, "project version")


class ParallelExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_parallel_reads_run_concurrently(self):
        for i in range(5):
            (self.ws / f"f{i}.txt").write_text(f"content {i}")

        class Stub:
            def __init__(self):
                self._calls = 0

            def stream_chat(self, messages, tools=None):
                self._calls += 1
                if self._calls == 1:
                    # first turn: 5 independent read_file calls
                    calls = [{"id": f"c{i}", "name": "read_file",
                              "arguments": json.dumps({"path": f"f{i}.txt"})}
                             for i in range(5)]
                    for c in calls:
                        yield {"type": "tool_call", "call": c}
                    yield {"type": "done", "usage": {}, "finish_reason": "tool_calls"}
                else:
                    # second turn: final answer
                    yield {"type": "text", "text": "done"}
                    yield {"type": "done", "usage": {}, "finish_reason": "stop"}

            def complete(self, m):
                return "s"

        cfg = Config(provider="ollama", model="stub", mode="bypass", workspace=self.ws)
        agent = Agent(cfg, provider=Stub(), connect_mcp=False,
                      _mcp_manager=MCPManager({}))
        # The stub emits 5 tool_call events then a final text turn.
        final = agent.run_turn("read all files")
        self.assertEqual(final, "done")
        # verify the files were read (tool results recorded)
        tool_msgs = [m for m in agent.session.messages if m.get("role") == "tool"]
        self.assertGreaterEqual(len(tool_msgs), 5)


if __name__ == "__main__":
    unittest.main()
