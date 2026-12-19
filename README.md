# DysFunc

```
  ____              _____
 |  _ \ _   _ ___  |  ___|   _ _ __   ___
 | | | | | | / __| | |_ | | | | '_ \ / __|
 | |_| | |_| \__ \ |  _|| |_| | | | | (__
 |____/ \__, |___/ |_|   \__,_|_| |_|\___|
        |___/

  Welcome to DysFunc!  v2.1.1 · Linux CLI
  Organize your digital life
```

A lightweight, **Linux-only** terminal file manager, organizer, and AI coding agent built strictly with Python 3's standard library (zero external dependencies). Choose **Manual Mode** or **Automatic (DysFunc AI Agent)** powered by your own **Cohere** or **Google Gemini** API key.

## Quick Install (Linux only)

```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sudo sh
```

User-only (no `sudo` during install):

```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sh -s -- --user
```

> On most Linux distros, `sudo` strips `~/.local/bin` via `secure_path`. Use `sudo ~/.local/bin/dysfunc` for `--user` / `pipx` installs, or install system-wide with the main command above. Run `hash -r` if your shell cached an old lookup.

## DysFunc AI Agent (v2.1.1)

Launch `dysfunc` and pick **Automatic (AI)**, or run:

```bash
dysfunc ai
dysfunc settings     # Keys, models, default folders, thinking dropdown, perms, retention, updates
```

- **Create & edit anything:** Create any file type (code, configs, scripts with `+x`, Markdown, HTML, SVG, or binary via base64), scaffold folders in batches, patch files surgically, and edit metadata (`mtime`/`atime`, POSIX `chmod`, and **MP3 ID3v2.3 tags**).
- **Default coding folders:** Save your favorite workspace(s) in `dysfunc settings` or `/workspace`.
- **Agent skills:** Built-in skills plus custom `.md` skills in `~/.config/dysfunc/skills/` (`/skills`).
- **Undo & Redo receipts:** `.dysfunc-undo.json` and `.dysfunc-redo.json` track **previous → current file sizes** and exact byte snapshots in `.dysfunc-history/`. If the AI makes a mistake, it apologizes and rolls back immediately. *(System files cannot be undone by DysFunc — use **Timeshift** on Linux for system rollbacks.)*
- **Thinking dropdown:** Collapsed `▸ Thought` bar by default; expand/collapse any thought with `/think` (or switch to `expanded` / `hidden`).
- **Providers:** Cohere (`command-a-03-2025`, `command-a-reasoning-08-2025`, `command-r-plus-08-2024`, `command-r-08-2024`) & Google Gemini (`gemini-helium`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-3.5-flash-lite`) — plus custom model IDs.
- **Permissions:** `Open` (ON), `Read` (ON), `Write` (ON), `Admin` (**OFF by default**; AI stays extra cautious with system files even when ON without spamming warnings on everyday tasks).
- **Auto-saved API keys:** Keys entered once or read from `COHERE_API_KEY` / `GEMINI_API_KEY` are saved automatically to this device (`chmod 0600`).
- Full documentation: [`docs/AI_GUIDE.md`](docs/AI_GUIDE.md)

## Commands (`dysfunc help`)

```bash
dysfunc help                   # Full command overview
dysfunc help <command>         # Examples for any command (e.g. ai, rm, music, undo, redo)
dysfunc                        # Choose Manual wizard or Automatic (AI) mode
dysfunc manual                 # Jump straight into the 3-phase wizard
dysfunc ai                     # Interactive AI agent (Cohere / Gemini)
dysfunc settings               # Keys, models, default folders, thinking, perms, updates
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
