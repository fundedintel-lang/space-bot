"""LLM provider client — one OpenAI-compatible client for every backend.

Backends: Ollama, LM Studio, llama.cpp (all local/free), OpenRouter, Groq,
Gemini, OpenAI, DeepSeek, Together, or any custom OpenAI-compatible server.

Stdlib only (urllib). Streaming uses Server-Sent Events; tool-call deltas
are reassembled by index (some local servers send the whole call at once,
the cloud APIs send it token-by-token — both are handled).

Event protocol yielded by :meth:`Provider.stream_chat`::

    {"type": "text",      "text": str}
    {"type": "tool_call", "call": {"id": str, "name": str, "arguments": str}}
    {"type": "done",      "usage": {...}, "finish_reason": str}
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterator

from nova.config import Config


class ProviderError(RuntimeError):
    pass


def build_multipart(fields: dict[str, str], file_field: str, filename: str,
                    data: bytes, content_type: str) -> tuple[bytes, str]:
    """Build a multipart/form-data body. Returns (body, Content-Type header).

    Pure function — unit-tested without any network.
    """
    boundary = "----nova" + secrets.token_hex(12)
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
        chunks.append(f"{value}\r\n".encode())
    chunks.append(f"--{boundary}\r\n".encode())
    chunks.append(
        f'Content-Disposition: form-data; name="{file_field}"; '
        f'filename="{filename}"\r\n'.encode())
    chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode())
    chunks.append(data)
    chunks.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _short(err: Exception, limit: int = 400) -> str:
    msg = str(err).strip()
    return msg[:limit] + ("…" if len(msg) > limit else "")


class Provider:
    """Stateless-ish client bound to a Config (provider/model/url/key)."""

    def __init__(self, config: Config, timeout: float = 600.0):
        self.config = config
        self.timeout = timeout

    # -- HTTP plumbing ------------------------------------------------------
    def _request(self, method: str, path: str, payload: dict | None = None,
                 stream: bool = False):
        url = self.config.effective_base_url() + path
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "text/event-stream" if stream else "application/json")
        key = self.config.effective_api_key()
        if key:
            req.add_header("Authorization", f"Bearer {key}")
        if self.config.provider == "openrouter":
            req.add_header("X-Title", "Nova Code")
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500] if exc.fp else ""
            hint = _hint_for_status(exc.code, self.config)
            raise ProviderError(
                f"HTTP {exc.code} from {url}\n{body.strip()}\n{hint}".strip()
            ) from exc
        except urllib.error.URLError as exc:
            raise ProviderError(
                f"could not reach {url} ({_short(exc.reason) if hasattr(exc, 'reason') else _short(exc)})\n"
                + _hint_for_unreachable(self.config)
            ) from exc
        except (TimeoutError, OSError) as exc:
            raise ProviderError(f"request to {url} failed: {_short(exc)}") from exc

    # -- chat ----------------------------------------------------------------
    def stream_chat(self, messages: list[dict], tools: list[dict] | None = None,
                    ) -> Iterator[dict]:
        payload: dict = {
            "model": self.config.effective_model(),
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": self.config.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        resp = self._request("POST", "/chat/completions", payload, stream=True)
        tool_acc: dict[int, dict] = {}
        usage: dict = {}
        finish_reason = ""
        saw_anything = False

        try:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                if line.startswith("data:"):
                    line = line[5:].strip()
                if line == "[DONE]":
                    break
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                saw_anything = True
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    finish_reason = choice.get("finish_reason") or finish_reason
                    delta = choice.get("delta") or choice.get("message") or {}
                    text = delta.get("content")
                    if text:
                        yield {"type": "text", "text": text}
                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index", 0) or 0
                        slot = tool_acc.setdefault(
                            idx, {"id": "", "name": "", "arguments": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] = fn["name"]
                        args = fn.get("arguments", "")
                        if isinstance(args, dict):
                            slot["arguments"] += json.dumps(args)
                        elif args:
                            slot["arguments"] += args
        except ProviderError:
            raise
        except Exception as exc:  # broken pipe, decode issues mid-stream, …
            raise ProviderError(f"stream interrupted: {_short(exc)}") from exc
        finally:
            try:
                resp.close()
            except Exception:
                pass

        if not saw_anything:
            # Some servers ignore stream=true and return plain JSON. Fall back.
            yield from self._nonstream_chat(messages, tools)
            return

        for idx in sorted(tool_acc):
            call = tool_acc[idx]
            if call["name"]:
                if not call["id"]:
                    call["id"] = f"call_{idx}"
                yield {"type": "tool_call", "call": call}
        yield {"type": "done", "usage": usage, "finish_reason": finish_reason}

    def _nonstream_chat(self, messages, tools) -> Iterator[dict]:
        payload: dict = {
            "model": self.config.effective_model(),
            "messages": messages,
            "stream": False,
            "temperature": self.config.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        with self._request("POST", "/chat/completions", payload) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        if msg.get("content"):
            yield {"type": "text", "text": msg["content"]}
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            args = fn.get("arguments", "")
            yield {"type": "tool_call", "call": {
                "id": tc.get("id", ""),
                "name": fn.get("name", ""),
                "arguments": args if isinstance(args, str) else json.dumps(args),
            }}
        yield {"type": "done", "usage": data.get("usage") or {},
               "finish_reason": choice.get("finish_reason") or ""}

    def complete(self, messages: list[dict]) -> str:
        """Non-streaming one-shot completion (used for /compact summaries)."""
        text_parts: list[str] = []
        for event in self.stream_chat(messages, tools=None):
            if event["type"] == "text":
                text_parts.append(event["text"])
        return "".join(text_parts).strip()

    # -- audio transcription (for /voice) ---------------------------------------
    def transcribe_audio(self, path: str | Path, audio_model: str | None = None) -> str:
        """POST /audio/transcriptions. Needs a provider that offers it
        (OpenAI whisper-1, Groq whisper-large-v3, ...). Ollama/local servers
        generally do NOT — the error message says so clearly."""
        path = Path(path)
        if not path.exists():
            raise ProviderError(f"audio file not found: {path}")
        data = path.read_bytes()
        ctype = mimetypes.guess_type(path.name)[0] or "audio/wav"
        body, ctype_header = build_multipart(
            {"model": audio_model or self.config.audio_model},
            "file", path.name, data, ctype)
        url = self.config.effective_base_url() + "/audio/transcriptions"
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", ctype_header)
        key = self.config.effective_api_key()
        if key:
            req.add_header("Authorization", f"Bearer {key}")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300] if exc.fp else ""
            raise ProviderError(
                f"transcription failed (HTTP {exc.code}): {detail.strip()}\n"
                "This provider/model may not offer /audio/transcriptions. "
                "Try OpenAI (whisper-1) or Groq (whisper-large-v3) with "
                "NOVA_AUDIO_MODEL set, or use a local whisper.cpp server "
                "via --provider custom.") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ProviderError(f"transcription request failed: {_short(exc)}") from exc
        text = (payload.get("text") or "").strip()
        if not text:
            raise ProviderError("transcription returned empty text")
        return text

    # -- introspection --------------------------------------------------------
    def list_models(self) -> list[str]:
        with self._request("GET", "/models") as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        models = []
        for item in data.get("data") or data.get("models") or []:
            if isinstance(item, dict) and item.get("id"):
                models.append(item["id"])
            elif isinstance(item, str):
                models.append(item)
        return models

    def health_check(self) -> tuple[bool, str]:
        """(ok, message) — used by `nova doctor`."""
        try:
            models = self.list_models()
        except ProviderError as exc:
            return False, str(exc)
        except Exception as exc:
            return False, _short(exc)
        model = self.config.effective_model()
        if models and model not in models and self.config.provider in (
                "ollama", "lmstudio", "llamacpp"):
            return False, (
                f"server is up but model '{model}' is not loaded.\n"
                f"Available: {', '.join(models[:10])}\n"
                + ("Run: ollama pull " + model if self.config.provider == "ollama"
                   else "Load a model in your local server, then retry.")
            )
        return True, f"OK — {len(models)} model(s) visible" + (
            f", using '{model}'" if model else "")


def _hint_for_status(code: int, config: Config) -> str:
    if code in (401, 403):
        return ("Auth failed — check your API key "
                f"({', '.join(config.preset.api_key_env) or 'api_key in config'}).")
    if code == 404:
        return ("Model or endpoint not found — try `nova models` to list "
                "what this provider offers, then /model <name>.")
    if code == 429:
        return "Rate limited / quota hit — wait a bit, or switch provider with /provider."
    return "See `nova doctor` for a connectivity check."


def _hint_for_unreachable(config: Config) -> str:
    if config.provider == "ollama":
        return ("Is Ollama running? Start it with `ollama serve`, then: "
                "ollama pull qwen2.5-coder:7b")
    if config.provider == "lmstudio":
        return "Start the LM Studio local server (port 1234) and load a model."
    if config.provider == "llamacpp":
        return "Start llama-server with --api-key off / OpenAI-compat on (port 8080)."
    return "Check your internet connection, or try `nova doctor`."
