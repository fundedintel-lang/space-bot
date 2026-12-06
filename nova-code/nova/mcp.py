"""MCP (Model Context Protocol) client — stdio transport.

Nova can talk to any MCP server you configure in ``mcp.json``:

    ~/.config/nova/mcp.json          (user-wide)
    <workspace>/.nova/mcp.json       (project-wide, wins on conflict)

Format (the usual one):

    {
      "mcpServers": {
        "filesystem": {
          "command": "npx",
          "args": ["-y", "@modelcontextprotocol/server-filesystem", "/path"],
          "env": {}
        }
      }
    }

TOML also works in ``.nova.toml`` / user config:

    [mcp_servers.filesystem]
    command = "npx"
    args = ["-y", "..."]

Each server's tools are exposed to the model as ``mcp__<server>__<tool>``.
Tools annotated ``readOnlyHint: true`` are treated like read tools by the
permission gate; everything else asks first (like a write).

Transport: newline-delimited JSON-RPC 2.0 over the server's stdio —
exactly how most local MCP servers run. One reader thread per server
demultiplexes responses by request id; calls are serialised per server.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

from nova import __version__

PROTOCOL_VERSION = "2024-11-05"
REQUEST_TIMEOUT = 120.0


class MCPError(RuntimeError):
    pass


@dataclass
class MCPServerConfig:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)


def user_mcp_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "nova" / "mcp.json"


def _servers_from_json(path: Path) -> dict[str, MCPServerConfig]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out = {}
    for name, spec in (data.get("mcpServers") or {}).items():
        if isinstance(spec, dict) and spec.get("command"):
            out[name] = MCPServerConfig(
                name=name, command=str(spec["command"]),
                args=[str(a) for a in spec.get("args") or []],
                env={str(k): str(v) for k, v in (spec.get("env") or {}).items()})
    return out


def _servers_from_toml(data: dict) -> dict[str, MCPServerConfig]:
    out = {}
    for name, spec in (data.get("mcp_servers") or {}).items():
        if isinstance(spec, dict) and spec.get("command"):
            out[name] = MCPServerConfig(
                name=name, command=str(spec["command"]),
                args=[str(a) for a in spec.get("args") or []],
                env={str(k): str(v) for k, v in (spec.get("env") or {}).items()})
    return out


def load_mcp_servers(workspace: Path) -> dict[str, MCPServerConfig]:
    """User config first, workspace overrides by server name."""
    servers = _servers_from_json(user_mcp_path())
    # TOML user config
    try:
        import tomllib
        user_toml = Path.home() / ".config" / "nova" / "config.toml"
        if os.environ.get("XDG_CONFIG_HOME"):
            user_toml = Path(os.environ["XDG_CONFIG_HOME"]) / "nova" / "config.toml"
        if user_toml.exists():
            with user_toml.open("rb") as fh:
                servers.update(_servers_from_toml(tomllib.load(fh)))
    except Exception:
        pass
    servers.update(_servers_from_json(workspace / ".nova" / "mcp.json"))
    try:
        import tomllib
        proj_toml = workspace / ".nova.toml"
        if proj_toml.exists():
            with proj_toml.open("rb") as fh:
                servers.update(_servers_from_toml(tomllib.load(fh)))
    except Exception:
        pass
    return servers


# ---------------------------------------------------------------------------
# One server connection
# ---------------------------------------------------------------------------

class MCPClient:
    def __init__(self, cfg: MCPServerConfig):
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self._next_id = 0
        self._id_lock = threading.Lock()
        self._call_lock = threading.Lock()       # serialise requests on the wire
        self._pending: dict[int, queue.Queue] = {}
        self._reader: threading.Thread | None = None
        self.server_info: dict = {}
        self.tools: list[dict] = []

    # -- lifecycle ------------------------------------------------------------
    def start(self) -> None:
        if self.proc is not None:
            return
        env = {**os.environ, **self.cfg.env}
        try:
            self.proc = subprocess.Popen(
                [self.cfg.command, *self.cfg.args],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, bufsize=1, env=env)
        except (OSError, ValueError) as exc:
            raise MCPError(
                f"MCP server '{self.cfg.name}' failed to start "
                f"({self.cfg.command} {' '.join(self.cfg.args)}): {exc}") from exc
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        try:
            result = self._request("initialize", {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "nova-code", "version": __version__},
            })
        except MCPError as exc:
            self.close()
            raise MCPError(f"MCP server '{self.cfg.name}' handshake failed: {exc}") from exc
        self.server_info = result or {}
        self._notify("notifications/initialized", {})
        listed = self._request("tools/list", {}) or {}
        self.tools = listed.get("tools") or []

    def close(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            for stream in (self.proc.stdin, self.proc.stdout):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass
            self.proc = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # -- wire -------------------------------------------------------------------
    def _read_loop(self):
        assert self.proc is not None and self.proc.stdout is not None
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue  # server logging to stdout — ignore
                mid = msg.get("id")
                if isinstance(mid, int) and mid in self._pending:
                    self._pending[mid].put(msg)
                # notifications / server-initiated requests: ignored (v1)
        except (OSError, ValueError):
            pass
        finally:
            # Wake every waiter so nothing hangs forever on a dead server.
            for q in list(self._pending.values()):
                q.put({"error": {"message": f"MCP server '{self.cfg.name}' exited"}})

    def _send(self, payload: dict) -> None:
        if self.proc is None or self.proc.stdin is None:
            raise MCPError(f"MCP server '{self.cfg.name}' is not running")
        try:
            self.proc.stdin.write(json.dumps(payload) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise MCPError(f"writing to MCP server '{self.cfg.name}' failed: {exc}") from exc

    def _request(self, method: str, params: dict) -> dict | None:
        with self._id_lock:
            self._next_id += 1
            rid = self._next_id
        q: queue.Queue = queue.Queue()
        self._pending[rid] = q
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            try:
                msg = q.get(timeout=REQUEST_TIMEOUT)
            except queue.Empty:
                raise MCPError(
                    f"MCP server '{self.cfg.name}' did not answer '{method}' "
                    f"within {REQUEST_TIMEOUT:.0f}s")
            if "error" in msg:
                err = msg["error"]
                detail = err.get("message") if isinstance(err, dict) else str(err)
                raise MCPError(f"MCP '{self.cfg.name}' {method} error: {detail}")
            return msg.get("result")
        finally:
            self._pending.pop(rid, None)

    def _notify(self, method: str, params: dict) -> None:
        try:
            self._send({"jsonrpc": "2.0", "method": method, "params": params})
        except MCPError:
            pass

    # -- tools --------------------------------------------------------------------
    def call_tool(self, tool: str, arguments: dict) -> str:
        with self._call_lock:
            result = self._request("tools/call",
                                   {"name": tool, "arguments": arguments}) or {}
        parts: list[str] = []
        for block in result.get("content") or []:
            if isinstance(block, dict):
                if block.get("type") == "text" and block.get("text"):
                    parts.append(block["text"])
                elif block.get("type") == "image":
                    parts.append(f"[image content from MCP tool '{tool}']")
                else:
                    parts.append(json.dumps(block)[:2000])
        text = "\n".join(parts).strip()
        if result.get("isError"):
            text = f"[MCP tool error] {text or 'unknown error'}"
        return text or "(tool returned no content)"


# ---------------------------------------------------------------------------
# Manager: many servers, one flat mcp__server__tool namespace
# ---------------------------------------------------------------------------

class MCPManager:
    def __init__(self, servers: dict[str, MCPServerConfig] | None = None,
                 on_warn=None):
        self.configs = servers or {}
        self.on_warn = on_warn or (lambda msg: None)
        self.clients: dict[str, MCPClient] = {}
        self.errors: dict[str, str] = {}
        self._index: dict[str, tuple[str, str]] = {}   # full name -> (server, tool)
        self.readonly_tools: set[str] = set()

    @classmethod
    def from_workspace(cls, workspace: Path, on_warn=None) -> "MCPManager":
        return cls(load_mcp_servers(workspace), on_warn=on_warn)

    # -- lifecycle ------------------------------------------------------------
    def connect_all(self) -> None:
        for name, cfg in self.configs.items():
            client = MCPClient(cfg)
            try:
                client.start()
            except MCPError as exc:
                self.errors[name] = str(exc)
                self.on_warn(str(exc))
                continue
            self.clients[name] = client
            for tool in client.tools:
                tname = tool.get("name") or ""
                if not tname:
                    continue
                full = f"mcp__{name}__{tname}"
                self._index[full] = (name, tname)
                annotations = tool.get("annotations") or {}
                if annotations.get("readOnlyHint"):
                    self.readonly_tools.add(full)

    def close_all(self) -> None:
        for client in self.clients.values():
            client.close()
        self.clients.clear()

    @property
    def connected(self) -> bool:
        return bool(self.clients)

    # -- tool surface -------------------------------------------------------------
    def tool_defs(self) -> list[dict]:
        defs = []
        for full, (server, tname) in sorted(self._index.items()):
            tool = next((t for t in self.clients[server].tools
                         if t.get("name") == tname), {})
            params = tool.get("inputSchema") or {
                "type": "object", "properties": {}}
            if params.get("type") != "object":
                params = {"type": "object", "properties": {}}
            desc = (tool.get("description") or f"MCP tool {tname} from server '{server}'")
            defs.append({
                "type": "function",
                "function": {
                    "name": full,
                    "description": f"[MCP:{server}] {desc}",
                    "parameters": params,
                },
            })
        return defs

    def call(self, full_name: str, args: dict) -> str:
        target = self._index.get(full_name)
        if target is None:
            raise MCPError(
                f"unknown MCP tool '{full_name}'. "
                f"Available: {', '.join(sorted(self._index)) or '(none connected)'}")
        server, tname = target
        client = self.clients.get(server)
        if client is None or not client.running:
            raise MCPError(f"MCP server '{server}' is not running")
        return client.call_tool(tname, args or {})

    def status_lines(self) -> list[str]:
        lines = []
        for name in sorted(self.configs):
            if name in self.clients:
                c = self.clients[name]
                info = (c.server_info.get("serverInfo") or {})
                label = info.get("name") or name
                ver = f" v{info['version']}" if info.get("version") else ""
                tools = ", ".join(t.get("name", "?") for t in c.tools) or "(no tools)"
                lines.append(f"✓ {name} ({label}{ver}) — tools: {tools}")
            elif name in self.errors:
                lines.append(f"✗ {name} — {self.errors[name]}")
            else:
                lines.append(f"· {name} — not connected")
        return lines or ["(no MCP servers configured — add ~/.config/nova/mcp.json "
                         "or .nova/mcp.json)"]
