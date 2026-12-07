"""Plugin system — user-defined custom tools.

Claude Code is powerful but fixed. Nova lets you add your own tools as
plain Python files. A plugin is a `.py` file in:

  * ``~/.config/nova/plugins/``   (user-wide)
  * ``<workspace>/.nova/plugins/`` (project-wide, wins)

Each plugin file exposes one or more functions. Each function becomes a
tool. The function signature:

    def my_tool(args: dict, ctx: ToolContext) -> str:
        "One-line description shown to the model and /tools."
        ...
        return "result text for the model"

The first line of the docstring (or a `TOOL_DESC` string) is the tool
description. The function name (with `_` → `-`) is the tool name.

`ctx` (ToolContext) gives plugins: workspace path, permission manager,
config, and a helper to run subprocesses. Plugins are loaded once at
agent startup and their tool defs are merged into the tool surface.

Plugins are isolated: a crash in a plugin tool returns an error to the
model instead of breaking the agent.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ToolContext:
    workspace: Path
    permissions: object      # PermissionManager
    config: object           # Config

    def run(self, cmd: list[str], timeout: int = 60) -> str:
        """Run a subprocess in the workspace. Returns stdout+stderr."""
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, cwd=str(self.workspace),
                              encoding="utf-8", errors="replace")
        return (proc.stdout or "") + (proc.stderr or "")


class PluginTool:
    def __init__(self, name: str, description: str, fn, module: str):
        self.name = name
        self.description = description
        self.fn = fn
        self.module = module

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "args": {"type": "object",
                                 "description": "Arguments for the tool"}},
                    "required": ["args"],
                },
            },
        }

    def call(self, args: dict, ctx: ToolContext) -> str:
        # Plugins accept a single 'args' object; pass through.
        try:
            result = self.fn(args, ctx)
            if result is None:
                return "(plugin returned nothing)"
            return str(result)
        except Exception as exc:
            return f"plugin '{self.name}' error: {exc}"


def user_plugins_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "nova" / "plugins"


def project_plugins_dir(workspace: Path) -> Path:
    return Path(workspace) / ".nova" / "plugins"


def load_plugins(workspace: Path) -> list[PluginTool]:
    """Load all plugin tools from user + project dirs."""
    tools: list[PluginTool] = []
    seen: set[str] = set()
    for directory in (user_plugins_dir(), project_plugins_dir(workspace)):
        if not directory.exists():
            continue
        for py in sorted(directory.glob("*.py")):
            if py.name.startswith("_"):
                continue
            for tool in _load_module(py, directory):
                if tool.name not in seen:
                    seen.add(tool.name)
                    tools.append(tool)
    return tools


def _load_module(path: Path, directory: Path) -> list[PluginTool]:
    name = path.stem
    spec = importlib.util.spec_from_file_location(f"nova_plugin_{name}", path)
    if spec is None or spec.loader is None:
        return []
    module = importlib.util.module_from_spec(spec)
    # Make the plugin's own directory importable (for sibling imports).
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
    # Make ToolContext available to plugin modules without an explicit import.
    module.__dict__.setdefault("ToolContext", ToolContext)
    try:
        spec.loader.exec_module(module)
    except Exception:
        return []
    tools: list[PluginTool] = []
    for attr in dir(module):
        if attr.startswith("_"):
            continue
        fn = getattr(module, attr)
        if callable(fn) and getattr(fn, "__module__", "") == module.__name__:
            doc = (fn.__doc__ or "").strip().splitlines()
            description = doc[0] if doc else attr
            tool_name = attr.replace("_", "-")
            tools.append(PluginTool(tool_name, description, fn, name))
    return tools
