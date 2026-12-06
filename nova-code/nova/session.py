"""Conversation session: message history, token estimate, compaction, disk save.

Sessions persist as JSON under <workspace>/.nova/sessions/ so `--resume`
and `--continue` work across runs. Compaction summarises the middle of a
long conversation with the model itself and keeps the tail verbatim.
"""

from __future__ import annotations

import json
import time
from pathlib import Path


def _sanitised(messages: list[dict]) -> list[dict]:
    """Copy messages for disk: replace bulky base64 image data with a note,
    so saved sessions stay small (and secrets/base64 don't pile up)."""
    clean = json.loads(json.dumps(messages))
    for m in clean:
        content = m.get("content")
        if isinstance(content, list):
            new_parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    url = (part.get("image_url") or {}).get("url", "")
                    if len(url) > 1000:
                        mime = url[5:].split(";")[0] if url.startswith("data:") else "image"
                        new_parts.append({"type": "text",
                                          "text": f"[attached {mime} omitted from saved session]"})
                        continue
                new_parts.append(part)
            m["content"] = new_parts
    return clean


def estimate_tokens(messages: list[dict]) -> int:
    """Rough chars/4 estimate — good enough for compaction triggers."""
    total = 0
    for m in messages:
        content = m.get("content") or ""
        if isinstance(content, list):
            content = " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
        total += len(str(content)) + len(str(m.get("tool_calls") or ""))
    return total // 4


class Session:
    def __init__(self, workspace: Path, system_prompt: str = ""):
        self.workspace = workspace
        self.messages: list[dict] = []
        if system_prompt:
            self.messages.append({"role": "system", "content": system_prompt})
        self.total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self.turns = 0
        self.started_at = time.time()

    # -- history ---------------------------------------------------------------
    def add_user(self, text: str):
        self.messages.append({"role": "user", "content": text})
        self.turns += 1

    def add_assistant(self, text: str, tool_calls: list[dict] | None = None):
        msg: dict = {"role": "assistant", "content": text or ""}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        self.messages.append(msg)

    def add_tool_result(self, tool_call_id: str, name: str, content: str):
        self.messages.append({
            "role": "tool", "tool_call_id": tool_call_id,
            "name": name, "content": content,
        })

    def add_usage(self, usage: dict):
        for k in self.total_usage:
            try:
                self.total_usage[k] += int(usage.get(k) or 0)
            except (TypeError, ValueError):
                pass

    def tokens_estimate(self) -> int:
        return estimate_tokens(self.messages)

    def clear(self, system_prompt: str | None = None):
        keep = system_prompt
        if keep is None and self.messages and self.messages[0]["role"] == "system":
            keep = self.messages[0]["content"]
        self.messages = [{"role": "system", "content": keep}] if keep else []

    # -- compaction ---------------------------------------------------------------
    def compact(self, summarise) -> str:
        """summarise(messages)->str replaces the middle with one summary msg."""
        if len(self.messages) <= 8:
            return "Nothing to compact yet — conversation is short."
        system = self.messages[0] if self.messages[0]["role"] == "system" else None
        body = self.messages[1:] if system else self.messages
        keep_tail = 6
        middle, tail = body[:-keep_tail], body[-keep_tail:]
        transcript = []
        for m in middle:
            role = m.get("role", "?")
            content = m.get("content") or ""
            if m.get("tool_calls"):
                calls = ", ".join(tc["function"]["name"] for tc in m["tool_calls"])
                content = f"{content} [called: {calls}]"
            transcript.append(f"{role}: {str(content)[:800]}")
        summary = summarise("\n".join(transcript))
        new_messages = ([system] if system else []) + [
            {"role": "user",
             "content": "[Conversation compacted. Summary of earlier work:]\n" + summary},
            *tail,
        ]
        self.messages = new_messages
        return f"Compacted {len(middle)} messages into a summary (~{self.tokens_estimate()} tokens now)."

    # -- persistence ------------------------------------------------------------------
    def _dir(self) -> Path:
        d = self.workspace / ".nova" / "sessions"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save(self, name: str | None = None) -> Path:
        stamp = name or time.strftime("%Y%m%d-%H%M%S")
        path = self._dir() / f"{stamp}.json"
        path.write_text(json.dumps({
            "saved_at": time.time(), "turns": self.turns,
            "usage": self.total_usage, "messages": _sanitised(self.messages),
        }, indent=1), encoding="utf-8")
        # 'latest' pointer for --continue
        (self._dir() / "latest.json").write_text(
            json.dumps({"file": path.name}), encoding="utf-8")
        return path

    def load(self, name_or_latest: str = "latest") -> bool:
        d = self._dir()
        if name_or_latest == "latest":
            pointer = d / "latest.json"
            if not pointer.exists():
                return False
            target = d / json.loads(pointer.read_text(encoding="utf-8"))["file"]
        else:
            target = d / f"{name_or_latest}.json"
            if not target.exists():
                target = d / name_or_latest
        if not target.exists():
            return False
        data = json.loads(target.read_text(encoding="utf-8"))
        self.messages = data.get("messages") or []
        self.turns = int(data.get("turns") or 0)
        self.total_usage = data.get("usage") or self.total_usage
        return True

    def list_saved(self) -> list[str]:
        d = self._dir()
        return sorted(p.name for p in d.glob("*.json") if p.name != "latest.json")
