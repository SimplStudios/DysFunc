# DysFunc

```
  ____              _____
 |  _ \ _   _ ___  |  ___|   _ _ __   ___
 | | | | | | / __| | |_ | | | | '_ \ / __|
 | |_| | |_| \__ \ |  _|| |_| | | | | (__
 |____/ \__, |___/ |_|   \__,_|_| |_|\___|
        |___/

  Welcome to DysFunc!  v2.4.6 · Linux CLI
  Organize your digital life
```

A lightweight, **Linux-only** file organizer & **completely free, open-source Claude Code alternative** built strictly with Python 3's standard library (zero subscriptions, zero external pip packages). Its core mission stays organizing your digital life—drives, MP3 players, duplicates, numbering, and cleanups—plus an AI terminal agent powered by **Cohere**, **Google Gemini**, **Groq**, **OpenRouter**, or **any custom OpenAI-compatible provider** (Ollama, LM Studio, Mistral, DeepSeek, etc.).

## Quick Install (Linux only)

```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sudo sh
```

User-only (no `sudo` during install):

```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sh -s -- --user
```

> On most Linux distros, `sudo` strips `~/.local/bin` via `secure_path`. Use `sudo ~/.local/bin/dysfunc` for `--user` / `pipx` installs, or install system-wide with the main command above. Run `hash -r` if your shell cached an old lookup.

## What's New in v2.4.6

- **Downloads & Batch Move/Copy:** `move_or_copy` now supports shorthand folders (`Downloads`, `Desktop`, `Documents`, `Music`, `Pictures`, `Videos`), batch `sources`, glob patterns (`Downloads/*.zip`), and `conflict` policies (`skip`, `rename`, `overwrite`) with Undo/Redo receipts.
- **Admin Recycle Bin Viewer:** New Admin-gated `view_recycle_bin` tool inspects Linux desktop Trash (`~/.local/share/Trash/files` + `.trashinfo` original paths & deletion dates) and workspace `.dysfunc_trash` (off by default unless Admin is ON).
- **Natural Voice & Auto-Updating Memory:** Rewrote DysFunc AI's persona so it sounds like a sharp human friend instead of a scripted bot, and instructed it to continuously update `MEMORY.md` with lasting facts and `PREFERENCES.md` whenever you ask it to act a certain way.
- **Faster, Non-Blocking Thought Stream:** Sped up speed-reader pacing (`~0.14s–0.38s` per beat) and moved it to a background thread so the AI keeps running tools and never holds replies hostage waiting for the stream to finish.

- **Clean Wrapped Markdown in AI Chat:** Repairs double-escaped `\n\n` / `\"` prose (while leaving code blocks untouched), styles bullet and numbered lists, and word-wraps long lines cleanly inside the bordered AI card.
- **Bold AI Model Header & Aligned Borders:** Highlights the active model name in bold inside the `DYSFUNC AI · <model>` header with pixel-aligned box edges.
- **Readable Speed-Reader Stream:** Splits thoughts into comfortable word chunks and slows ticker pacing (`~0.55s–0.75s` per beat) so you can actually read thinking updates as old chunks erase in place.

- **Groq, OpenRouter & Custom Providers (`.md`):** Use Groq, OpenRouter (free models bubbled to the top!), or any OpenAI-compatible server (Ollama, LM Studio, vLLM, Mistral, Together, DeepSeek) via **`~/.config/dysfunc/PROVIDERS.md`**. Tutorial: [`docs/CUSTOM_PROVIDERS.md`](docs/CUSTOM_PROVIDERS.md).
- **Live Model Fetching (no stale hardcoded lists):** `/model` queries each provider's real `/models` endpoint with keyword search/filtering and offline caching (`models_cache.json`).
- **API Key Rotation:** Add multiple API keys per provider (or comma-separated env vars). When a key hits HTTP 429 or runs out of tokens/quota, DysFunc rotates to the next backup key and retries automatically.
- **Cleaner Provider & Key Settings:** Streamlined `dysfunc settings`, plus `/provider` and `/keys` right inside AI chat.
- **9 New AI Tools:** `folder_tree`, `compare_folders`, `symlink_info`, `system_snapshot`, `diff_files`, `move_or_copy`, `archive_files`, `extract_archive` (with zip-slip protection), and `replace_in_files` (with `dry_run` + Undo/Redo snapshots).

## DysFunc AI Agent

Launch `dysfunc` and pick **Automatic (AI)**, or run:

```bash
dysfunc ai
dysfunc settings     # Providers, key ring, live models, folders, thinking, perms, updates
```

- **Color-coded, boxed AI terminal UI:** Clear separation for **YOU** (green box), **THOUGHT** (magenta rail/drawer), **TOOL** (yellow timeline), **TERMINAL** (green/red output card), and **DYSFUNC AI** (cyan box with real ANSI Markdown).
- **Speed-reader thinking stream:** `/think stream` overwrites a single live line in place (deleting old thought text instead of dumping a wall of text), plus `compact`, `expanded`, and `off` (saves tokens!).
- **Enhanced terminal runner (`Admin` ON):** Runs any Linux command with `grep`, `head_lines`, `tail_lines`, ANSI stripping, `env`, `stdin_text`, `timeout`, `merge_stderr`, and saving full raw output straight to `dysfunc-data/`.
- **Dedicated `dysfunc-data/` folder:** All generated reports (`dysfunc-report.txt`) and saved command logs live cleanly inside `<folder>/dysfunc-data/`.
- **AI self-reference docs:** Built-in `read_docs` tool lets the AI read [`docs/TUTORIAL.md`](docs/TUTORIAL.md), [`docs/AI_GUIDE.md`](docs/AI_GUIDE.md), and [`docs/CUSTOM_PROVIDERS.md`](docs/CUSTOM_PROVIDERS.md) anytime.
- **Persistent `MEMORY.md` & `PREFERENCES.md`:** Remembers your OS, projects, folders, tone, humor, and habits across sessions.
- **Undo & Redo receipts:** `.dysfunc-undo.json` and `.dysfunc-redo.json` track **previous → current file sizes** with exact byte snapshots in `.dysfunc-history/`. *(System files cannot be undone by DysFunc — use **Timeshift** on Linux.)*
- **Granular permissions:** `Open` (ON), `Read` (ON), `Write` (ON), `Admin` (**OFF by default**).
- Full technical manual: [`docs/TUTORIAL.md`](docs/TUTORIAL.md) · [`docs/AI_GUIDE.md`](docs/AI_GUIDE.md) · [`docs/CUSTOM_PROVIDERS.md`](docs/CUSTOM_PROVIDERS.md)

## Commands (`dysfunc help`)

```bash
dysfunc help                   # Full command overview
dysfunc help <command>         # Examples for any command (e.g. ai, rm, music, undo, redo)
dysfunc                        # Choose Manual wizard or Automatic (AI) mode
dysfunc manual                 # Jump straight into the 3-phase wizard
dysfunc ai                     # Interactive AI agent (Cohere / Gemini / Groq / OpenRouter / custom)
dysfunc settings               # Providers, key rotation, live models, folders, perms, updates
dysfunc update                 # Check & auto-update from GitHub
dysfunc jobs [--prune]         # Recent undo/redo receipts & retention countdown (1–5+ days)
dysfunc rm ...                 # Single, bulk, pattern, ext, size, age, empty, --all, -i
dysfunc dupes [path]           # Folder-scoped, --global, --hash (SHA-256)
dysfunc check [path]           # 0-byte, dangling symlinks & magic-byte headers
dysfunc music [path]           # Audit/fix '001 - Mood fr.mp3', mixed sets & ID3 tags
dysfunc sort [path] --by ...   # number | music | type | date | alpha | mtime
dysfunc rename [path]          # FAT32 / MP3-player filename sanitizer
dysfunc prune [path]           # Sweep empty directories bottom-up
dysfunc stats [path]           # Disk usage breakdown, MIME bars & largest files
dysfunc find [path] ...        # Fast os.scandir search
dysfunc info <path>            # Inode, mode, magic header, SHA-256 & ID3 tags
dysfunc trash [path]           # --list | --restore | --empty
dysfunc undo [path]            # LIFO rollback (.dysfunc-undo.json → writes redo)
dysfunc redo [path]            # Re-apply undone run (.dysfunc-redo.json)
```

## Undo/Redo Retention & Auto-Updates

- `.dysfunc-undo.json`, `.dysfunc-redo.json`, and `.dysfunc-history/` are kept for **3 days by default** (configurable **1–5 days**, custom, or **0 = keep forever** in `dysfunc settings`). Check remaining timers anytime with `dysfunc jobs`.
- DysFunc checks `github.com/SimplStudios/DysFunc` every 12 hours and auto-updates cleanly when a new release lands (toggleable in `dysfunc settings`).

## Uninstall

```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/uninstall.sh | sudo sh
```

## Run tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT
