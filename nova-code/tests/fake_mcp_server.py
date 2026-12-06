"""A tiny real MCP stdio server used by the tests (not a test itself).

Implements initialize / tools/list / tools/call over newline JSON-RPC,
exactly like a normal MCP server process would.
"""
import json
import sys


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = msg.get("method", "")
        mid = msg.get("id")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake-mcp", "version": "1.0"},
            }})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                {"name": "echo",
                 "description": "Echo back the message argument",
                 "inputSchema": {"type": "object", "properties": {
                     "message": {"type": "string"}}, "required": ["message"]},
                 "annotations": {"readOnlyHint": True}},
                {"name": "shout",
                 "description": "Uppercase the message argument",
                 "inputSchema": {"type": "object", "properties": {
                     "message": {"type": "string"}}, "required": ["message"]}},
            ]}})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            message = (params.get("arguments") or {}).get("message", "")
            if name == "echo":
                text = f"echo: {message}"
            elif name == "shout":
                text = str(message).upper()
            else:
                send({"jsonrpc": "2.0", "id": mid, "error": {
                    "code": -32601, "message": f"unknown tool {name}"}})
                continue
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": text}], "isError": False}})
        elif mid is not None:
            send({"jsonrpc": "2.0", "id": mid, "error": {
                "code": -32601, "message": f"method not found: {method}"}})


if __name__ == "__main__":
    main()
