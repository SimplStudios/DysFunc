# DysFunction AI Agent Guide

**DysFunction AI** (v4.0.1, by **SimplStudios**) is a conversational, tool-using terminal agent built right into DysFunction — a **free, open-source alternative to Claude Code / Claude Cowork** for **Linux, macOS, and Windows**, with zero extra pip packages required.

It supports **Cohere**, **Google Gemini**, **Groq**, **OpenRouter**, **Cloudflare Workers AI**, and **any custom OpenAI-compatible provider** (Ollama, LM Studio, vLLM, Mistral, Together, DeepSeek, etc.) with **live newest-first model fetching**, **Tavily web search + site inspection**, **virtual computer background jobs + seamless `sudo` passthrough**, **smart API error diagnosis**, and **automatic API key rotation**.

---

## 1. Quick Start

Run `dysfunc` and pick **Automatic (AI)**, or jump straight in:

```bash
dysfunc ai
dysfunc ai -p /path/to/project
dysfunc ai "scaffold a python script and add a README"
```

---

## 2. Providers, Live Model Fetching & Key Rotation

DysFunc **never hardcodes stale model lists**. Whenever you open `/model` (or `dysfunc settings` → **Model Selector**), it queries the provider's live API and caches results in `~/.config/dysfunc/models_cache.json` for offline fallback.

| Provider | Chat Endpoint | Live Models Endpoint | Env Variable | Get API Key |
| --- | --- | --- | --- | --- |
| **Cohere** | `https://api.cohere.com/v2/chat` | `https://api.cohere.com/v1/models?endpoint=chat` | `COHERE_API_KEY` | https://dashboard.cohere.com/api-keys |
| **Google Gemini** | `https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` | `https://generativelanguage.googleapis.com/v1beta/models` | `GEMINI_API_KEY` | https://aistudio.google.com/apikey |
| **Groq** | `https://api.groq.com/openai/v1/chat/completions` | `https://api.groq.com/openai/v1/models` | `GROQ_API_KEY` | https://console.groq.com/keys |
| **OpenRouter** | `https://openrouter.ai/api/v1/chat/completions` | `https://openrouter.ai/api/v1/models` *(free models bubbled to top!)* | `OPENROUTER_API_KEY` | https://openrouter.ai/keys |
| **Cloudflare Workers AI** | `https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions` | `.../accounts/{account_id}/ai/models/search?task=Text%20Generation&per_page=100` | `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, optional `CLOUDFLARE_GATEWAY_ID` | https://dash.cloudflare.com/?to=/:account/ai/workers-ai |
| **Custom (`.md`)** | `{base_url}/chat/completions` | `{base_url}/models` | `env_key` in `PROVIDERS.md` | Provider's dashboard |

- **Cloudflare Workers AI setup:** Run `/cloudflare` (or pick Cloudflare in `/provider`). Fastest route: open `https://dash.cloudflare.com/?to=/:account/ai/workers-ai` → **Use REST API** → **Create a Workers AI API Token** → copy your **Account ID** and **API Token** (shown once!). For a custom token, grant `Workers AI - Read` + `Workers AI - Edit` at `https://dash.cloudflare.com/profile/api-tokens` (leave Client IP Filtering & TTL blank for no restrictions) instead of using the Global API Key. Docs: `https://developers.cloudflare.com/workers-ai/get-started/rest-api/`, `https://developers.cloudflare.com/workers-ai/models/`, and `https://developers.cloudflare.com/ai-gateway/tutorials/create-first-aig-workers/`.

- **Searchable model picker:** Narrow down huge lists (like OpenRouter's 200+ models) by keyword, refresh live anytime, or type a custom model ID.
- **Custom providers tutorial:** See [`docs/CUSTOM_PROVIDERS.md`](CUSTOM_PROVIDERS.md) to add Ollama, LM Studio, Mistral, Together, DeepSeek, vLLM, or any OpenAI-compatible server via `~/.config/dysfunc/PROVIDERS.md`.

### Automatic API Key Rotation

Paste multiple keys per provider (either comma-separated in your env var or via `/keys` → **Add API key(s)**). All keys are stored locally in `~/.config/dysfunc/config.json` with **`0600` (owner-only)** permissions.

```bash
export GROQ_API_KEY="gsk_first_key,gsk_second_key,gsk_third_key"
dysfunc ai
```

When a key hits HTTP 429 (rate limit) or HTTP 402/quota exhaustion, DysFunc silently rotates to the next backup key and retries the current turn automatically:

```text
↻ Key #1 hit rate/token limit — switched to Key #2 automatically.
```

If all saved keys are depleted, DysFunc reminds you that `dysfunc manual` and all CLI commands work 100% free with zero tokens.

---

## 3. Complete AI Tool Suite

### Open Tools (`Open` permission — ON by default)
- `discover_drives`, `list_directory`, `scan_directory`, `find_files`, `disk_stats`, `music_audit`
- **`folder_tree`** — Bounded ASCII directory tree for fast project overview
- **`compare_folders`** — Side-by-side comparison (only in A, only in B, size differences)
- **`symlink_info`** — List symbolic links and catch broken/dangling links
- **`system_snapshot`** — Read-only OS, kernel, arch, CPU cores, Python version & disk usage

### Read Tools (`Read` permission — ON by default)
- `read_file`, `search_text`, `file_info` (inode, mode, magic header, SHA-256, ID3), `find_duplicates`, `check_integrity`, `inspect_trash`, `inspect_receipt`
- **`diff_files`** — Unified diff between two text files

### Write Tools (`Write` permission — ON by default)
- `write_file` (any text/code/binary base64/`+x`), `create_directory`, `batch_create_files`, `edit_file`, `patch_file`, `edit_metadata` (timestamps, `chmod`, ID3v2.3 tags)
- **`move_or_copy`** — Move/copy files or folders safely (`overwrite=false` default) with Undo/Redo receipts
- **`archive_files`** — Pack `.zip` or `.tar.gz` archives cleanly
- **`extract_archive`** — Safely extract `.zip` / `.tar.gz` with strict zip-slip/path-traversal protection
- **`replace_in_files`** — Bulk find-and-replace across matching files with `dry_run` & Undo/Redo byte snapshots
- `delete_files`, `organize_files`, `sanitize_names`, `prune_empty_dirs`, `create_playlist`, `restore_undo`, `redo_last_undo`

### Admin Tool (`Admin` permission — **OFF by default**)
- `run_shell_command` & protected Linux system paths *(AI stays extra cautious with system files even when ON without spamming warnings)*

### Memory, Skills & Folders
- `list_skills`, `configure_default_folders`, `read_memory` / `update_memory` (`MEMORY.md`), `read_preferences` / `update_preferences` (`PREFERENCES.md`), `end_conversation`

> **Important Linux safety note:** System files (`/etc`, `/usr`, `/var`, `/boot`, `/lib`, etc.) **cannot be rolled back by DysFunc Undo**. For Linux system-level rollbacks, install and use **Timeshift** (or Btrfs/ZFS snapshots).

---

## 4. Thinking Modes & Terminal Markdown

By default, each thought renders as a sleek one-line toggle (no cluttered boxes):

```text
▸ thought #1 · 1.4s (4 lines · /think)
```

- `/think compact` — single-line toggle *(default)*
- `/think stream` — streams thought lines smoothly
- `/think expanded` — always shows full thought inline
- `/think off` — hides thoughts and disables reasoning tokens where supported
- Replies render **`**bold**`**, *`*italic*`*, `` `code` ``, headings, and fenced code blocks cleanly.

---

## 5. Slash Commands Inside AI Chat

- `/provider` — Switch provider (`Cohere`, `Gemini`, `Groq`, `OpenRouter`, `Cloudflare`, or custom `.md`)
- `/cloudflare` (alias `/cf`) — Set Cloudflare Account ID, scoped API Token & optional AI Gateway ID
- `/keys` — Manage API key ring, add comma-separated keys & rotate manually
- `/model` — Fetch & search live models from the active provider
- `/think [compact|stream|expanded|off|N|all]` — Switch thinking mode or inspect thought #N
- `/memory [note]` / `/prefs [rule]` — View or append to persistent `MEMORY.md` / `PREFERENCES.md`
- `/workspace` (alias `/ws`) — Manage default coding workspace & saved folders
- `/skills` — List built-in and custom `~/.config/dysfunc/skills/*.md` skills
- `/undo` / `/redo` — Roll back or re-apply last run (shows previous → current file sizes)
- `/permissions` — Toggle `Open`, `Read`, `Write`, `Admin` live
- `/end_convo` (alias `/end`) — End the conversation immediately (warns & stops any running command processes first)
- `/settings` / `/clear` / `/help` / `/exit`
