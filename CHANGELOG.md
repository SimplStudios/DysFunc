# Changelog — DysFunction (by SimplStudios)

All notable changes to **DysFunction** (CLI command: `dysfunc`) — a free, open-source file organizer and alternative to Claude Code / Claude Cowork.

> **Versioning:** `MAJOR.MID.SMALL` — first digit for big updates, middle digit for mid updates, last digit for small updates.

---

## v4.0.3 — 2026-12-23
**Small Update: AI Command Anti-Hallucination Guards, Opt-In Updates, Smarter Config/Tavily Persistence & Search Cache, Cloudflare Non-Chat Filtering, Eco 10s Big-Round Breaks, and Cross-Provider Anti-Spam Hardening (Manual Mode Untouched).**

### Added
- **AI command anti-hallucination guards (`ai_tools.py`, `ai_agent.py`, `cli.py`)**: maps common hallucinated tool aliases and returns structured `did_you_mean` + allowed-tool suggestions on unknown tool calls (strictly respecting OFF permissions and Eco pruning), adds a concise system-prompt rule forbidding invented commands, flags hallucinated `/slash` commands or `dysfunc <subcmd>` references in AI replies after a turn, and rejects unknown bare `dysfunc <typo>` CLI subcommands with exit code `2` and a close-match hint.
- **Persistent search & site knowledge cache (`web_search.py`, `config.py`, `ai_agent.py`)**: caches Tavily searches (24h general / 6h news) and `inspect_site` lookups (24h, trailing-slash normalized) in `search_cache.json` (max 60 entries, atomic writes) to avoid duplicate API calls and save tokens, and marks hits with a `CACHED` badge on search/site cards.

### Changed & Improved
- **Updates are now opt-in — never forced (`config.py`, `updater.py`, `ai_agent.py`)**: defaults `auto_update` to `False` with an interactive update menu (*Update now*, *Skip for now*, *Skip vX.Y.Z*, *Update now & turn on auto-update*) plus `skipped_version` memory. Adds `auto_update_opt_in` so legacy configs with old `"auto_update": true` don't force updates unless explicitly opted in, and checks `sys.stdout.isatty()` so piped shells never hang on a menu.
- **Eco Mode tuned (`ai_agent.py`, `README.md`)**: shortens coffee breaks from `20s` to `10s` and triggers them only on really big rounds (`>= 4` calls, `>= 4,000` output chars, or round `>= 4`), adds explicit `"don't oversay/overspeak"` and `"no spam/repeats"` guidance while keeping total Eco turn-1 prompt under `1,650` chars.

### Fixed
- **Stale config shadowing & versatile Tavily/settings saving (`config.py`, `ai_agent.py`)**: `load_config()` now compares valid `config.json` files across fallback directories and picks the newest (`st_mtime_ns`) so a stale root-owned primary file never hides newer saved settings/keys. Strips ANSI escapes and `Bearer ` prefixes on Tavily key paste, supports `TAVILY_KEY` env alias, backs up corrupt `config.json` to `.json.bak`, uses PID-unique atomic fsynced writes, verifies reload on save, and catches `OSError` in `rotate_api_key()` / `auto_save_active_key()` on read-only config directories.
- **Cloudflare non-chat models & silent weak models (`ai_providers.py`, `ai_agent.py`)**: classifies HTTP 400 code `5006` / `"required properties at '/'"` as `non_chat_model` and returns immediately without wasting retries; filters non-chat Cloudflare models (including `clef`, `bge`, `distilbert`, `deberta`, `roberta`, `llama-guard`, `sentiment`, `pii`, `vqa`, `clip`, `ocr`, `smart-turn`, `phoenix`, `eval`, `judge`); adds `choices[0].text` completion fallback; and prints a helpful notice when a model returns an empty reply instead of dead silence.
- **Cross-provider anti-spam brake (`ai_agent.py`)**: caps per-round calls (`8` Normal / `6` Eco) and blocks repeated identical tool calls with canonicalized signatures (sorted JSON keys, stripped trailing slashes, collapsed command whitespace) plus a mixed-spam brake (`total_spam_hits >= 6`). Successful mutating tools automatically clear read-only dedup entries so the AI can legitimately re-verify edited or deleted folders.

---

## v4.0.2 — 2026-12-23
**Small Update: Groq HTTP 429 Classification & Retry-After Hints, Clean Header Wrapping, Cohere Tool-Call Prompt Clarity, and macOS/Windows `PROVIDERS.md` Path Parity (Manual Mode Untouched).**

### Fixed
- **Groq HTTP 429 misclassified as `QUOTA / CREDITS DEPLETED` (`ai_providers.py`)**: checks HTTP `429` and explicit rate-limit phrases (`rate_limit_exceeded`, `tokens per minute`, `requests per minute`, `try again in`) *before* fuzzy billing/credit keywords so Groq upsell links (`https://console.groq.com/settings/billing`) never show a fake credit-exhaustion error. HTTP `402` remains `QuotaExhaustedError`.
- **Retry-After wait hints (`ai_providers.py`)**: reads the HTTP `Retry-After` header and provider body snippets (`"Please try again in 4.35s"` / `"890ms"` / `"1m12.5s"`), storing `retry_after` on `RateLimitError` and showing the real wait time on the error card.
- **Truncated banner headers (`ascii_art.py`)**: `render_section_header` now wraps long `title` and `subtitle` lines cleanly with `textwrap.wrap` instead of slicing mid-word (fixing `Admin=ON (D │` cutting off `(DANGEROUS!)`).
- **System prompt tool-calling clarity (`ai_agent.py`)**: clarifies directly in the tool-reference header to invoke any tool not present in active schemas via `run_tool(name,args)`, preventing unnecessary Cohere 422 / Groq 400 retry rounds while keeping Normal-mode token usage lean.
- **Custom provider config-dir parity on macOS & Windows (`custom_providers.py`)**: matches `config.get_config_dir()` (`Library/Application Support/dysfunc` on fresh macOS installs and `APPDATA\dysfunc` on Windows) so `PROVIDERS.md` always lives alongside `config.json`.
- **Guaranteed Undo Reminders & Multi-Edit Undo Merging (`undo.py`, `ai_tools.py`, `ai_agent.py`)**:
  - Automatically prints the exact undo command (`/undo` in chat and `dysfunc undo "<root>"` from any terminal) after **every** AI file change or batch change — even on Eco Mode, small models, or mid-turn HTTP 429 failures after earlier edits — and honestly warns when `delete_files(permanent=True)` cannot be undone.
  - Merges multiple file changes made to the same folder inside one AI turn into a single `.dysfunc-undo.json` receipt so `dysfunc undo` and `/undo` roll back **all** of them in exact LIFO reverse order (without changing Manual Mode defaults).
  - Adds undo/redo tracking to `extract_archive` (zip/tar), `create_playlist`, and `prune_empty_dirs` (`rmdir` rollback/redo).
  - Upgrades `/undo [path]` and `/redo [path]` in AI chat to automatically target the folder the AI just modified (including USB/MP3 player drives outside `cwd`).
- **Python 3.8–3.11 f-string compatibility fix (`ai_agent.py`)**: removed backslashes inside f-string expressions so older Python installs launch cleanly.
- **Rebuilt compressed release zip (`release/DysFunction-4.0.2.zip`)**: ships all `v4.0.1` + `v4.0.2` fixes cleanly in a ~286 KB `ZIP_DEFLATED` archive, verified end-to-end across all 6 providers and real subprocess CLI commands.

---

## v4.0.1 — 2026-12-21
**Small Update: Cross-Provider Token Optimization, Boilerplate Stripping, Smarter Normal-Mode Core Tools, Zero-Roundtrip Casual Greetings, and Aggressive Cost-Efficient (Eco) Mode (Manual Mode Untouched).**

### Improved (Normal Mode & All 6 AI Providers — Zero Weakening)
- **Instant 1-call Turn-1 greetings + inlined custom prefs/memory (`ai_agent.py`, `memory.py`)**: removed forced Turn-1 `read_preferences()` / `read_memory()` boot round-trips (`"hey bro"` drops from **3 API calls → 1 call** at ~170 prompt chars with `tools` omitted) while cleanly inlining custom `PREFERENCES.md` & `MEMORY.md` lines when customized (**0 extra chars** when untouched defaults) and keeping both read tools available whenever asked.
- **Core navigation & inspection schemas always ready in Normal Mode (`ai_agent.py`, `ai_tools.py`)**: Normal-mode active tasks now always expose `discover_drives`, `folder_tree`, `scan_directory`, `list_directory`, `find_files`, and `read_file` alongside topic packs (such as `music_audit` & `disk_stats` on MP3 player checks) so models inspect USB/MP3 drives directly on Turn 1 without asking for mount points or looping folder-by-folder.
- **Automatic HTTP 400/422 hallucinated-tool recovery + Turn-0 rollback (`ai_agent.py`, `install.sh`, `install.ps1`)**: catches `HALLUCINATED_ALL_TOOL_CALLS` (Cohere 422), `tool_use_failed` (Groq 400), and unlisted-tool errors across all providers by widening to permitted tools silently (strictly respecting OFF permission bans), rolls back dangling `user` turns on unrecoverable Round-0 errors, and copies `README.md` cleanly in both installers so `read_docs(doc="readme")` always works after installation.
- **1-line grouped helper cheat-sheet & stripped defaults (`ai_agent.py`, `memory.py`)**: strips untouched template lines in prompts (`2,661 → 1,611` chars, **-39.5%**) and `read_preferences`/`read_memory` outputs while preserving every custom user rule, and pairs `Core schemas` with 1 short `Helpers (ONLY call via run_tool)` line (`run_tool(name="?")` lists allowed tools dynamically).
- **Wire compression across Cohere, Gemini, Cloudflare Workers AI, Groq, OpenRouter & Custom (`ai_providers.py`)**:
  - **OpenRouter & Anthropic**: multi-point ephemeral `cache_control` across system prompt, trailing static `tools` item, and penultimate history turn (`len >= 5`), each with independent learned HTTP 400/422 fallback sets.
  - **All OpenAI-compatible & Cohere**: compacts assistant `tool_calls` JSON arguments (`separators=(",",":")`) and JSON tool outputs on the wire without mutating caller history; prunes stale Cohere `tool_plan` fields beyond the last 2 messages and guards empty assistant turns.
  - **Gemini**: slims TOON `functionResponse` payloads (`{"t": ...}`), compacts turn parts, strips stray non-thought `<think>` tags, and preserves `thoughtSignature` verbatim.
- **Expanded TOON-TSV, stale masking & pointer stubs**: added TOON-TSV rows for `discover_drives` and `find_duplicates`, masked older bulky `search_tool`/`inspect_site`/`music_audit`/`disk_stats` outputs cleanly in multi-turn history, and enabled oversized output pointer stubs across both Normal (>8k) and Eco (>3.5k) modes.

### Improved (Aggressive Cost-Efficient Mode — OFF by Default)
- **Single meta-tool schema + pruned Eco helpers**: when Cost-Efficient Mode is ON, sends **only `run_tool`** (`1,329 → 242` chars on OpenAI/Cohere, **238** on Gemini — **-74.0%** schema tokens vs v4.0.0 Eco), prunes 17 heavy/secondary convenience helpers (`ECO_PRUNED_TOOLS`) cleanly without errors, collapses custom `PREFERENCES.md`/`MEMORY.md` to 1 short line (`<=140` chars), disables thinking tokens completely, tightens output caps (`list_directory` 40, `find_files` 25, `folder_tree` 40 lines, `read_file` 2,000 chars, `run_shell_command` 1,200/500, `search_tool` 3, `search_text` 15, `inspect_site` 1,200), auto-summarizes sooner (`6` msgs / `3,500` chars / `keep_recent=3`), and uses shorter ~10s coffee breaks only on really big rounds (**<1,650 chars** total turn-1 prompt+tools). *Manual Mode was not touched.*

---

## v4.0.0 — 2026-12-21
**4th Stable Release: Refined Normal-Mode AI Token Efficiency (Zero Weakening of Functionality).**

### Improved (Normal-Mode Token Efficiency)
- **Focused topic tool packs**: split broad read vs write packs so Normal-mode inspection prompts send only the tools they actually need (e.g., `"check my music folder"` drops from **11 tools / 3,196 chars** to **6 tools / 1,293 chars** — **-59.5%** tool schema size). Every tool remains directly available on matching keywords (like `"organize"` or `"playlist"`) or via `run_tool`.
- **Leaner static system prompt & boot reminder**: trimmed prose and comma-joined `More via run_tool` without spaces (**2,201 → 1,895 chars**, **-13.9%**), while keeping the static prefix byte-identical for automatic provider caching, warm/friendly voice, `PREFERENCES.md` tone control, strict permission bans, and all safety guidelines intact.
- **Lossless Normal-mode tool output slimming**: compacts sizes (`"60 B"` → `"60B"`, `"1.2 KB"` → `"1.2K"`, `"4.5 MB"` → `"4.5M"`) and ISO timestamps (`"2026-12-21T07:44:30"` → `"2026-12-21 07:44"`) across `list_directory`, `find_files`, and `scan_directory`, and removes redundant `path` keys from `read_preferences` (`521 → 467 chars`) and `read_memory` (`288 → 239 chars`).
- **Measured Normal-mode 3-round comparison (`"check my music folder"`, Cost-Efficient Mode OFF)**:
  - **v3.9.9**: `5,418 → 5,986 → 6,953` chars (~1,354 → ~1,496 → ~1,738 tok)
  - **v4.0.0**: `3,209 → 3,674 → 4,626` chars (~802 → ~918 → ~1,156 tok) — **-40.8% Round 1 / -38.6% Round 2 / -33.5% Round 3**

### Added (Universal All-Provider Token-Reduction Stack — Cohere, Gemini, Cloudflare, Groq, OpenRouter & Custom)
- **TOON-TSV & raw text wire format**: serializes `list_directory`, `find_files`, `scan_directory`, and `search_tool` as tab-delimited TOON rows (`2,582 → 1,104` chars on 25 MP3s, **-57.2% vs raw / -20.7% vs col JSON**; `find_files` **-62.1% vs raw**) and sends `read_file`/`folder_tree` without JSON `\n`/`\"` double-escaping across all 6 providers (Gemini receives compact `{"ok":true,"toon":...}`).
- **Repeated `read_file` deduplication**: tracks `(path, start_line, max_lines, mtime_ns, size)` against live untrimmed history across all providers; unchanged re-reads emit a 1-line stub (**-94.5%**: `2,349 → 129 chars`) and auto-refresh on file edits or history trimming.
- **RTK-style shell output compression (`run_shell_command`)**: strips ANSI/progress overwrites, collapses 3+ repeated lines, removes `git status` boilerplate hints, and collapses passing noise in `pytest`/`unittest`/`npm test`/`cargo test`/`go test` (**-93.0%** on 40 passing + 1 fail) while keeping every failure/error verbatim.
- **Oversized output pointer stubs**: Normal-mode tool outputs >8,000 chars save in full to `dysfunc-data/tool_<name>_<hash>.log` (or `0700` temp cache) and return a 3,000-char preview + path (**-77.4%** on 15.6k logs).
- **Prefix-cache-stable tool rounds**: keeps `system_prompt` and `tools` byte-identical across tool rounds within the same turn (only rebuilding on a new turn or after summarization) so KV prefix caching hits across **Groq, OpenRouter, Gemini, Cloudflare Workers AI, Cohere, and Custom** endpoints.
- **Provider-wide reasoning cleanup (with HTTP 400/422 fallbacks)**:
  - **OpenRouter**: sends `reasoning: {"effort": "low", "exclude": true}` when thinking is OFF on modern reasoning models (expanded detection incl. `gpt-oss`, `qwen3`, `claude-3.7/4`, `gemini-2.5`, `deepseek-r1`, `glm-4.5/5`, `magistral`, `nemotron`) with fallback to `reasoning_effort: "low"` → omitted.
  - **Groq**: sends `reasoning_format: "parsed"` + `reasoning_effort: "low"` (when OFF) on reasoning models with automatic HTTP 400/422 fallback.
  - **Gemini**: sends `thinkingBudget: 0` when thinking is OFF (with HTTP 400/422 fallback to `includeThoughts: false`) while preserving encrypted `thoughtSignature` parts verbatim.
  - **Cohere**: prunes old `{"type": "thinking"}` blocks from prior assistant messages on the wire without mutating caller history.
  - **Cloudflare Workers AI & Custom OpenAI-compatible**: automatic `cache_control`, `reasoning_effort: "low"` (when OFF), and `<think>...</think>` stripping into `resp.thinking` so old reasoning chains never bloat follow-up turns on any provider.

## v3.9.9 — 2026-12-21
**Middle Update: Ultra-Lean AI Token Costs, Friendly Voice & Full Style Control, Cost-Efficient Mode, Saved JSON History, and Smarter Tool Safety.**

### Improved (Voice, Caching & Control)
- **Warm, friendly voice with full user control**: kept DysFunction AI warm and conversational on both casual and full prompts while making explicit that `PREFERENCES.md` (editable anytime via `/prefs <rule>` or `update_preferences`) always controls how the AI talks.
- **Static-prefix prompt caching & `cache_control` with HTTP 400/422 fallback**: moved dynamic blocks (`Env`, rolling summary, memory) to the bottom of the system prompt and stopped mutating `More via run_tool` mid-session so provider automatic prefix caching hits cleanly; added ephemeral `cache_control` on OpenAI-compatible providers (plus `reasoning_effort: "low"` when thinking is OFF on reasoning models like `openai/gpt-oss-120b`) with automatic HTTP 400/422 fallback and per-endpoint memory so incompatible APIs retry once and never error again.
- **Expanded Cost-Efficient Mode caps (OFF = zero weakening)**: when ON, skips turn-1 boot tool round-trips by inlining compact `PREFERENCES.md`/`MEMORY.md` once, keeps only the 3 most recent non-boot tools from history, and caps AI-bound `find_files` (40 rows), `folder_tree` (2,200 chars / 60 lines), `read_file` (3,500 chars), `run_shell_command` (2,000 stdout / 800 stderr), `search_text` (30 matches), `search_tool` (4 results), and `inspect_site` (2,000 chars).

## v3.8.9 — 2026-12-21
**Ultra-Lean AI Token Costs (84–99% Lighter per Call) with Zero Loss of Functionality.**

### Improved (AI Token Efficiency)
- **Casual-chat fast path**: pure greetings & small talk (like `"hey"`, `"thanks"`, `"cool"`, `"lol"`) skip the entire tool catalog and file-editing essays completely and omit the `tools` / `tool_choice` payload keys when empty — keeping only a tiny identity/OS/permission line (~168 chars / **~42 tokens** on follow-ups, and ~658 chars / **~164 tokens** on turn 1 while still checking `PREFERENCES.md` & `MEMORY.md` once!). Asking `"what can you do"` or mentioning any task/file/path immediately brings back the full concise reference and exact matching tools.
- **Tiered on-demand & permission-gated tool schemas**: sends only `run_tool` + turn-1 boot tools (`read_preferences`, `read_memory`, dropped automatically once read) + word-boundary/path-aware topic packs + tools already used or mentioned in the previous assistant message (and never sends schemas for permissions that are currently OFF). All 51 original tools stay 100% usable directly when relevant or via `run_tool(name, args)`.
- **Self-healing `run_tool` bridge**: enforces identical permissions, blocks recursion, unwraps terminal/search/site UI cards cleanly, and returns a compact `schema_hint` (`required` + `args`) or `available` list **only on error** (zero extra tokens on success) so even smaller models recover on the first retry.
- **Compressed all tool schemas & prompt**: trimmed verbose descriptions, redundant parameter hints, and empty `"required": []` arrays across Cohere, Gemini, and OpenAI-compatible providers (Groq, OpenRouter, Cloudflare Workers AI, custom). Deduplicated tool names already named in the prompt from the `More via run_tool:` line and removed duplicate `OFF` / `cwd`/`ws` lines.
- **Smart memory deduplication with zero forgetting**: skips duplicating `PREFERENCES.md`/`MEMORY.md` inside the system prompt on turn 1 round 0 (since the AI reads them via tools immediately) and while untrimmed tool responses stay live in recent history — automatically re-including compact context if either file changes on disk (`mtime` + size) or once older turns are trimmed in long chats.
- **Columnar tool outputs & noise stripping**: packs `list_directory` (**~48% smaller**) and `find_files` (with shared root prefix stripped, **~54% smaller**) as compact `cols` + `rows` arrays for the AI, strips duplicate bytes/domain/score and empty/false/null noise keys on `ok: true` results, and keeps terminal UI cards 100% untouched.
- **Compact JSON & smarter history trimming**: uses `separators=(",",":")` on HTTP POST payloads, re-serialized tool args, and tool responses; lowers default tool output caps (all still user-overridable); and trims older turns (`keep_recent=6`, `max_old_chars=260`) plus stale duplicate snapshot outputs.
- **Measured per-call reduction (vs 30,000-char / ~7,500-token baseline)**:
  - Follow-up `"hey"` / `"thanks"`: **168 chars (~42 tok)** — **99.4% smaller** (no `tools` key sent)
  - Turn 1 `"hey"` (boot): **658 chars (~164 tok)** — **97.8% smaller**
  - `"what can you do"`: **2,189 chars (~547 tok)** — **92.7% smaller**
  - File/web/edit/Admin tasks: **2,721–4,862 chars (~680–1,215 tok)** — **83.8–90.9% smaller**

### Added
- **Cost-Efficient Mode (opt-in, OFF by default)**: toggle via `dysfunc settings` or `/cost [on|off]` (alias `/eco`). When **OFF**, nothing is weakened or slowed down. When **ON**, the AI takes cute ~20-second "coffee break" pauses between large tool-call rounds (with countdown + explicit Cost-Efficient Mode notice, skippable with `Ctrl+C`), disables thinking tokens, caps AI-bound `list_directory` rows at 60 (`truncated: true`), skips the extra `More via run_tool` listing, and compacts/summarizes history sooner.
- **Conversation history (JSON + resume)**: auto-saves sessions as owner-only (`0600`) JSON files under `~/.config/dysfunc/history/` (keeps latest 50) with readable transcripts, provider/model metadata, and workspace `cwd`. Browse, inspect JSON, delete, or resume right where you left off with `/history` (`/hist`, `/chats`, `/resume`) or `dysfunc history [list|json|delete]`.
- **Zero-token rolling summarization**: new pure-stdlib summarizer in `dysfunc_cli/history.py` folds older clean turn boundaries (never splitting tool-call/response pairs) into a cumulative `Summary of earlier chat:` recap preserving user goals, tool outcomes, and paths with zero extra LLM calls.
- **Multiline terminal input**: replaced plain `input()` with a zero-dependency reader supporting `Shift+Enter`, `Alt+Enter`, `Ctrl+J`, and bracketed paste for newlines while plain `Enter` submits (graceful non-TTY fallback).

### Fixed & Improved
- **Small-model tool efficiency coaching**: teaches smaller models (like Cohere) to map drives/folders first via `folder_tree`, `scan_directory`, or `discover_drives` instead of guessing from memory or listing folders one-by-one; auto-loads overview tools on folder prompts; and injects a 1-sentence local `tip` only if `list_directory` is called 3+ times in a single turn without an overview tool.
- **Strict permission bans**: disabled permissions (`Open`, `Read`, `Write`, `Admin`) are no longer mentioned anywhere in the system prompt, get an explicit `BANNED (OFF — do NOT call)` line, are filtered out of `run_tool`'s `available` list, and return a terse `BANNED:` error on call.
- **Slash-command typo guard**: unknown `/...` commands (like `/models`) are never sent to the AI — DysFunction suggests the closest match (e.g. `Did you mean '/model'?`) while still allowing real filesystem paths (e.g. `/home/user/Music`) through.

## v3.7.9 — 2026-12-20
**Cloudflare Token Detection Fixes, First-Turn Memory & Preferences Check, and Updated README.**

### Fixed
- **Cloudflare Workers AI token detection & setup validation**:
  - Added environment variable aliases (`CF_API_TOKEN`, `CLOUDFLARE_TOKEN`, `CLOUDFLARE_AI_TOKEN`, `CF_ACCOUNT_ID`, `CF_GATEWAY_ID`, `CLOUDFLARE_AI_GATEWAY_ID`).
  - Sanitized pasted tokens and IDs (stripping ANSI escapes, control characters, surrounding quotes, and leading `Bearer ` prefixes) and fixed the stale `keep ]` gateway prompt.
  - Guarded Account ID and AI Gateway ID prompts and env fallbacks against token-shaped values and warned when a `cfk_` Global API Key is entered instead of a scoped Workers AI API Token (`Workers AI - Read + Edit`).
  - Activated newly added keys immediately (`make_active=True`), called `auto_save_active_key()` when opening Settings/Model Selector/Cloudflare setup, rotated past `401`/`403` keys when fetching live models, and improved HTTP 401 `code: 10000` troubleshooting guidance.

### Improved
- **First-turn AI context check**: instructed the AI agent to always read `PREFERENCES.md` (`read_preferences()`) and `MEMORY.md` (`read_memory()`) once on the first message of a new chat session before replying (without repeating on later turns).
- **Updated README intro**: refreshed the opening description in a natural, straightforward voice while keeping all install and uninstall commands intact.

## v3.6.9 — 2026-12-20
**Cloudflare Workers AI Provider, Instant `/end_convo`, and Config Persistence Fix.**

### Added
- **Cloudflare Workers AI built-in provider**:
  - Live newest-first model catalog via `GET /client/v4/accounts/{account_id}/ai/models/search?task=Text%20Generation&per_page=100` (with context window / tools / beta badges).
  - OpenAI-compatible chat + tool calling via `POST /client/v4/accounts/{account_id}/ai/v1/chat/completions`.
  - Supports **Account ID** (`CLOUDFLARE_ACCOUNT_ID`), **scoped API Token(s)** with comma-separated multi-key rotation (`CLOUDFLARE_API_TOKEN`), and optional **AI Gateway ID** (`CLOUDFLARE_GATEWAY_ID` → `cf-aig-gateway-id` header).
  - Guided setup helper & **`/cloudflare`** (`/cf`) slash command linking directly to the Workers AI dashboard template token (`dash.cloudflare.com/?to=/:account/ai/workers-ai`) and custom scoped token guide (`Workers AI - Read` + `Edit`, no Global API Key needed).
  - Friendly `missing_account_id` error diagnosis if Account ID is blank.
- **`/end_convo` slash command** (alias `/end`): ends the AI conversation immediately; if background command processes are still running, warns you first and stops them cleanly when confirmed.
- **Clickable API key links**: full `https://` links for Cohere, Google Gemini, Groq, OpenRouter, Cloudflare Workers AI, and Tavily shown in `/provider`, `/keys`, **Where to get API keys**, `README.md`, and `docs/AI_GUIDE.md`.

### Improved (Performance & RAM)
- **Silent command RAM & speed optimization** (all functionality, `/jobs`, `PREFERENCES.md`, and `MEMORY.md` preserved): switched `VirtualJob` buffers to O(1) `collections.deque` ring buffers with running byte counters, live disk streaming for `save_output_to`, automatic post-finish buffer compaction & secret clearing, explicit subprocess pipe closing (eliminating FD leaks), capped finished-job history (40 recent jobs; running jobs never dropped), fast tail-only `shape_output()`, bounded thought history (50 recent items), and `mtime+size` caching for `PREFERENCES.md`, `MEMORY.md`, and `PROVIDERS.md`.

### Fixed
- **Config persistence for `tavily_api_key`**: declared `tavily_api_key` as a proper dataclass field on `DysFuncConfig` so `asdict()` saves it reliably alongside `cloudflare_account_id` and `cloudflare_gateway_id`.
- Guarded `os.geteuid()` in `custom_providers.py` for Windows safety.

## v3.5.9 — 2026-12-20
**Fixed Mid-Session Auto-Update `ImportError`, Cleaner Startup Banner, and Natural Copy.**

### Fixed
- **Fixed `ImportError: cannot import name '__cli_name__' from 'dysfunc_cli'` after auto-updating**: `maybe_auto_update_on_start()` now returns `True` when it writes a new version to disk, and `cli.py` exits cleanly immediately instead of continuing into lazy imports (`ai_agent`) against stale in-memory `sys.modules`.
- **Removed unused `__cli_name__` import from `ai_agent.py`** and verified all 28 modules import cleanly with resolved relative imports.

### Changed
- **Cleaner title & caption**: removed redundant `dysfunc` labels from the ASCII startup box, compact box, help header, and installer banners — caption is now simply **`Organize your digital life`**.
- **Goodbye message only on actual exit**: removed `"Have a wonderful day!"` from `install.sh` and `install.ps1` so it only shows when exiting after finishing a command or session.
- **More natural, less robotic copy**: replaced `euid=0`, `LIFO rollback`, `Clean exit (status 0)`, `non-destructive preview; zero writes`, and `SIGINT` jargon with friendly, plain-English wording.

## v3.5.8 — 2026-12-20
**Disclaimer-Free AI Context, Readable Changelog/Docs, and "Project Files" Framing.**

### Changed
- **Blocked AI from reading legal/disclaimer files**: `read_docs`, `read_file`, and `search_text` exclude `PRIVACY_AND_DISCLAIMER.md` (and privacy/disclaimer/ToS docs) from AI context so models stay warm, sharp, and focused on your request instead of turning cold or reminding you of unprompted caveats.
- **Expanded `read_docs` for AI**: added `changelog` (`CHANGELOG.md`) and filtered `readme` (`README.md` with trust/disclaimer footer stripped) alongside `tutorial`, `ai_guide`, and `custom_providers`.
- **"Project Files" terminology**: `MEMORY.md`, `PREFERENCES.md`, skills, docs, and built-in tools are now labeled and referenced naturally as the AI's **project files** in the system prompt, memory context, and tool specs.
- Removed unprompted `Timeshift` boilerplate from the base AI system prompt.

## v3.5.7 — 2026-12-20
**Customizable `dysfunc go` Command Chains, Removed Rigid `sweep`/`ytdlp` Commands, and Leaner Manual Mode.**

### Added
- **Customizable `dysfunc go` engine (`dysfunc_cli/go_runner.py`)**: compose flexible one-sweep commands starting with `go`, e.g.:
  - `dysfunc go delete d-files x` — quarantine duplicate files immediately
  - `dysfunc go delete file.txt d-files x` — delete specific file(s) and duplicates together
  - `dysfunc go in ~/Downloads delete j-files d-files hash sort type clean e-dirs report x`
  - `dysfunc go delete *.tmp old:30d big:50M perm x` — globs, age/size filters, and permanent delete
- **User-Saved `go` Shortcuts**: `dysfunc go save <name> "<chain>"`, `dysfunc go aliases`, and `dysfunc go drop <name>`, persisted in `config.json` (`go_aliases`) with cycle protection. Includes starter shortcuts `tidy`, `musicfix`, `mediafix`, and `declutter`.
- **Inline Custom `go` Prompt in Manual Mode**: run built-in `go` presets or type any custom `dysfunc go` chain right after picking a folder.

### Changed & Removed
- **Removed `dysfunc sweep` and `dysfunc ytdlp` / `dysfunc dl`** (and `dysfunc_cli/sweeps.py`) in favor of the general-purpose, customizable `dysfunc go` command language.
- Updated `PRIVACY_AND_DISCLAIMER.md`, `README.md`, `docs/`, and installers to v3.5.7.

## v3.5.6 — 2026-12-20
**Deep macOS & Windows Optimizations, Complete Manual Mode Overhaul, One-Sweep Commands (`sweep` + `yt-dlp`), Stability Cleanup, and Privacy Policy & Responsibility Disclaimer.**

### Added
- **One-Sweep Folder Command (`dysfunc sweep [path]`)**: runs declutter, organize, FAT32/Windows-safe filename polish, empty-folder pruning, optional `playlist.m3u` generation, `.dysfunc-undo.json` receipt, and `dysfunc-data/dysfunc-report.txt` in a single guided sweep (`--profile auto|downloads|music|media|deep`, `--dry-run`, `-y`).
- **All-in-One `yt-dlp` Sweep (`dysfunc ytdlp <url>` / alias `dysfunc dl`)**: downloads audio (MP3 w/ embedded metadata & cover art) or video (MP4), supports full playlists, checks for `yt-dlp`/`ffmpeg` and prints exact OS install commands (`apt`/`brew`/`winget`) if missing, uses safe argv execution (never `shell=True`), and automatically numbers, sanitizes, and generates `playlist.m3u` in the same sweep.
- **Privacy Policy, Open-Source Notice & Responsibility Disclaimer (`PRIVACY_AND_DISCLAIMER.md`)**: thorough, transparent, non-restrictive MIT-compatible policy covering zero-malware assurance, local-first privacy, third-party AI disclaimers, and scope of responsibility.

### Optimized for macOS & Windows
- **Windows native arrow-key menus (`msvcrt`)**: full `↑`/`↓`/`Space`/`Enter`/`Esc`/`q` navigation inside Windows Terminal, PowerShell, and CMD (no longer falls back to plain numbered input).
- **Windows VT100 ANSI & UTF-8 console enabling**: automatic `SetConsoleMode` + stdio UTF-8 configuration so box-drawing borders and colors render cleanly on Windows 10/11.
- **Windows drive type & volume label detection** (`GetDriveTypeW` / `GetVolumeInformationW`), skipping optical discs cleanly.
- **Windows reserved filename protection** inside `sanitize_filename` (`CON`, `PRN`, `AUX`, `NUL`, `COM1–9`, `LPT1–9`).
- **Windows self-updater**: `dysfunc update` runs `install.ps1` via PowerShell on Windows (and `install.sh` on Linux/macOS).
- **macOS `/Volumes` optimization**: skips internal APFS system volumes (`Preboot`, `Recovery`, `VM`, `Update`, `com.apple.*`).
- **OS-aware backup reminders**: **Timeshift** on Linux, **Time Machine** on macOS, **File History / System Restore** on Windows via `platform_check.get_os_profile()`.

### Improved
- **Manual Mode Overhaul**: replaced cluttered walls of text with a clear **4-step progress bar**, a tidy **Folder Dashboard** box, a **One-Sweep Action Hub** (including `yt-dlp`), and boxed final summary cards.
- **Code cleanup & stability**: unified OS profile metadata, fixed Windows/macOS path messages across `cli.py`/`commands.py`/`undo.py`, and simplified `ui.py` raw-mode wrappers.
- **README bottom trust notice**: clearly documents zero malware, SimplStudios developer testing, full open-source inspectability, and user-device responsibility.

---

## v3.4.6 — 2026-12-20
**Official rename to DysFunction (command stays `dysfunc`), Cross-Platform Support (Linux, macOS, Windows), Tavily Web Search, Virtual Computer Background Jobs & Seamless `sudo`, Smart Error Diagnosis, Newest-First Models & UI Polish.**

### Added
- **Official name: DysFunction** by **SimplStudios** (free, open-source file organizer & alternative to Claude Code / Claude Cowork). The CLI command remains short: **`dysfunc`**.
- **macOS & Windows support** alongside Linux:
  - Cross-platform OS checks & system-path protection (`is_protected_path` covers Linux, macOS, and Windows).
  - Cross-platform drive discovery (`/Volumes` on macOS, `A:\`–`Z:\` on Windows, `lsblk` & mountpoints on Linux).
  - Cross-platform Recycle Bin / Trash inspection (`~/.local/share/Trash`, `~/.Trash`, `C:\$Recycle.Bin`).
  - Updated `install.sh` / `uninstall.sh` for **Linux & macOS** + new **`install.ps1`** PowerShell installer for **Windows**.
- **Tavily Web Search (`search_tool`) & Site Inspector (`inspect_site`)**:
  - Clean numbered result cards (`WEB SEARCH`) and site inspection cards (`SITE INSPECT`).
  - Automatically defers to native search when the active model/provider already has built-in search (e.g. OpenRouter `:online` or `perplexity/`).
  - New slash commands: `/search <query>`, `/inspect <url>`, `/tavily`, plus Tavily key setup inside `dysfunc settings` (saved with `chmod 0600`).
- **Virtual Computer Background Command Runner & Seamless `sudo` Passthrough**:
  - Long-running commands (downloads, installs, builds) stay alive in the background with a `job_id` instead of timing out prematurely.
  - New Admin tools: `check_command_job`, `wait_for_command`, and `stop_command_job`, plus `/jobs` slash command.
  - Interactive `sudo` password prompt detection on POSIX PTYs: type your password securely right in the terminal without interrupting or restarting the AI command (passwords are hidden and redacted from AI logs).
- **Smart API Error Diagnosis Cards**:
  - Differentiates no internet/DNS, connection refused, timeout, SSL errors, invalid JSON, and HTTP `400/401/402/403/404/408/413/422/429/5xx` with likely cause + clear next step.
- **CHANGELOG.md** tracking all releases.

### Improved
- **Two-line double-bordered ASCII startup banner** (`╔═...═╗` / `╚═...═╝`) featuring `DysFunction`, version, `by SimplStudios`, OS, and `dysfunc`.
- **Emoji- & Unicode-safe wrapping**: fixed mid-word cutoffs near the terminal window wall inside AI cards, terminal cards, search cards, and error cards.
- **Live model sorting**: newer models now appear at the top across Cohere, Gemini, Groq, OpenRouter (newest free models first, then newest paid), and custom providers.
- **Silent token saving**: leaner system prompt + automatic trimming of oversized tool outputs from older turns without weakening recent context.
- **Energy-matched tone**: AI naturally matches the user's excitement when celebrating wins while staying chill and crisp otherwise.

---

## v2.4.6 — 2026-12-19
- Added batch/glob `move_or_copy` support for `Downloads` and nested folders with automatic Undo/Redo receipts.
- Added Admin-only `view_recycle_bin` tool.
- Upgraded thinking streamer to a non-blocking background thread so the AI keeps executing tools and replying immediately.
- Improved natural friend-like voice and proactive `MEMORY.md` / `PREFERENCES.md` updates.

---

## v2.4.5 — 2026-12-19
- Fixed Markdown literal `\n` escaping and clean wrapping inside AI chat cards.
- Bolded the active AI model name in the card header.
- Calibrated speed-reader thinking pace (~0.14s–0.38s per chunk).

---

## v2.4.0 — 2026-12-19
- Color-coded boxed terminal chat interface (`YOU`, `THOUGHT`, `TOOL`, `AI`).
- Speed-reader single-line thinking stream that replaces old chunks cleanly in place.
- Added `read_docs` + full technical `docs/TUTORIAL.md` and dedicated `dysfunc-data/` reports folder.
- Added Admin `run_shell_command` tool and live `check_permissions` awareness.

---

## v2.3.2 — 2026-12-19
- Added **Groq**, **OpenRouter**, and Markdown-configurable **custom OpenAI-compatible providers** (`PROVIDERS.md` + `docs/CUSTOM_PROVIDERS.md`).
- Replaced hardcoded model lists with **live API model fetching** and searchable menus with offline caching.
- Added **API key ring & automatic rotation** when rate/token limits hit.
- Expanded AI toolkit (`folder_tree`, `compare_folders`, `diff_files`, `archive_files`, `extract_archive`, `edit_metadata`, `replace_in_files`, `system_snapshot`, etc.).

---

## v2.1.0 — 2026-12-18
- Auto-save detected environment API keys to device (`chmod 0600`).
- Added cooperative system-file caution guidelines.
- Added collapsible thinking block toggle (`/think`).
- Added persistent `MEMORY.md` and `PREFERENCES.md`.
- Added Markdown bold/header/list rendering.

---

## v1.0.0 — 2026-12-17
- Initial zero-dependency Python 3 release: 3-phase interactive wizard, MP3/audio sequence preservation (`001 - Mood fr.mp3`), duplicate & integrity checks, safe `.dysfunc_trash` quarantine, `.dysfunc-undo.json` rollback, and one-line installer.
