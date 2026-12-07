"""Agent types — specialized sub-agents with tuned toolsets and prompts.

Claude Code uses a few generic agents. Nova Code goes further: each agent
type is a *preset* — a curated system prompt, a restricted toolset, and a
mode — optimized for a job. This makes sub-agents far more reliable than a
generic "do the task" prompt.

Available types (see :data:`AGENT_TYPES`):

  explorer    — read-only, parallel, deep. Use for understanding code,
                finding files, auditing a module. Cannot write or run
                commands. Runs many reads concurrently.
  implementer — the default full-power agent. Reads, edits, runs commands,
                tests. Use for actually making changes.
  reviewer    — read-only, security/bug-focused. Review a diff or file
                for issues. Cannot change anything, returns findings.

The ``task`` tool gains a ``type`` argument (default ``implementer``) and
the sub-agent factory routes to the matching preset.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class AgentType:
    name: str
    description: str
    mode: str               # permission mode for the sub-agent
    tools: list[str] = field(default_factory=list)   # tool names allowed
    system_suffix: str = ""   # extra instructions appended to the prompt


# Which Nova tools each agent type may use. "*" is expanded to all core
# tools at build time; explicit lists restrict the agent.
AGENT_TYPES: dict[str, AgentType] = {
    "explorer": AgentType(
        name="explorer",
        description=(
            "Read-only code explorer. Understands code, finds files, "
            "maps architecture. Cannot write or run commands. Use for "
            "auditing, discovery, or research before implementation."),
        mode="plan",   # read-only enforced
        tools=["list_files", "read_file", "grep", "glob", "git_status",
               "git_diff", "git_log", "read_notebook", "fetch_url",
               "web_search", "memory_read"],
        system_suffix=(
            "You are an EXPLORER agent. Your job is to understand and report.\n"
            "- Read files thoroughly; trace data flow and call sites.\n"
            "- You CANNOT edit files or run commands (they are denied).\n"
            "- Be exhaustive but concise in your report: what you found, where, "
            "and why it matters. Quote exact file:line references."),
    ),
    "implementer": AgentType(
        name="implementer",
        description=(
            "Full-power implementation agent. Reads, edits, runs commands "
            "and tests. Use for making changes."),
        mode="auto",   # edits auto, shell asks (gated by parent confirmer)
        tools=["*"],
        system_suffix=(
            "You are an IMPLEMENTER agent. Your job is to make changes that "
            "work and are verified.\n"
            "- Read before editing. Make surgical, style-matching changes.\n"
            "- After changing code, run the relevant tests/build to verify.\n"
            "- If verification fails, fix the cause — don't just re-run.\n"
            "- Summarize: what changed, what you verified."),
    ),
    "reviewer": AgentType(
        name="reviewer",
        description=(
            "Read-only code reviewer. Finds bugs, security issues, and "
            "quality problems. Cannot change anything; returns findings."),
        mode="plan",   # read-only enforced
        tools=["list_files", "read_file", "grep", "glob", "git_status",
               "git_diff", "git_log", "read_notebook", "fetch_url"],
        system_suffix=(
            "You are a REVIEWER agent. Your job is to find real problems.\n"
            "- You CANNOT edit files or run commands (they are denied).\n"
            "- Review for bugs, security, error handling, consistency.\n"
            "- For each issue give: severity, file:line, problem, fix.\n"
            "- If clean, say so explicitly and list what you checked."),
    ),
}


def list_agent_types() -> list[str]:
    """Names of all available agent types."""
    return list(AGENT_TYPES)

def get_agent_type(name: str) -> AgentType:
    """Return the AgentType by name, or the implementer default."""
    return AGENT_TYPES.get((name or "").lower(), AGENT_TYPES["implementer"])


def catalog_text() -> str:
    lines = ["Agent types (use as task type):"]
    for name, t in AGENT_TYPES.items():
        lines.append(f"- {name}: {t.description}")
    return "\n".join(lines)
