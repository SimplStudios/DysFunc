# DysFunction

**v4.0.3** · Made by **SimplStudios**

DysFunction is a free, open-source alternative to Claude Code and Cowork!

DysFunction turns a messy drive into a clean one in minutes. It hunts down duplicates, corrupted files, and junk, then sorts, renumbers, and renames everything so your files and folders finally behave. Prefer to just tell it what you want? Plug in any AI provider (Cohere, Gemini, Groq, OpenRouter, Cloudflare Workers AI, or a local Ollama) and let the built-in agent do the work for you. Every change is backed by one-command Undo/Redo, zero dependencies, and zero subscriptions, so you can run it on anything without fear of breaking a thing. It doesn't just organize your system — it organizes other systems too! Plug in any drive or device that mounts as a folder: USB sticks, SD cards, MP3 players, external drives — and get your files sorted in minutes. Take back your life with DysFunction.

---

## Install

### Linux & macOS
```sh
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sudo sh
```
User-only install (no `sudo`):
```sh
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sh -s -- --user
```

### Windows (PowerShell)
```powershell
irm https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.ps1 | iex
```
Or from the extracted zip folder:
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

### Uninstall
- **Linux / macOS**: `curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/uninstall.sh | sudo sh` (or `--user`)
- **Windows**: `powershell -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall`

---

## What's New in v4.0.3
- **AI Command Anti-Hallucination Guards & Opt-In Updates** — validates tool calls with `did_you_mean` + allowed-tool suggestions, flags invented `/slash` or `dysfunc <subcmd>` references in AI replies, rejects unknown bare CLI subcommands cleanly, and never forces updates (interactive choice menu + `skipped_version` + explicit `auto_update_opt_in`, safe in piped shells).
- **Reliable Settings/Tavily Saving, Persistent Search Cache & Non-Chat Filtering** — `load_config()` picks the newest valid `config.json` across fallback dirs (no more stale root-owned files hiding saved keys), strips ANSI/`Bearer ` on Tavily key paste, handles read-only config dirs without crashing, caches Tavily searches & `inspect_site` lookups with a `CACHED` badge, filters Cloudflare non-chat models (including `clef-2` / HTTP 400 code `5006`), adds `choices[0].text` + empty-reply handling, enforces a cross-provider anti-spam brake (canonical signatures, post-edit re-verification allowed, mixed-spam cap), and tunes Eco Mode to `10s` coffee breaks on really big rounds with explicit anti-overspeak guidance. *Manual Mode remains 100% untouched.*

### Previously in v4.0.2
- **Guaranteed Undo Reminders, Multi-Edit Rollback & Complete Mutation Safety** — after **any** AI file change (even in Eco Mode or after a mid-turn rate limit), DysFunction now deterministically prints the exact undo command (`/undo` in chat and `dysfunc undo "<path>"` in any terminal), honestly warns when permanent deletions cannot be undone, merges multiple edits in the same AI turn into one `.dysfunc-undo.json` receipt so everything rolls back together in exact reverse order, tracks undo/redo for `extract_archive`, `create_playlist`, and `prune_empty_dirs` too, and upgrades `/undo [path]` / `/redo [path]` to target folders outside `cwd` (like USB/MP3 drives).
- **Critical Live-Session Bugfixes & Normal-Mode Reliability** — fixes **Groq HTTP 429 rate-limit misclassification** (Groq's error footer URL `.../settings/billing` no longer triggers a fake `QUOTA / CREDITS DEPLETED` card) and parses exact `Retry-After` / `"try again in X.Xs"` wait hints, **wraps long banner subtitles cleanly** in `render_section_header` so `(DANGEROUS!)` and long model names never chop mid-word, **clarifies `run_tool(name,args)`** in the system prompt reference header to prevent Cohere/Groq direct-call hallucinations on unlisted tools, **fixes Python 3.8–3.11 f-string compatibility**, and **aligns macOS/Windows `PROVIDERS.md` path resolution** in `custom_providers.py` with `config.json`. Includes all `v4.0.1` token-efficiency upgrades (*Manual Mode remains 100% untouched*).

### Previously in v4.0.1
- **Deeper Normal-Mode & Cross-Provider Token Optimization (Zero Weakening)** — eliminates forced Turn-1 `read_preferences`/`read_memory` round-trips (`"hey bro"` finishes in **1 call** at ~170 chars with `tools` omitted while custom user notes still inline cleanly and untouched defaults add 0 chars, cutting Normal-mode system prompts **-39.5%** from `2,661 → 1,611` chars), keeps core navigation/inspection schemas (`discover_drives`, `folder_tree`, `scan_directory`, `list_directory`, `find_files`, `read_file`) always active on Normal-mode tasks so USB/MP3 drives are inspected in one shot without guesswork or folder-by-folder loops, adds automatic HTTP 400/422 hallucinated-tool recovery (`HALLUCINATED_ALL_TOOL_CALLS` / `tool_use_failed`) + Turn-0 error rollback, compresses inactive tools into 1 grouped cheat-sheet line with strict OFF permission bans, extends TOON-TSV to `discover_drives` & `find_duplicates`, and fixes `install.sh`/`install.ps1` to copy `README.md` cleanly.
- **All 6 Providers Upgraded (Cohere, Gemini, Cloudflare Workers AI, Groq, OpenRouter & Custom)** — multi-point `cache_control` breakpoints on OpenRouter/Anthropic (system + trailing tool schema + penultimate multi-turn history anchor, each with independent HTTP 400/422 fallback caches), compact JSON tool-call arguments & JSON tool outputs on the wire across every provider, Cohere stale `tool_plan` pruning, slim Gemini TOON `{"t": ...}` function responses (keeping encrypted `thoughtSignature` intact), and `<think>` tag stripping everywhere.
- **Aggressive Cost-Efficient (Eco) Mode** — sends **only 1 meta-tool schema (`run_tool`, -74% schema tokens)**, prunes 17 secondary convenience helpers (`ECO_PRUNED_TOOLS`) cleanly without errors, keeps thinking OFF, collapses `PREFERENCES.md`/`MEMORY.md` to 1 short custom line, tells the AI not to oversay/overspeak, tightens Eco output caps (`list_directory` 40, `find_files` 25, `folder_tree` 40 lines, `run_shell_command` 1,200/500, `search_tool` 3, `read_file` 2,000), auto-summarizes sooner (6 msgs / 3.5k chars / 3 recent), and uses shorter ~10s coffee breaks only on really big rounds (**<1,650 chars** total Eco turn-1 overhead). *Manual Mode stays 100% untouched.*

### Previously in v4.0.0
- **All-Provider Token-Reduction Stack (Cohere, Gemini, Cloudflare Workers AI, Groq, OpenRouter & Custom — Zero Weakening)** — every major optimization now runs across **all 6 provider families** with automatic HTTP 400/422 fallbacks: **TOON-TSV** wire encoding cuts `list_directory`/`find_files` outputs **57.2–62.1% vs raw JSON** (another **~21%** below columnar JSON), **raw text wire** eliminates `\n`/`\"` double-escaping on `read_file`, **repeated `read_file` dedup** replaces unchanged re-reads with a **94.5%-smaller** stub, **RTK-style shell compression** collapses noisy `pytest`/`unittest`/`npm test` logs (**93% smaller**) and `git status` boilerplate while keeping every failure verbatim, **pointer stubs** save oversized (>8k) outputs to `dysfunc-data/` (**77.4% smaller** preview + path), **prefix-cache-stable tool rounds** stop mid-turn KV cache busts, and **cross-provider reasoning cleanup** adds OpenRouter `reasoning: {effort: "low", exclude: true}`, Groq `reasoning_format: "parsed"`, Gemini `thinkingBudget: 0` (preserving encrypted thought signatures), Cohere prior thinking-block pruning, and `<think>...</think>` stripping on every OpenAI-compatible provider (Cloudflare, Custom, Groq, OpenRouter).
- **Refined Normal-Mode Token Efficiency (4th Stable Release, Zero Weakening)** — tightened topic tool packs so read/check tasks load only the tools they actually need (e.g., `"check my music folder"` drops from **11 tools / 3,196 chars** to **6 tools / 1,293 chars** — **-59.5%** tool schema overhead, cutting a 3-round Normal-mode turn by **33.5–40.8%** vs v3.9.9 while every single tool remains available directly when asked or via `run_tool`), slimmed the static system prompt (**2,201 → 1,895 chars**), compacted human sizes/timestamps (`"60 B"` → `"60B"`, `"1.2 KB"` → `"1.2K"`, `"2026-12-21T07:44:30"` → `"2026-12-21 07:44"`), stripped redundant `path` keys on `read_preferences`/`read_memory`, and shortened the turn-1 boot instruction.
- **Friendly Voice & Full Style Control** *(from v3.9.9)* — stays warm, friendly, and natural even on ultra-lean prompts, while your `PREFERENCES.md` (edit anytime with `/prefs <rule>`) always controls how the AI talks.
- **84–99% Lower AI Token Costs (Same Features, Way Lighter)** — pure greetings/small talk (`"hey"`, `"thanks"`) drop the tool catalog completely (**~48 tokens** overhead on follow-ups, **~222 tokens** on turn 1 while still reading `PREFERENCES.md`/`MEMORY.md` once!). Active tasks load only relevant tool schemas (with a self-healing `run_tool` bridge), deduplicate memory while live in history, strip empty JSON noise, and trim older history cleanly.
- **Cost-Efficient Mode (OFF by default)** — toggle via `/cost [on|off]` (`/eco`) or `dysfunc settings`. Full power when OFF; when ON, skips turn-1 boot tool round-trips, keeps only the 3 most recent tools from history, adds cute ~10s coffee-break cooldowns only on really big tool rounds (skippable with `Ctrl+C`), turns off thinking tokens (`reasoning_effort: "low"` / `thinkingBudget: 0` / `reasoning.exclude` with 400 fallback), tells the AI not to oversay/overspeak, and caps large tool outputs cleanly.
- **Prompt Prefix Caching with Automatic HTTP 400 Fallback** — keeps the leading system prompt and per-turn tool prefix static across rounds so providers auto-cache them, attaches ephemeral `cache_control` on OpenRouter/long prompts, and automatically falls back if an endpoint returns HTTP 400/422.
- **Saved JSON Conversation History & Zero-Token Rolling Summary** — auto-saves chats as JSON under `history/` (latest 50); view, inspect JSON, delete, or resume right where you left off with `/history` (`/resume`) or `dysfunc history`. Long chats auto-summarize older clean turn boundaries without spending extra AI tokens.
- **Smarter Small-Model Tooling & Strict Permission Bans** — coaches smaller models to map drives/folders first via `folder_tree`/`scan_directory`/`discover_drives` instead of guessing or looping `list_directory`, completely hides & bans tools from OFF permissions (`Open`/`Read`/`Write`/`Admin`), adds `Shift+Enter` / `Ctrl+J` multiline chat input, and never sends unknown `/commands` (like `/models`) to the AI.
- **Previously in v3.7.9**:
  - **Cloudflare Token Detection Fixes** — smarter setup validation that catches pasted `cfk_` Global API Keys, blocks token values from overwriting Account ID or AI Gateway ID, cleans quotes/`Bearer ` prefixes, checks `CF_*`/`CLOUDFLARE_*` env aliases, activates newly added tokens immediately, rotates past `401`/`403` keys when fetching live models and during chat turns, and explains HTTP 401 `code: 10000` errors clearly.
  - **First-Turn Memory & Preferences Check** — on the first message of a new chat, the AI checks `PREFERENCES.md` and `MEMORY.md` once before replying.
- **Previously in v3.6.9**:
  - **Cloudflare Workers AI Provider** — built-in support with guided setup (`/cloudflare`), live newest-first model fetching (`GET /accounts/{id}/ai/models/search`), OpenAI-compatible chat + tool calling, multi-token rotation (`CLOUDFLARE_API_TOKEN`), Account ID (`CLOUDFLARE_ACCOUNT_ID`), and optional **AI Gateway ID** (`CLOUDFLARE_GATEWAY_ID` → `cf-aig-gateway-id` header). Uses a scoped `Workers AI - Read` + `Edit` token (no Global API Key required!).
  - **Instant `/end_convo` Slash Command** — type `/end_convo` (or `/end`) in AI chat to end the conversation immediately without waiting for the AI or answering a confirmation prompt.
  - **Fixed `tavily_api_key` persistence** — declared `tavily_api_key` on `DysFuncConfig` so saving config preserves your Tavily key cleanly alongside Cloudflare settings.
- **Previously in v3.5.9**: Fixed mid-session auto-update `ImportError`, cleaned startup banner (`Organize your digital life`), removed `"Have a wonderful day!"` from installers, and made wording more natural.
- **AI Stays Warm & Focused** *(from v3.5.8)* — legal/disclaimer files remain excluded from AI context while `tutorial`, `changelog`, filtered `readme`, `ai_guide`, and `custom_providers` are readable via `read_docs`.
- **AI Can Read Your Docs & Project Files** — `read_docs` now includes `changelog` and filtered `readme` alongside `tutorial`, `ai_guide`, and `custom_providers`. `MEMORY.md`, `PREFERENCES.md`, skills, docs, and built-in tools are now cleanly framed as the AI's **project files**.
- **Customizable `dysfunc go` Command Chains** *(from v3.5.7)*:
  - Compose fast one-sweep commands starting with `go` using short tokens, explicit files, globs, and modifiers:
    - `dysfunc go delete d-files x` — quarantine duplicate files immediately
    - `dysfunc go delete notes.txt d-files x` — remove specific file(s) and duplicates in one sweep
    - `dysfunc go in ~/Downloads delete j-files d-files hash sort type clean e-dirs report x`
    - `dysfunc go delete *.tmp old:30d big:50M perm x` — filters + permanent delete
  - **Save your own shortcuts**: `dysfunc go save myrun "delete j-files d-files sort type clean"`, `dysfunc go aliases`, `dysfunc go drop myrun` (starter shortcuts: `tidy`, `musicfix`, `mediafix`, `declutter`).
- **Optimized for macOS & Windows**:
  - Native **Windows `msvcrt` arrow-key/Space/Enter menus** and automatic **VT100 ANSI + UTF-8 console enabling** on Windows 10/11.
  - Windows drive type & volume label detection (`GetDriveTypeW` / `GetVolumeInformationW`), Windows reserved-name sanitizer (`CON`, `PRN`, `AUX`, `NUL`, `COM1–9`, `LPT1–9`), and native `install.ps1` self-updating via `dysfunc update`.
  - macOS `/Volumes` skips internal APFS snapshots (`Preboot`, `Recovery`, `VM`, `Update`, `com.apple.*`) cleanly.
  - OS-aware backup guidance (**Timeshift** on Linux, **Time Machine** on macOS, **File History / System Restore** on Windows).
- **Overhauled Manual Mode**: calm, uncluttered **4-step progress bar**, **Folder Dashboard card**, built-in `go` presets, an inline prompt for custom `dysfunc go` commands, and clean boxed summary cards.
- **Privacy Policy, Open-Source Notice & Responsibility Disclaimer**: added [PRIVACY_AND_DISCLAIMER.md](PRIVACY_AND_DISCLAIMER.md).

See [CHANGELOG.md](CHANGELOG.md) for the complete release history.

---

## Quick Start

```sh
dysfunc                                # Launch picker: Manual Mode or AI Mode
dysfunc go delete d-files x            # Quarantine duplicates in one sweep
dysfunc go tidy x                      # Shortcut: junk + dupes (SHA-256) + sort + clean + report
dysfunc go help                        # Full token, filter & custom shortcut reference
dysfunc ai                             # Start DysFunction AI Agent
dysfunc manual                         # Open Manual Mode dashboard, go chains & 3-phase wizard
dysfunc settings                       # Providers, key ring, live models, Tavily key, perms & updates
dysfunc help                           # Full command reference
dysfunc update                         # Check & install latest release
```

### AI Providers & Key Rotation
Built-in: **Cohere**, **Gemini**, **Groq**, **OpenRouter**, **Cloudflare Workers AI** + any OpenAI-compatible **custom provider** via `PROVIDERS.md` (Ollama, LM Studio, vLLM, DeepSeek, Mistral, Together, Fireworks, etc.).
Add multiple keys via `dysfunc settings` or `/keys` — DysFunction rotates automatically when a key hits rate/token limits.

| Provider | Where to get API keys |
|---|---|
| **Cohere** | https://dashboard.cohere.com/api-keys |
| **Google Gemini** | https://aistudio.google.com/apikey |
| **Groq** | https://console.groq.com/keys |
| **OpenRouter** | https://openrouter.ai/keys |
| **Cloudflare Workers AI** | https://dash.cloudflare.com/?to=/:account/ai/workers-ai *(custom token: https://dash.cloudflare.com/profile/api-tokens)* |
| **Tavily Web Search** | https://app.tavily.com |

### AI Slash Commands
| Command | Action |
|---|---|
| `/search <query>` | Tavily web search with clean numbered card |
| `/inspect <url>` | Fetch & inspect readable text from a webpage |
| `/tavily` | Set or remove your Tavily API key |
| `/cloudflare` | Set Cloudflare Account ID, scoped API Token & optional AI Gateway ID (`/cf`) |
| `/jobs` | View running & recent background shell jobs |
| `/provider` | Switch AI provider or add a custom one |
| `/keys` | Manage API key ring & automatic rotation |
| `/model` | Fetch & pick a live model (newest first) |
| `/think [mode]` | `compact` · `stream` · `expanded` · `off` (or interactive dropdown) |
| `/permissions` | Toggle Open / Read / Write / Admin live mid-chat |
| `/end_convo` | End the AI conversation immediately (`/end` alias) |
| `/memory [note]` | View or append to persistent `MEMORY.md` |
| `/prefs [rule]` | View or append to `PREFERENCES.md` |
| `/undo` / `/redo` | Roll back or re-apply last workspace run |
| `/settings` | Open full DysFunction settings |

### Safety & Permissions
- **Open**, **Read**, **Write**: ON by default.
- **Admin**: OFF by default (gates system paths, Trash/Recycle Bin inspection, and virtual shell commands). Toggle anytime via `/permissions`.
- All reports & saved command logs go to **`dysfunc-data/`**.
- Regular user actions write `.dysfunc-undo.json` (and `.dysfunc-redo.json` on rollback). OS system files cannot be undone automatically — keep OS backups (**Timeshift**, **Time Machine**, or **File History / System Restore**) handy when using Admin mode.

---

## Docs
- [docs/TUTORIAL.md](docs/TUTORIAL.md) — full technical manual
- [docs/AI_GUIDE.md](docs/AI_GUIDE.md) — AI Agent & permissions guide
- [docs/CUSTOM_PROVIDERS.md](docs/CUSTOM_PROVIDERS.md) — add custom OpenAI-compatible providers
- [CHANGELOG.md](CHANGELOG.md) — release history
- [PRIVACY_AND_DISCLAIMER.md](PRIVACY_AND_DISCLAIMER.md) — full Privacy Policy, Open-Source Notice & Responsibility Disclaimer

---

## Trust, Safety & Open-Source Notice

**DysFunction contains no malware, spyware, or hidden tracking** and has been reviewed and tested by **SimplStudios** developers. Because DysFunction is completely free and open-source (zero external `pip` dependencies, pure Python 3 standard library), **you are welcome — and encouraged — to read the source code, inspect every script, and test it yourself** (including with `--dry-run`).

Please note that **whatever you choose to do on your own device is far outside SimplStudios' control**. SimplStudios only maintains DysFunction's interactive experience, usability, and published open-source code — **not** your machine, your files, your drives, your commands, or any third-party AI model's outputs or actions. See the full [Privacy Policy & Responsibility Disclaimer](PRIVACY_AND_DISCLAIMER.md) for complete details.

**License**: MIT · © SimplStudios
