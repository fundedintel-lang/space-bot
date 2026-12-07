"""Context compression: when the message history grows too long,
summarize older turns to free up context window space.

Keeps the recent N messages verbatim while summarizing the rest,
so the model retains task context without blowing the context limit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass


# Threshold: when history exceeds this, compress the oldest portion.
DEFAULT_COMPRESS_THRESHOLD = 40
# How many recent messages to keep verbatim after compression.
DEFAULT_KEEP_RECENT = 12
# Target summary length (rough tokens).
DEFAULT_SUMMARY_TARGET = 800


@dataclass
class CompressionReport:
    was_compressed: bool = False
    messages_before: int = 0
    messages_after: int = 0
    summarized_count: int = 0
    summary_preview: str = ""


def needs_compression(messages: list[dict], threshold: int = DEFAULT_COMPRESS_THRESHOLD) -> bool:
    """Return True if the message list is long enough to compress."""
    return len(messages) > threshold


def summarize_messages(messages: list[dict], max_chars: int = DEFAULT_SUMMARY_TARGET) -> str:
    """Produce a compact summary of a list of messages.

    Extracts the key information: user requests, tool calls made,
    results, and decisions — without full verbatim content.
    """
    lines: list[str] = []
    total = 0
    for m in messages:
        role = m.get("role", "?")
        content = m.get("content", "")
        if isinstance(content, list):
            # multi-part content
            parts = []
            for c in content:
                if isinstance(c, dict) and c.get("type") == "text":
                    parts.append(c.get("text", ""))
            content = " ".join(parts)
        if not content:
            continue
        # truncate each message to keep summary compact
        snippet = str(content).strip().replace("\n", " ")
        if len(snippet) > 120:
            snippet = snippet[:120] + "…"
        entry = f"[{role}] {snippet}"
        if total + len(entry) > max_chars:
            break
        lines.append(entry)
        total += len(entry)
    if not lines:
        return "(no conversation history to summarize)"
    header = "## Conversation summary (earlier turns compressed)\n"
    return header + "\n".join(lines)


def compress_messages(
    messages: list[dict],
    threshold: int = DEFAULT_COMPRESS_THRESHOLD,
    keep_recent: int = DEFAULT_KEEP_RECENT,
) -> tuple[list[dict], CompressionReport]:
    """Compress message history in place.

    Returns (new_messages, report). If compression isn't needed,
    returns the original list with was_compressed=False.
    """
    report = CompressionReport(messages_before=len(messages))
    if not needs_compression(messages, threshold):
        return messages, report

    # Split: older messages to summarize + recent to keep verbatim
    split_at = len(messages) - keep_recent
    if split_at <= 0:
        return messages, report

    older = messages[:split_at]
    recent = messages[split_at:]

    summary_text = summarize_messages(older)

    # Build new message list: system message (if any) + summary + recent
    new_messages: list[dict] = []
    # Keep original system message if present
    for m in recent:
        if m.get("role") == "system":
            continue  # we'll add system at top
    system_msgs = [m for m in messages if m.get("role") == "system"]
    new_messages.extend(system_msgs)
    new_messages.append({
        "role": "system",
        "content": f"{summary_text}\n\n[Note: earlier turns have been "
                   f"compressed into this summary. Recent messages below "
                   f"are shown verbatim.]",
    })
    new_messages.extend(recent)

    report.was_compressed = True
    report.messages_after = len(new_messages)
    report.summarized_count = len(older)
    report.summary_preview = summary_text[:200]
    return new_messages, report


def estimate_tokens(messages: list[dict]) -> int:
    """Rough token estimate: ~4 chars per token."""
    total = 0
    for m in messages:
        content = m.get("content", "")
        if isinstance(content, list):
            for c in content:
                if isinstance(c, dict):
                    total += len(str(c.get("text", "")))
        else:
            total += len(str(content))
    return max(1, total // 4)
