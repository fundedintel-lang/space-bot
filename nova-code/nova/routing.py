"""Model routing — pick the right model for the job.

A big model is great for planning and hard reasoning but slow/costly.
A small local model is fast and free but weak at complex edits. Routing
lets you use each where it shines:

    model_routing = [
      {match: "plan|design|architect", model: "qwen2.5-coder:32b"},
      {match: "default", model: "qwen2.5-coder:7b"},
    ]

The router matches the task text against each rule's regex (in order) and
returns the model for the first match. "default" is the fallback.

A simple heuristic mode also exists: ``route_by_complexity`` classifies a
task as simple/complex and picks a model — useful when you don't want to
write regex rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class RouteRule:
    match: str
    model: str
    provider: str = ""     # optional: override provider too

    _pattern: re.Pattern = field(init=False, repr=False)

    def __post_init__(self):
        self._pattern = re.compile(self.match, re.I)


@dataclass
class RoutingConfig:
    rules: list[RouteRule] = field(default_factory=list)
    default_model: str = ""
    default_provider: str = ""

    @classmethod
    def from_config(cls, config) -> "RoutingConfig":
        rules = []
        for entry in getattr(config, "model_routing", []) or []:
            if isinstance(entry, dict) and "match" in entry and "model" in entry:
                rules.append(RouteRule(
                    match=entry["match"], model=entry["model"],
                    provider=entry.get("provider", "")))
        default = getattr(config, "default_route_model", "") or \
            config.effective_model()
        default_prov = getattr(config, "default_route_provider", "") or \
            config.provider
        return cls(rules=rules, default_model=default,
                   default_provider=default_prov)

    def route(self, task_text: str) -> tuple[str, str]:
        """Returns (model, provider) for the task."""
        for rule in self.rules:
            if rule._pattern.search(task_text or ""):
                prov = rule.provider or self.default_provider
                return rule.model, prov
        return self.default_model, self.default_provider


# -- heuristic complexity classifier (no rules needed) ----------------------------

_COMPLEX_HINTS = (
    "refactor", "architect", "design", "migrate", "rewrite", "implement",
    "optimi", "debug", "fix the", "restructure", "parallel", "multiple",
    "system", "architecture", "redesign", "evaluat", "audit",
)


def route_by_complexity(task_text: str, strong_model: str, strong_provider: str,
                        fast_model: str, fast_provider: str) -> tuple[str, str]:
    """Pick strong_model for complex tasks, fast_model for simple ones."""
    text = (task_text or "").lower()
    for hint in _COMPLEX_HINTS:
        if hint in text:
            return strong_model, strong_provider
    return fast_model, fast_provider


def catalog_text(cfg: RoutingConfig) -> str:
    if not cfg.rules:
        return "(no model routing rules — using single model)"
    lines = ["Model routing rules (first match wins):"]
    for r in cfg.rules:
        lines.append(f"- /{r.match}/ → {r.model}"
                     + (f" ({r.provider})" if r.provider else ""))
    lines.append(f"- default → {cfg.default_model} ({cfg.default_provider})")
    return "\n".join(lines)
