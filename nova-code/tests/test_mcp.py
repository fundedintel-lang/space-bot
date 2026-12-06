"""MCP client against a real (tiny) MCP stdio server subprocess."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nova.mcp import MCPError, MCPManager, MCPServerConfig, load_mcp_servers
from nova.permissions import PermissionManager
from nova.tools import ToolRunner

FAKE = Path(__file__).resolve().parent / "fake_mcp_server.py"


def fake_manager(**kw):
    cfg = MCPServerConfig(name="fake", command=sys.executable, args=[str(FAKE)])
    return MCPManager({"fake": cfg}, **kw)


class MCPTests(unittest.TestCase):
    def setUp(self):
        self.mgr = fake_manager()
        self.mgr.connect_all()

    def tearDown(self):
        self.mgr.close_all()

    def test_connects_and_lists_tools(self):
        self.assertTrue(self.mgr.connected, self.mgr.errors)
        names = [d["function"]["name"] for d in self.mgr.tool_defs()]
        self.assertEqual(names, ["mcp__fake__echo", "mcp__fake__shout"])
        for d in self.mgr.tool_defs():
            self.assertEqual(d["function"]["parameters"]["type"], "object")

    def test_readonly_hint_detected(self):
        self.assertIn("mcp__fake__echo", self.mgr.readonly_tools)
        self.assertNotIn("mcp__fake__shout", self.mgr.readonly_tools)

    def test_call_tool(self):
        self.assertEqual(self.mgr.call("mcp__fake__echo", {"message": "hi"}), "echo: hi")
        self.assertEqual(self.mgr.call("mcp__fake__shout", {"message": "hi"}), "HI")

    def test_unknown_tool_raises(self):
        with self.assertRaises(MCPError):
            self.mgr.call("mcp__fake__nope", {})

    def test_status_lines(self):
        lines = self.mgr.status_lines()
        self.assertTrue(any("fake" in l and "echo" in l for l in lines))

    def test_runner_dispatch_and_permissions(self):
        ws = Path(tempfile.mkdtemp())
        perms = PermissionManager(mode="plan",
                                  readonly_dynamic=set(self.mgr.readonly_tools))
        runner = ToolRunner(ws, perms, mcp_manager=self.mgr)
        # readOnlyHint tool passes even in plan mode
        out, _ = runner.execute("mcp__fake__echo", {"message": "plan-ok"})
        self.assertEqual(out, "echo: plan-ok")
        # non-readonly MCP tool is hard-denied in plan mode
        from nova.tools import ToolError
        with self.assertRaises(ToolError):
            runner.execute("mcp__fake__shout", {"message": "x"})

    def test_bad_server_reported_not_fatal(self):
        mgr = MCPManager({"bad": MCPServerConfig(
            name="bad", command="/nonexistent/binary-xyz")})
        mgr.connect_all()
        self.assertFalse(mgr.connected)
        self.assertIn("bad", mgr.errors)
        self.assertTrue(any("✗" in l for l in mgr.status_lines()))


class MCPConfigTests(unittest.TestCase):
    def test_load_from_workspace_json(self):
        ws = Path(tempfile.mkdtemp())
        (ws / ".nova").mkdir()
        (ws / ".nova" / "mcp.json").write_text(json.dumps({"mcpServers": {
            "demo": {"command": "npx", "args": ["-y", "some-pkg"],
                     "env": {"KEY": "v"}}}}))
        servers = load_mcp_servers(ws)
        self.assertIn("demo", servers)
        self.assertEqual(servers["demo"].command, "npx")
        self.assertEqual(servers["demo"].env["KEY"], "v")


if __name__ == "__main__":
    unittest.main()
