"""Provider client against a fake OpenAI-compatible server (real HTTP)."""
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nova.config import Config, PRESETS
from nova.providers import Provider

SSE_LINES = [
    {"choices": [{"delta": {"content": "Hello "}, "finish_reason": None}]},
    {"choices": [{"delta": {"content": "world"}, "finish_reason": None}]},
    {"choices": [
        {"delta": {"tool_calls": [
            {"index": 0, "id": "call_9",
             "function": {"name": "read_file", "arguments": "{\"pa"}}
        ]}, "finish_reason": None}
    ]},
    {"choices": [
        {"delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": "th\": \"x.py\"}"}}
        ]}, "finish_reason": "tool_calls"}
    ]},
    {"choices": [], "usage": {"total_tokens": 7}},
]


class FakeHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "stub-model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for chunk in SSE_LINES:
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


class ProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def make_provider(self):
        cfg = Config(provider="custom", model="stub-model",
                     base_url=f"http://127.0.0.1:{self.port}/v1")
        return Provider(cfg)

    def test_stream_text_and_tool_reassembly(self):
        events = list(self.make_provider().stream_chat(
            [{"role": "user", "content": "hi"}], tools=[{"type": "function"}]))
        text = "".join(e["text"] for e in events if e["type"] == "text")
        calls = [e["call"] for e in events if e["type"] == "tool_call"]
        done = [e for e in events if e["type"] == "done"][0]
        self.assertEqual(text, "Hello world")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "read_file")
        self.assertEqual(json.loads(calls[0]["arguments"]), {"path": "x.py"})
        self.assertEqual(done["usage"]["total_tokens"], 7)
        self.assertEqual(done["finish_reason"], "tool_calls")

    def test_list_models_and_health(self):
        provider = self.make_provider()
        self.assertEqual(provider.list_models(), ["stub-model"])
        ok, msg = provider.health_check()
        self.assertTrue(ok, msg)

    def test_presets_cover_free_and_local(self):
        for name in ("ollama", "lmstudio", "llamacpp", "openrouter", "groq", "gemini"):
            self.assertIn(name, PRESETS)
        self.assertIn("localhost", PRESETS["ollama"].base_url)
        # env-key providers must declare where their key comes from
        self.assertTrue(PRESETS["openrouter"].api_key_env)
        self.assertTrue(PRESETS["groq"].api_key_env)


class ConfigTests(unittest.TestCase):
    def test_unknown_provider_flagged(self):
        cfg = Config(provider="nope", model="m")
        self.assertTrue(any("unknown provider" in p for p in cfg.validate()))

    def test_missing_key_flagged_for_cloud(self):
        import os
        saved = os.environ.pop("OPENROUTER_API_KEY", None)
        try:
            cfg = Config(provider="openrouter")
            cfg.api_key = ""
            self.assertTrue(any("API key" in p for p in cfg.validate()))
        finally:
            if saved is not None:
                os.environ["OPENROUTER_API_KEY"] = saved

    def test_local_needs_no_key(self):
        cfg = Config(provider="ollama")
        self.assertEqual(cfg.validate(), [])


if __name__ == "__main__":
    unittest.main()
