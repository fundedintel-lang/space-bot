# ✦ Nova Code

**Ek free, apna khud ka AI coding agent — scratch se banaya, tumhare PC pe chalta hai.**

Claude-Code-style terminal agent: task do, ye code padhega, files edit karega,
commands chalega, tests verify karega — khud loop me, jab tak kaam na ho jaye.

- **0 dependencies** — sirf Python 3.11+ stdlib. `pip install` ka jhanjhat nahi.
- **Multi-provider** — Ollama (local, offline, free forever), OpenRouter (free models),
  Groq (free tier), Gemini, LM Studio, llama.cpp, DeepSeek, OpenAI, ya koi bhi
  OpenAI-compatible server. Beech session me `/provider` se switch karo.
- **Tumhara data, tumhara PC** — local model use karo to kuch bahar jata hi nahi.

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
nova
```

```
❯ README padh ke batao ye project kya karta hai, phir failing tests fix karo
```

One-shot bhi chalta hai (scripts/CI ke liye):

```bash
nova -p "saare tests chalao aur jo fail ho raha hai use fix karo"
nova --mode plan "is codebase ka architecture audit karo"   # read-only, kuch change nahi karega
echo "ek palindrome function likho tests ke saath" | nova  # stdin se task
```

---

## Kya-kya kar sakta hai

| Feature | Detail |
|---|---|
| **11 tools** | `read_file`, `write_file`, `edit_file` (diff preview ke saath), `bash`, `grep`, `glob`, `list_files`, `todo_write`, `git_status`, `git_diff`, `fetch_url` |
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
/undo        /init             /doctor            /exit
```

### Modes samjho

| Mode | Reads | File edits | Shell | Kab use karo |
|---|---|---|---|---|
| `plan` | ✅ | ❌ | ❌ | Code audit, "samjhao ye kaise kaam karta hai" |
| `ask` | ✅ | poochhega | poochhega | **Default — roz ke kaam ke liye** |
| `auto` | ✅ | ✅ | poochhega | Jab agent pe bharosa ho, par shell pe nazar |
| `bypass` | ✅ | ✅ | ✅ | Scripts/CI (`--yes`), trusted sandbox |

---

## Config

Teen jagah se config aata hai (badha hua jeet-ta hai):

1. `~/.config/nova/config.toml` — tumhari machine ki setting
2. `<project>/.nova.toml` — project ki setting
3. Env vars — `NOVA_PROVIDER`, `NOVA_MODEL`, `NOVA_MODE`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, ...

```toml
# .nova.toml example
provider = "ollama"
model = "qwen2.5-coder:7b"
mode = "ask"
max_turns = 40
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
- Ye ek **v1 hai jo actually chalta hai**, perfect clone nahi. Neeche roadmap
  me cheezein add hongi step by step.

## Roadmap (aage kya cook karenge)

- [ ] MCP (Model Context Protocol) server support — bahar ke tools plug karo
- [ ] Sub-agents — bade task ko parallel chhote agents me todo
- [ ] Rango wala full TUI (jaisa abhi simple terminal UI hai)
- [ ] Image/file attach, voice input
- [ ] `/rewind` — checkpoint se beech ka koi bhi point restore

---

## Project structure

```
nova-code/
├── nova/
│   ├── cli.py          entry point, REPL, slash commands, doctor/models/init
│   ├── agent.py        ★ agent loop: model → tools → verify → repeat
│   ├── providers.py    ek OpenAI-compatible client sab backends ke liye (SSE streaming)
│   ├── tools.py        11 tools, sandbox, checkpoints/undo
│   ├── permissions.py  plan/ask/auto/bypass gate
│   ├── prompt.py       system prompt + project context (AGENT.md, git, tree)
│   ├── session.py      history, compaction, save/resume
│   ├── config.py       presets + TOML/env config
│   └── ui.py           spinner, streaming, diffs, permission prompts
├── tests/              18 tests — tools, agent loop, provider HTTP, config
└── pyproject.toml      zero dependencies, `nova` console script
```

## Dev

```bash
cd nova-code
python3 -m unittest discover -s tests -v    # 18 tests, sab offline (fake server/stub)
```

Tests me ek fake OpenAI-compatible server hai jo asal HTTP pe streaming +
tool-call reassembly verify karta hai — bina kisi API key ke.

MIT License. Is repo (`space-bot`) ka hissa hai — `space-team` skill ke saath
alag se khada hai, use disturb nahi karta.
