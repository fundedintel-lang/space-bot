# ✦ Nova Code

**Ek free, apna khud ka AI coding agent — scratch se banaya, tumhare PC pe chalta hai.**

Claude-Code-style terminal agent: task do, ye code padhega, files edit karega,
commands chalega, tests verify karega — khud loop me, jab tak kaam na ho jaye.
MCP tools, sub-agents, full-screen TUI, image/file attach, voice input, `/rewind`
— sab built-in, zero dependencies.

- **0 dependencies** — sirf Python 3.11+ stdlib. `pip install` ka jhanjhat nahi.
- **Multi-provider** — Ollama (local, offline, free forever), OpenRouter (free models),
  Groq (free tier), Gemini, LM Studio, llama.cpp, DeepSeek, OpenAI, ya koi bhi
  OpenAI-compatible server. Beech session me `/provider` se switch karo.
- **Tumhara data, tumhara PC** — local model use karo to kuch bahar jata hi nahi.


---

## v5 Power Multipliers (beyond Claude Code parity)

- **Agent Types** — `explorer`, `implementer`, `reviewer` presets. Delegate a
  subtask to a specialized agent with the right tools and mindset. Use the `task`
  tool's `type` parameter to pick one.
- **Model Routing** — route each task to the right model automatically. Define
  regex rules in config (`model_routing`) or use the built-in complexity heuristic
  (`route_by_complexity`). Simple tasks → fast/cheap model; complex tasks → strong model.
- **GitHub CLI Integration** — full `gh` tooling: `gh_pr_create`, `gh_pr_view`,
  `gh_issue_view`, `gh_run`. Manage PRs, issues, and CI runs directly from Nova Code.
- **Plugin System** — write your own custom tools in Python. Drop `.py` files in
  `~/.config/nova/plugins/` or `<workspace>/.nova/plugins/`. Each function becomes
  a callable tool. Full `ToolContext` with workspace, permissions, and subprocess access.
- **Git Worktrees** — `worktree_create`, `worktree_list`, `worktree_remove`. Spin up
  isolated parallel worktrees for conflict-free parallel task execution.
- **Task Queue** — `/queue <task>` to chain multiple tasks. Run them sequentially
  with context carryover via `/queue run`, list with `/queue list`, clear with
  `/queue clear`.

---

## Quickstart (2 minute)

### 1. Install

```bash
cd nova-code
pip install -e .        # `nova` command mil jayega
# ya bina install ke, isi folder se:
python3 -m nova --help
```

### 2. Ek free backend chuno

**Option A — Ollama (local, offline, hamesha free)** ⭐ recommended shuruaat

```bash
# ollama.com se install karo, phir:
ollama pull qwen2.5-coder:7b     # achha coder model, tool-calling support ke saath
nova doctor                       # sab check: python, git, provider, model
```

**Option B — OpenRouter free models** (internet chahiye, key free hai)

```bash
export OPENROUTER_API_KEY=sk-or-...     # openrouter.ai se free key
nova --provider openrouter              # default free model ke saath chalega
nova models --provider openrouter       # saare available models dekho
```

**Option C — Groq free tier**

```bash
export GROQ_API_KEY=gsk_...             # console.groq.com se free
nova --provider groq
```

### 3. Code karna shuru karo

```bash
cd tumhara-project
nova                    # classic REPL — ya baad me dekh lo
nova --tui              # full-screen TUI (curses) — rango wala
```

```
❯ README padh ke batao ye project kya karta hai, phir failing tests fix karo
```

One-shot bhi chalta hai (scripts/CI ke liye):

```bash
nova -p "saare tests chalao aur jo fail ho raha hai use fix karo"
nova --mode plan "is codebase ka architecture audit karo"   # read-only, kuch change nahi karega
echo "ek palindrome function likho tests ke saath" | nova  # stdin se task
nova --attach screenshot.png -p "is screenshot me kya problem hai"  # image attach
```

---

## Kya-kya kar sakta hai

| Feature | Detail |
|---|---|
| **19 tools** | `read_file`, `write_file`, `edit_file` (multi-edit), `apply_patch` (multi-file diff), `bash`, `bash_run`/`bash_poll` (background), `grep`, `glob`, `list_files`, `todo_write`, `git_status`, `git_diff`, `fetch_url`, `web_search`, `read_notebook`/`edit_notebook`, `skill` |
| **MCP support** | Koi bhi MCP server (`npx`, python, docker) plug karo — uske tools Nova me `mcp__server__tool` ban jayenge. Read-only tools plan-mode me auto-allow hote hain |
| **Sub-agents** | `task` tool — bade task ko chhote independent agents me bato. Ek step me multiple task calls **parallel** chalte hain, sub-agent apna summary de deta hai |
| **Parallel tool execution** | Ek turn me independent tool calls ek saath chale — reads, greps, sub-agents sab parallel. Same-file writes auto-serialise (safe). Agent loop 10x faster |
| **Skills** | Claude Code-style SKILL.md bundles — reusable instruction sets. Discovered from `~/.config/nova/skills/` + `<project>/.nova/skills/`. Model activates them via the `skill` tool. `nova skills` lists them. Bundled: `code-review`, `debug-test` |
| **Hooks** | Claude Code-style automation on tool events: `PreToolUse` (can block), `PostToolUse`, `SessionStart`, `SessionEnd`. Configure in `.nova/hooks.json`. Run linters, formatters, guardrails transparently |
| **Permission rules** | Persistent `allowed_tools` / `denied_tools` in config — deny always wins, allow never asks. Claude Code's settings.allowedTools/deniedTools |
| **Git workflow** | Full git: status, diff, **commit**, **checkout**, **branch**, **log**, **stash** — not just read-only |
| **Memory** | Cross-session persistent notes in `.nova/memory.md`. `memory_read`/`memory_write` tools. Auto-loaded into context |
| **Custom commands** | User-defined slash commands in `.nova/commands/<name>.md` with frontmatter + `$1` args. `/review $1` style |
| **Output styles** | `default` | `concise` | `full` | `json` — `/style <name>` or config. Controls answer formatting |
| **Themes** | `default` | `dark` | `light` | `mono` — `/theme <name>` or config. Role-based ANSI colors |
| **Full TUI** | `nova --tui` — curses-based full-screen UI: scrollable transcript, live streaming, tool calls, permission prompts (`y`/`n`/`a`), status bar, keyboard navigation |
| **Attach** | Image (vision models ke liye base64) + text files attach karo — `--attach` flag ya `/attach`. 10MB limit, binary files safely skip ho jati hain |
| **Voice input** | `/voice` ya `nova voice` — mic se record, provider ke `/audio/transcriptions` se text, phir agent chalu |
| **`/rewind`** | Har edit se checkpoint hota hai. `/rewind` list kare, `/rewind <n>` kisi bhi checkpoint pe wapas jaye aur uske baad ke sab changes discard kar de |
| **Permission modes** | `plan` (read-only) · `ask` (har write/shell pe poochho) · `auto` (edits OK, shell poochho) · `bypass` |
| **Checkpoints + `/undo`** | Har edit se pehle original file `.nova/checkpoints/` me save — agent gadbad kare to ek command me wapas |
| **Sandbox** | File tools workspace se bahar nahi ja sakte (path escape blocked) |
| **Project context** | `AGENT.md` / `CLAUDE.md` / `README.md` + file tree + git status auto-load hota hai |
| **Sessions** | Auto-save har turn ke baad. `nova --continue` wahi se resume |
| **Compaction** | Long conversation khud summarise ho jati hai (`/compact`) |
| **Weak-model fallback** | Chhote local models jo API tool-calling nahi kar pate, unke liye text-tool protocol bhi samajhta hai |
| **Streaming** | Token-by-token live output, spinner, rang-biranga diff |

### REPL slash commands

```
/help        /model [name]     /provider [name]   /mode [name]
/tools       /context          /cost              /compact
/clear       /save [name]      /sessions          /resume <name>
/undo        /rewind [n]       /attach [path]     /voice [secs]
/mcp         /init             /doctor            /exit
```

### TUI keys

```
Enter        task submit / confirm confirm
y / n / a    permission: yes / no / always
PgUp PgDn    transcript scroll
Ctrl-C       cancel current turn
Ctrl-D       exit
```

### MCP config

`~/.config/nova/mcp.json` (user-wide) ya `<project>/.nova/mcp.json` (project-wide):

```json
{
  "mcpServers": {
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/path/to/dir"]
    },
    "fetch": {
      "command": "python3",
      "args": ["-m", "some_mcp_server.py"]
    }
  }
}
```

TOML me bhi daal sakte ho `[mcp_servers.filesystem]` `.nova.toml` me. Har server
ke tools `mcp__<server>__<tool>` ke naam se agent ke tools me appear karte hain.
`nova mcp` command status + tools dikhata hai. `readOnlyHint` tools read-only
permission gate me bhi pass hote hain.

### Sub-agents samjho

`task` tool ek self-contained subtask ek sub-agent ko de deta hai — apna fresh
session, apna tools (minus nested `task`). Multiple `task` calls ek step me
**parallel** chalti hain (max 3). Read-only subtasks `readonly: true` se — wo
`plan` mode me chalte hain, file changes hard-deny. Sub-agent ka final summary
hi main agent ko milta hai — context clean rehta hai.

### Voice input samjho

`/voice` (ya `nova voice`) mic se audio record karke provider ke
`/audio/transcriptions` endpoint pe bhejta hai (OpenAI `whisper-1`, Groq
`whisper-large-v3` ya koi bhi compatible server). Recording ke liye system me
ek recorder chahiye: Linux pe `ffmpeg` ya `sox`, macOS pe `ffmpeg` (brew).
Bina recorder ke clear install instructions milte hain, crash nahi hota.
`NOVA_AUDIO_MODEL` env se model set kar sakte ho.

### Headless / library mode

Nova ko kisi bhi Python script, CI, ya server me embed karo — terminal chahiye nahi:

```python
from nova.api import Nova

nova = Nova(workspace="/path/to/project", mode="auto")
result = nova.run("fix the failing tests, then run them again")
print(result)

# stream events as they happen:
for event in nova.stream("refactor the parser"):
    if event["type"] == "text":
        print(event["text"], end="", flush=True)

nova.undo()          # rewind last checkpoint
nova.skills()        # list installed skills
```

Zero dependencies, works headless. `mode="auto"` gives edits automatically;
pass `confirm=lambda tool, summary: True` for full auto, or omit for safe
deny-by-default in scripts.

### Modes samjho

| Mode | Reads | File edits | Shell | MCP non-readonly | Kab use karo |
|---|---|---|---|---|---|
| `plan` | ✅ | ❌ | ❌ | ❌ | Code audit, "samjhao ye kaise kaam karta hai" |
| `ask` | ✅ | poochhega | poochhega | poochhega | **Default — roz ke kaam ke liye** |
| `auto` | ✅ | ✅ | poochhega | poochhega | Jab agent pe bharosa ho, par shell pe nazar |
| `bypass` | ✅ | ✅ | ✅ | ✅ | Scripts/CI (`--yes`), trusted sandbox |

---

## Config

Teen jagah se config aata hai (badha hua jeet-ta hai):

1. `~/.config/nova/config.toml` — tumhari machine ki setting
2. `<project>/.nova.toml` — project ki setting
3. Env vars — `NOVA_PROVIDER`, `NOVA_MODEL`, `NOVA_MODE`, `NOVA_MAX_TURNS`,
   `NOVA_AUDIO_MODEL`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, ...

```toml
# .nova.toml example
provider = "ollama"
model = "qwen2.5-coder:7b"
mode = "ask"
max_turns = 40
output_style = "default"   # default | concise | full | json
theme = "default"          # default | dark | light | mono
allowed_tools = ["read_file", "grep"]   # never ask
denied_tools = ["bash_run"]              # always blocked

# MCP servers (optional)
[mcp_servers.filesystem]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-filesystem", "."]
```

`nova init` chala do to `AGENT.md` + `.nova.toml` ban jata hai tumhare project me —
`AGENT.md` me apna stack, test command, aur rules likh do, Nova har baar padhega.

---

## Honest limits (seedhi baat)

- **Agent ki quality model ki quality hai.** Tool-calling wala bada model
  (jaise qwen2.5-coder:32b local, ya OpenRouter/Groq ke 70B models) chhote
  7B model se kahin zyada reliable agent hoga. Free hai, par free me bhi
  choice tumhari hai — `nova models` dekho kya available hai.
- `bash` tool asal shell hai — `ask` mode isiliye default hai. Permission
  prompt ko soch ke haan bolo.
- Voice input ke liye provider ka `/audio/transcriptions` endpoint hona
  chahiye — local Ollama me nahi hai, OpenAI/Groq me hai.
- MCP server khud ek process hai — agar server crash kare to uske tools
  unavailable ho jate hain, rest of Nova ekdum normal chalta hai.
- Ye ek real, tested build hai — perfect clone nahi, par roz ke coding kaam
  ke liye solid hai. Neeche aage bhi improve hota rahega.

---

## Project structure

```
nova-code/
├── nova/
│   ├── cli.py          entry point, REPL, slash commands, TUI launch, doctor/models/init/mcp/voice/skills
│   ├── agent.py        ★ agent loop: parallel tool execution, sub-agents, attach, skills, cancel
│   ├── providers.py    ek OpenAI-compatible client sab backends ke liye (SSE streaming, audio)
│   ├── tools.py        25 tools, sandbox, checkpoints/rewind/undo, apply_patch, bg-bash,
│   │                   git workflow, memory tools
│   ├── mcp.py          MCP client — stdio JSON-RPC, mcp__server__tool dispatch
│   ├── permissions.py  plan/ask/auto/bypass gate, allow/deny rules, MCP hints
│   ├── skills.py       SKILL.md discovery + activation
│   ├── commands.py     custom slash commands (.md with frontmatter)
│   ├── hooks.py        pre/post tool hooks (block + automate)
│   ├── memory.py       cross-session persistent memory
│   ├── themes.py       color themes
│   ├── api.py          headless library API (Nova.run / Nova.stream)
│   ├── prompt.py       system prompt + project context (AGENT.md, git, tree)
│   ├── session.py      history, compaction, save/resume, attachments
│   ├── tui.py          full-screen curses TUI (scroll, prompts, status bar)
│   ├── voice.py        voice recording (ffmpeg/sox) → transcription
│   ├── config.py       presets + TOML/env config
│   └── ui.py           spinner, streaming, diffs, permission prompts
├── skills/             bundled skills: code-review, debug-test
├── tests/              95 tests — tools, agent loop, providers HTTP, MCP (real subprocess),
│                       sub-agents (parallel), rewind, attach, voice, TUI (pty),
│                       apply_patch, bg-bash, notebook, skills, headless API,
│                       hooks, permission rules, git, memory, commands, themes
└── pyproject.toml      zero dependencies, `nova` console script
```

## Dev

```bash
cd nova-code
python3 -m unittest discover -s tests -v    # 95 tests, sab offline (fake server/stub)
```

Tests me ek fake OpenAI-compatible server + ek real MCP stdio server subprocess
hian — bina kisi API key ke asli HTTP streaming, tool-call reassembly, MCP
handshake, sub-agent parallelism, aur TUI rendering (pty) sab verify hota hai.

MIT License. Is repo (`space-bot`) ka hissa hai — `space-team` skill ke saath
alag se khada hai, use disturb nahi karta.
