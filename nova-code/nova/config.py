"""Configuration for Nova Code.

Precedence (low -> high):
  1. built-in defaults / provider presets
  2. ~/.config/nova/config.toml          (user config)
  3. <workspace>/.nova.toml               (project config)
  4. environment variables                (NOVA_*, provider API keys)
  5. command-line flags                   (applied by the CLI after loading)

Config files are TOML (read with stdlib ``tomllib``). A tiny JSON fallback is
supported for machines without tomllib (Python < 3.11) — but 3.11+ is required
by pyproject, so in practice TOML always works.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - py<3.11 fallback
    tomllib = None  # type: ignore[assignment]


# --------------------------------------------------------------------------
# Provider presets: everything speaks the OpenAI-compatible HTTP API.
# Local servers (Ollama / LM Studio / llama.cpp) expose the same shape, so
# one client drives every backend — paid, free-tier, or fully offline.
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Preset:
    name: str
    base_url: str
    default_model: str
    api_key_env: tuple[str, ...] = ()
    needs_key: bool = False
    note: str = ""


PRESETS: dict[str, Preset] = {
    "ollama": Preset(
        name="ollama",
        base_url="http://localhost:11434/v1",
        default_model="qwen2.5-coder:7b",
        note="Local, offline, free forever. Run: ollama pull qwen2.5-coder:7b",
    ),
    "lmstudio": Preset(
        name="lmstudio",
        base_url="http://localhost:1234/v1",
        default_model="local-model",
        note="LM Studio local server (OpenAI-compatible).",
    ),
    "llamacpp": Preset(
        name="llamacpp",
        base_url="http://localhost:8080/v1",
        default_model="local-model",
        note="llama.cpp server (llama-server) OpenAI-compatible endpoint.",
    ),
    "openrouter": Preset(
        name="openrouter",
        base_url="https://openrouter.ai/api/v1",
        default_model="meta-llama/llama-3.3-70b-instruct:free",
        api_key_env=("OPENROUTER_API_KEY",),
        needs_key=True,
        note="Many :free models. Get a key at openrouter.ai",
    ),
    "groq": Preset(
        name="groq",
        base_url="https://api.groq.com/openai/v1",
        default_model="llama-3.3-70b-versatile",
        api_key_env=("GROQ_API_KEY",),
        needs_key=True,
        note="Free tier available at console.groq.com",
    ),
    "gemini": Preset(
        name="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_model="gemini-2.0-flash",
        api_key_env=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        needs_key=True,
        note="Gemini's OpenAI-compatible endpoint. Free key in AI Studio.",
    ),
    "openai": Preset(
        name="openai",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        api_key_env=("OPENAI_API_KEY",),
        needs_key=True,
        note="OpenAI API (paid).",
    ),
    "deepseek": Preset(
        name="deepseek",
        base_url="https://api.deepseek.com/v1",
        default_model="deepseek-chat",
        api_key_env=("DEEPSEEK_API_KEY",),
        needs_key=True,
        note="DeepSeek API (cheap).",
    ),
    "together": Preset(
        name="together",
        base_url="https://api.together.xyz/v1",
        default_model="meta-llama/Llama-3.3-70B-Instruct-Turbo",
        api_key_env=("TOGETHER_API_KEY",),
        needs_key=True,
        note="Together AI API.",
    ),
    "custom": Preset(
        name="custom",
        base_url="http://localhost:8000/v1",
        default_model="",
        api_key_env=("NOVA_API_KEY",),
        needs_key=False,
        note="Any OpenAI-compatible server. Set base_url in config.",
    ),
}


MODES = ("ask", "auto", "plan", "bypass")


@dataclass
class Config:
    provider: str = "ollama"
    model: str = ""
    base_url: str = ""
    api_key: str = ""
    mode: str = "ask"            # ask | auto | plan | bypass
    max_turns: int = 40          # tool-loop iterations per user task
    temperature: float = 0.2
    audio_model: str = "whisper-1"  # for /voice transcription (provider-dependent)
    bash_timeout: int = 120      # seconds
    allow_outside_workspace: bool = False
    workspace: Path = field(default_factory=lambda: Path.cwd())

    # -- permissions (persistent allow/deny rules, Claude Code style) --------
    allowed_tools: list[str] = field(default_factory=list)   # never ask
    denied_tools: list[str] = field(default_factory=list)    # always blocked

    # -- output style: default | concise | full | json ------------------------
    output_style: str = "default"

    # -- theme: default | dark | light | mono ------------------------------
    theme: str = "default"

    # -- model routing (pick model by task text regex, first match wins) --
    model_routing: list[dict] = field(default_factory=list)
    default_route_model: str = ""
    default_route_provider: str = ""
    # v6: auto-verification and auto-checkpoint
    auto_verify: bool = True
    auto_checkpoint: bool = True

    # -- derived ------------------------------------------------------------
    @property
    def preset(self) -> Preset:
        return PRESETS.get(self.provider) or PRESETS["custom"]

    def effective_base_url(self) -> str:
        return (self.base_url or self.preset.base_url).rstrip("/")

    def effective_model(self) -> str:
        return self.model or self.preset.default_model

    def effective_api_key(self) -> str:
        if self.api_key:
            return self.api_key
        env = os.environ.get("NOVA_API_KEY", "")
        if env and self.provider == "custom":
            return env
        for name in self.preset.api_key_env:
            if os.environ.get(name):
                return os.environ[name]
        return ""

    def validate(self) -> list[str]:
        """Return a list of human-readable problems (empty == OK)."""
        problems: list[str] = []
        if self.provider not in PRESETS:
            problems.append(
                f"unknown provider '{self.provider}' "
                f"(known: {', '.join(sorted(PRESETS))})"
            )
        if self.mode not in MODES:
            problems.append(f"unknown mode '{self.mode}' (known: {', '.join(MODES)})")
        if not self.effective_model():
            problems.append("no model set — pass --model or set model= in config")
        if self.preset.needs_key and not self.effective_api_key():
            envs = " or ".join(self.preset.api_key_env)
            problems.append(
                f"provider '{self.provider}' needs an API key: set {envs} "
                f"(or api_key= in config)"
            )
        return problems


def _load_toml(path: Path) -> dict:
    if not path.exists() or tomllib is None:
        return {}
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _apply(cfg: Config, data: dict) -> None:
    for key in (
        "provider", "model", "base_url", "api_key", "mode",
        "temperature", "bash_timeout", "allow_outside_workspace",
        "output_style", "theme",
    ):
        if key in data and data[key] not in (None, ""):
            setattr(cfg, key, data[key])
    if isinstance(data.get("allowed_tools"), list):
        cfg.allowed_tools = [str(x) for x in data["allowed_tools"]]
    if isinstance(data.get("denied_tools"), list):
        cfg.denied_tools = [str(x) for x in data["denied_tools"]]
    if isinstance(data.get("model_routing"), list):
        cfg.model_routing = [dict(x) for x in data["model_routing"] if isinstance(x, dict)]
    if "max_turns" in data:
        try:
            cfg.max_turns = int(data["max_turns"])
        except (TypeError, ValueError):
            pass


def user_config_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "nova" / "config.toml"


def load_config(workspace: Path | None = None) -> Config:
    ws = (workspace or Path.cwd()).resolve()
    cfg = Config(workspace=ws)

    _apply(cfg, _load_toml(user_config_path()))
    _apply(cfg, _load_toml(ws / ".nova.toml"))

    # Environment overrides.
    env_map = {
        "NOVA_PROVIDER": "provider",
        "NOVA_MODEL": "model",
        "NOVA_BASE_URL": "base_url",
        "NOVA_MODE": "mode",
    }
    for env_name, attr in env_map.items():
        if os.environ.get(env_name):
            setattr(cfg, attr, os.environ[env_name])
    if os.environ.get("NOVA_AUDIO_MODEL"):
        cfg.audio_model = os.environ["NOVA_AUDIO_MODEL"]
    if os.environ.get("NOVA_MAX_TURNS"):
        try:
            cfg.max_turns = int(os.environ["NOVA_MAX_TURNS"])
        except ValueError:
            pass
    if os.environ.get("NOVA_ALLOW_OUTSIDE") in ("1", "true", "True"):
        cfg.allow_outside_workspace = True

    cfg.workspace = ws
    return cfg


def save_user_config(updates: dict) -> Path:
    """Persist a few settings to the user config (tiny TOML writer)."""
    path = user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _load_toml(path)
    existing.update({k: v for k, v in updates.items() if v not in (None, "")})

    def fmt(v) -> str:
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return repr(v)
        return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'

    lines = ["# Nova Code user config — edit freely.",
             "# Docs: nova-code/README.md"]
    for key in ("provider", "model", "base_url", "mode", "max_turns",
                "temperature", "bash_timeout", "allow_outside_workspace"):
        if key in existing:
            lines.append(f"{key} = {fmt(existing[key])}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
