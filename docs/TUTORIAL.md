# DysFunction Complete Technical Tutorial & Reference (v3.6.9)

Made by **SimplStudios** — free, open-source file organizer and alternative to Claude Code / Claude Cowork (CLI command: **`dysfunc`**).
Runs on **Linux, macOS, and Windows** with zero external pip dependencies.

> **AI Self-Reference:** DysFunction AI can read this manual anytime using `read_docs(doc="tutorial", query="...")`.

---

## Table of Contents

1. [Architecture & Design Philosophy](#1-architecture--design-philosophy)
2. [Installation, Updating & Uninstalling](#2-installation-updating--uninstalling)
3. [Filesystem Layout & `dysfunc-data/`](#3-filesystem-layout--dysfunc-data)
4. [Complete CLI Command Reference](#4-complete-cli-command-reference)
5. [Smart Sequence Numbering & MP3 / ID3 Internals](#5-smart-sequence-numbering--mp3--id3-internals)
6. [Undo, Redo & Receipt JSON Schema](#6-undo-redo--receipt-json-schema)
7. [DysFunc AI Agent: UI, Speed-Reader Stream & Memory](#7-dysfunc-ai-agent-ui-speed-reader-stream--memory)
8. [Providers, Live Model Fetching & API Key Rotation](#8-providers-live-model-fetching--api-key-rotation)
9. [Complete AI Tool Catalog (Exact Parameters)](#9-complete-ai-tool-catalog-exact-parameters)
10. [Terminal Command Execution (`run_shell_command`)](#10-terminal-command-execution-run_shell_command)
11. [Security & Linux Safety Model](#11-security--linux-safety-model)
12. [Practical End-to-End Recipes](#12-practical-end-to-end-recipes)
13. [Troubleshooting](#13-troubleshooting)

---

## 1. Architecture & Design Philosophy

DysFunction (CLI command: `dysfunc`) is a **cross-platform (Linux, macOS, Windows)**, **zero-dependency** Python 3 (3.8+) command-line tool and free, open-source alternative to Claude Code / Claude Cowork made by **SimplStudios**.

- **Runtime dependencies:** None (`dependencies = []` in `pyproject.toml`). Only Python standard library modules (`os`, `sys`, `json`, `urllib`, `subprocess`, `tarfile`, `zipfile`, `difflib`, `hashlib`, `struct`, `termios`, `shutil`, `platform`, `re`, etc.).
- **Source layout (`dysfunc/dysfunc_cli/`):**

| Module | Responsibility |
| --- | --- |
| `cli.py` | Main entrypoint, mode selector (Manual vs AI), 3-phase interactive wizard, flag parsing |
| `commands.py` | Standalone subcommands (`help`, `go`, `rm`, `dupes`, `check`, `music`, `sort`, `rename`, `prune`, `stats`, `find`, `info`, `trash`, `undo`, `redo`, `jobs`, `update`, `settings`, `ai`) |
| `go_runner.py` | Customizable composable `dysfunc go` command engine with short tokens (`d-files`, `c-files`, `j-files`, `e-dirs`, `x`, `perm`, `hash`, etc.) and user-saved shortcuts |
| `scanner.py` | Fast metadata-only `os.scandir` indexer; ignores `.git`, `.dysfunc_trash`, `.dysfunc-history`, and `dysfunc-data` |
| `declutter.py` | Duplicate detection (same-folder, cross-folder, SHA-256 content hash), corruption checks (magic headers + JSON/ZIP parsing), junk detection |
| `organizer.py` | Smart sequence numbering (preserves zero-pad widths like `001 - Mood fr.mp3`), ID3 music order, sort by type/date/alpha |
| `polish.py` | Empty folder sweeper, FAT32/MP3 Rename Doctor, relative `.m3u` playlist generator, storage snapshot, and `dysfunc-data/dysfunc-report.txt` writer |
| `metadata.py` | Pure-stdlib timestamp (`mtime`/`atime`), POSIX octal `chmod`, and **ID3v2.3 frame writer** |
| `undo.py` | LIFO Undo/Redo engine (`.dysfunc-undo.json`, `.dysfunc-redo.json`, `.dysfunc-history/`), size delta tracking, Linux Timeshift guard |
| `drives.py` | Discovers removable USB/SD/MP3/MTP mounts and common user directories |
| `config.py` | Atomic `0600` JSON config, multi-key ring & rotation, live model cache, job retention registry |
| `custom_providers.py` | Parses & writes `~/.config/dysfunc/PROVIDERS.md` for arbitrary OpenAI-compatible servers |
| `ai_providers.py` | Zero-dependency REST adapters + live `/models` fetchers for Cohere, Gemini, Groq, OpenRouter & custom providers |
| `ai_tools.py` | Permission-gated tool registry (`TOOL_SPECS`) and executors (`execute_tool`) |
| `ai_agent.py` | Color-coded terminal chat UI, emoji-safe wrapping, error cards, search cards, silent token compaction, speed-reader thinking stream, key rotation, slash commands |
| `web_search.py` | Tavily web search (`search_tool`), site inspection (`inspect_site`), native-search detection |
| `virtual_shell.py` | Background virtual-computer shell job runner (`check_command_job`, `wait_for_command`, `stop_command_job`) + seamless POSIX PTY `sudo` password passthrough |
| `ai_skills.py` | 6 built-in skills + custom skills loader |
| `memory.py` | Persistent `MEMORY.md` (global + per-workspace) and `PREFERENCES.md` |
| `markdown_render.py` | Pure-stdlib ANSI Markdown renderer (`**bold**`, `*italic*`, `` `code` ``, headings, code blocks) |
| `updater.py` | Checks GitHub (`SimplStudios/DysFunc`) for newer semver releases and auto-updates cleanly |
| `platform_check.py` | Cross-platform OS profile (Linux/macOS/Windows), Windows VT100/UTF-8 console setup, `is_protected_path()`, and `SUDO_USER` real-user resolution |
| `spinner.py` / `ui.py` / `ascii_art.py` | Loading wheel, arrow-key menus, toggle checklists, confirmations, pager, ANSI styling |

---

## 2. Installation, Updating & Uninstalling

### System-wide install (recommended)
```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sudo sh
```
- Installs files into `${PREFIX}/share/dysfunc` (default `/usr/local/share/dysfunc`), including `docs/`.
- Links the executable in `/usr/local/bin/dysfunc` and automatically symlinks `/usr/bin/dysfunc` if `/etc/sudoers` `secure_path` omits `/usr/local/bin`.

### User-only install (no `sudo` required)
```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sh -s -- --user
```
Installs into `~/.local/share/dysfunc` and `~/.local/bin/dysfunc`. When running elevated on USB/MP3 mounts, use `sudo ~/.local/bin/dysfunc`.

### Updating
```bash
dysfunc update               # Check GitHub & install update automatically
dysfunc update --check-only  # Check without installing
```
DysFunc also checks automatically every 12 hours (toggleable in `dysfunc settings` → **Retention & Updates**).

### Uninstalling
```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/uninstall.sh | sudo sh
```
Leaves your personal files, drives, and `dysfunc-data/` reports untouched.

---

## 3. Filesystem Layout & `dysfunc-data/`

### Per-workspace / cleaned-folder artifacts
| Path | Purpose |
| --- | --- |
| `<folder>/dysfunc-data/dysfunc-report.txt` | Dedicated folder for all DysFunc audit reports |
| `<folder>/dysfunc-data/<name>.log` | Full raw terminal command outputs saved by AI `run_shell_command(..., save_output_to=...)` |
| `<folder>/.dysfunc_trash/` | Quarantine staging directory used by default instead of permanent unlink |
| `<folder>/.dysfunc-undo.json` | LIFO rollback manifest recording every reversible operation with previous → current file sizes |
| `<folder>/.dysfunc-redo.json` | Redo manifest generated automatically when you run `undo` |
| `<folder>/.dysfunc-history/` | Exact byte snapshots for edits, patches, metadata writes, and bulk replacements |
| `<folder>/.dysfunc/MEMORY.md` | Optional per-project persistent memory read by DysFunc AI |

> `scanner.py` skips `dysfunc-data`, `.dysfunc_trash`, `.dysfunc-history`, and `.git` automatically so reports and snapshots are never reorganized, flagged as duplicates, or accidentally deleted.

### Global user config (`~/.config/dysfunc/`, mode `0600`)
Even when invoked via `sudo`, DysFunc resolves the real `SUDO_USER` home directory and `chown`s config files back to your user account.

| File | Purpose |
| --- | --- |
| `config.json` | Active provider, multi-key rings, active key indices, selected live models, workspace folders, thinking mode, permissions, retention days, update flags |
| `models_cache.json` | Cached results from live `/models` fetches for offline fallback |
| `jobs.json` | Global registry of recent `.dysfunc-undo.json` / `.dysfunc-redo.json` jobs & expiry timestamps |
| `PROVIDERS.md` | Markdown configuration for custom OpenAI-compatible AI providers |
| `MEMORY.md` | Global persistent facts DysFunc AI remembers across sessions |
| `PREFERENCES.md` | Global tone, humor, formatting, and workflow preferences |
| `skills/*.md` | Optional user-defined custom AI agent skills |

---

## 4. Complete CLI Command Reference

Global flags accepted across commands:
- `--dry-run` — Preview every planned change without writing or deleting anything
- `--no-color` — Disable ANSI escape sequences (also respects `NO_COLOR` and `TERM=dumb`)
- `-v` / `--version` — Print `DysFunction 3.6.9` and exit
- `-h` / `--help` — Show help overview (or `dysfunc help <command>`)

### Modes & Setup
```bash
dysfunc                    # Launch mode picker: Manual wizard or Automatic (AI)
dysfunc manual             # Jump straight into the 3-phase interactive wizard
dysfunc ai                 # Start DysFunc AI agent in default workspace (or cwd)
dysfunc ai -p /path        # Start AI agent pointed at a specific folder/drive
dysfunc ai "prompt text"   # Run an immediate initial prompt in the AI session
dysfunc settings           # Streamlined settings menu (alias: dysfunc config)
dysfunc update             # Check GitHub & auto-update (--check-only optional)
dysfunc jobs               # List recent undo/redo receipts & retention countdown
dysfunc jobs --prune       # Immediately delete expired receipts (never touches user files!)
```

### Deletion & Cleanup
```bash
dysfunc rm file1.txt file2.log               # Quarantine specific files
dysfunc rm -p ~/Downloads --pattern '*.tmp'  # Bulk match glob pattern
dysfunc rm -p ~/Logs --ext .log,.bak         # Match comma-separated extensions
dysfunc rm -p ~/Videos --larger 500M         # Threshold: B, K, M, G, T
dysfunc rm -p ~/Old --older 30d              # Threshold: s, m, h, d, w
dysfunc rm -p ~/Dir --empty                  # 0-byte empty files
dysfunc rm -p ~/Dir --junk                   # OS junk (.DS_Store, Thumbs.db, ._*)
dysfunc rm -p ~/Scratch --all                # ALL files in target folder
dysfunc rm -p ~/Dir -i                       # Interactive multi-select checklist
```
Extra flags: `-r/--recursive`, `--include-dirs`, `--permanent` (skips `.dysfunc_trash`), `--dry-run`, `-y/--yes`.

```bash
dysfunc dupes [path]               # Same-folder duplicate scan (name stem normalization)
dysfunc dupes [path] --global      # Cross-folder duplicates across subdirectories
dysfunc dupes [path] --hash        # Verify byte-for-byte identity via SHA-256
dysfunc dupes [path] --quarantine  # Move dupes to .dysfunc_trash (--permanent to unlink)

dysfunc check [path]               # Detect 0-byte empties, dangling symlinks, bad magic headers
dysfunc check [path] --quarantine  # Isolate broken files (--permanent to unlink)

dysfunc prune [path]               # Bottom-up empty subdirectory sweeper (never removes root)
dysfunc trash [path]               # List .dysfunc_trash contents & total size
dysfunc trash [path] --restore     # Restore via .dysfunc-undo.json
dysfunc trash [path] --empty       # Permanently purge .dysfunc_trash/
```

### Ordering & Audio / MP3 Tools
```bash
dysfunc music [path]                    # Audit prefixes, pad width, gaps, collisions & mixed sets
dysfunc music [path] --mode append      # Preserve existing 001..N, append unnumbered files
dysfunc music [path] --mode pad         # Normalize zero-pad width only (1 → 001)
dysfunc music [path] --mode gaps        # Close gaps & fix duplicate numeric prefixes
dysfunc music [path] --mode reindex     # Re-index cleanly (preserves pad width)
dysfunc music [path] --mode id3         # Order tracks via embedded ID3v1 / ID3v2 tags
dysfunc music [path] --sort mtime       # Sort key: mtime | mtime-desc | name | id3 | size
dysfunc music [path] --artist --m3u     # Format "01 - Artist - Title.mp3" & build playlist.m3u

dysfunc sort [path] --by number         # Smart sequence fix
dysfunc sort [path] --by music          # Audio track order
dysfunc sort [path] --by type           # Group into Music/Photos/Videos/Documents/Archives/Code
dysfunc sort [path] --by date           # Group into YYYY/MM - Month folders
dysfunc sort [path] --by alpha          # Bucket top-level files into A–Z / #

dysfunc rename [path]                   # FAT32 / MP3-player Rename Doctor (%20, <>:"/\|?*, .mp3.mp3)
```

### Inspection & Recovery
```bash
dysfunc stats [path] --top 10           # Category bars, total bytes & largest files
dysfunc find [path] --pattern '*.mp3'   # Fast os.scandir search (--ext, --larger, --older, --empty, --type)
dysfunc info <file_or_dir>              # Inode, octal mode, size, mtime, magic signature, SHA-256, ID3 tags
dysfunc undo [path] [--dry-run] [-y]    # LIFO rollback (.dysfunc-undo.json → writes .dysfunc-redo.json)
dysfunc redo [path] [--dry-run] [-y]    # Re-apply undone run (.dysfunc-redo.json → restores undo)
```

---

## 5. Smart Sequence Numbering & MP3 / ID3 Internals

DysFunc detects leading numbers like `"001 - Mood fr.mp3"`, `"02_Intro.flac"`, or `"3. Track.wav"`:
- If existing numbered files use zero-padding (e.g. `001` → width `3`), `detected_width` locks to **3** so newly appended tracks become `004 - ...`, `005 - ...` instead of breaking hardware MP3 players with `4 - ...`.
- Mixed directories (some numbered, some unnumbered) are handled intelligently: `append` keeps the existing numbers untouched and orders unnumbered files using your chosen `--sort` key (default oldest `mtime` or ID3 track number).
- **ID3 reading:** Parses both **ID3v2.3** (`TRCK`, `TIT2`, `TPE1`, `TALB`) and **ID3v1.1** 128-byte trailers.
- **ID3 writing (`metadata.py` / AI `edit_metadata`):** Writes valid **ID3v2.3** UTF-8 frames directly in pure Python stdlib without needing `mutagen` or `ffmpeg`, recording a full byte snapshot in `.dysfunc-history/` so Undo/Redo restores the exact original file bytes!

---

## 6. Undo, Redo & Receipt JSON Schema

Every reversible operation appends an `UndoAction` to `.dysfunc-undo.json`:

```json
{
  "version": "3.6.9",
  "root": "/home/user/Music",
  "created_at": "2026-12-19T13:30:00",
  "retention_days": 3,
  "expires_at": "2026-12-22T13:30:00",
  "actions": [
    {
      "kind": "edit",
      "src": "/home/user/Music/notes.txt",
      "dst": "/home/user/Music/notes.txt",
      "prev_size": 120,
      "new_size": 148,
      "size_summary": "120 B → 148 B (+28 B)",
      "backup_before": "/home/user/Music/.dysfunc-history/a1b2c3_notes.txt",
      "backup_after": "/home/user/Music/.dysfunc-history/d4e5f6_notes.txt",
      "note": "AI edit_file"
    }
  ],
  "system_warnings": []
}
```

Supported `kind` values: `create`, `mkdir`, `edit`, `metadata`, `move`, `rename`, `quarantine`.
- Running `dysfunc undo` replays actions in reverse (**LIFO**), verifies previous → current sizes, and writes `.dysfunc-redo.json`.
- Running `dysfunc redo` replays forward and restores `.dysfunc-undo.json`.
- **Retention:** Default is **3 days** (presets: 1, 2, 3, 4, 5 days, custom, or `0` = keep forever). Expired receipts and `.dysfunc-history/` snapshots are pruned automatically — user files are never deleted.
- **System-file boundary:** DysFunc refuses to record/undo protected Linux paths (`/`, `/etc`, `/usr`, `/var`, `/boot`, `/lib`, `/bin`, `/sbin`, `/proc`, `/sys`, `/dev`). Always use **Timeshift** (or Btrfs/ZFS snapshots) for OS-level rollback.

---

## 7. DysFunc AI Agent: UI, Speed-Reader Stream & Memory

Launch with `dysfunc ai` or select **Automatic (AI)** from `dysfunc`.

### Color-Coded Chat Layout
Every message type is clearly boxed/bordered and color-coded so nothing blends together:
- **Green box (`YOU`)** — Your input
- **Magenta rail / drawer (`THOUGHT`)** — Internal AI reasoning
- **Yellow timeline (`↳ tool(...) ✓/✗`)** — Live tool calls
- **Boxed green/red terminal card (`TERMINAL · rc=0 · 0.04s`)** — Command output from `run_shell_command`
- **Cyan box (`DYSFUNC AI · model`)** — Assistant reply with real ANSI Markdown (`**bold**`, `*italic*`, `` `code` ``, headings, code blocks)

### Thinking Modes (`/think`)
| Mode | Behavior |
| --- | --- |
| `compact` *(default)* | Single sleek magenta line: `┊ ▸ thought #1 · 1.4s (12 lines · /think)` |
| `stream` | **Speed-reader ticker** — overwrites **one single line in place** (`◌ thought #1 [5/12] │ ...`), deleting old thought text as new lines fly by so there's never a wall of text! |
| `expanded` | Full bordered magenta drawer showing thought lines inline |
| `off` | Hides thoughts and disables reasoning tokens where supported (saves tokens & latency!) |

Use `/think` (or `/think 2` / `/think all`) to inspect any recorded thought in the session.

### Persistent Memory & Preferences
- `~/.config/dysfunc/MEMORY.md` (global) and `<workspace>/.dysfunc/MEMORY.md` (project-local)
- `~/.config/dysfunc/PREFERENCES.md` (tone, humor, formatting, habits)
- Automatically injected into the system prompt on every turn and editable via `/memory`, `/prefs`, or naturally by telling the AI.

### Slash Commands
`/provider` · `/keys` · `/model` · `/think [mode|N|all]` · `/memory [note]` · `/prefs [rule]` · `/workspace` (`/ws`) · `/skills` · `/undo` · `/redo` · `/permissions` · `/settings` · `/clear` · `/help` · `/exit`

---

## 8. Providers, Live Model Fetching & API Key Rotation

DysFunc never hardcodes stale model dropdowns. Every provider queries its live `/models` endpoint and caches results in `models_cache.json`.

| Provider | Chat Endpoint | Models Endpoint | Env Variable |
| --- | --- | --- | --- |
| **Cohere** | `https://api.cohere.com/v2/chat` | `https://api.cohere.com/v1/models?endpoint=chat` | `COHERE_API_KEY` |
| **Google Gemini** | `https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` | `https://generativelanguage.googleapis.com/v1beta/models` | `GEMINI_API_KEY` |
| **Groq** | `https://api.groq.com/openai/v1/chat/completions` | `https://api.groq.com/openai/v1/models` | `GROQ_API_KEY` |
| **OpenRouter** | `https://openrouter.ai/api/v1/chat/completions` | `https://openrouter.ai/api/v1/models` *(FREE models sorted first)* | `OPENROUTER_API_KEY` |
| **Custom (`.md`)** | `{base_url}/chat/completions` | `{base_url}/models` | `env_key` in `PROVIDERS.md` |

- **Custom providers tutorial:** See `docs/CUSTOM_PROVIDERS.md` for copy-paste configs for **Ollama**, **LM Studio**, **vLLM**, **Mistral**, **Together**, and **DeepSeek**.
- **Automatic API Key Rotation:** Supply comma-separated keys via env var (`export GROQ_API_KEY="k1,k2,k3"`) or add multiple keys via `/keys`. On HTTP 429 or HTTP 402/quota exhaustion, DysFunc rotates to the next backup key and retries transparently. All keys are stored with `chmod 0600`.

---

## 9. Complete AI Tool Catalog (Exact Parameters)

### Always Available (`permission = none`)
| Tool | Key Parameters | Purpose |
| --- | --- | --- |
| `check_permissions` | *(none)* | Inspect exact live Open/Read/Write/Admin permissions mid-chat |
| `read_docs` | `doc` (`tutorial`\|`ai_guide`\|`custom_providers`\|`list`), `query`, `start_line`, `max_lines` | Read/search DysFunc's own technical docs |
| `list_skills` | *(none)* | List built-in & custom `~/.config/dysfunc/skills/*.md` skills |
| `configure_default_folders` | `action` (`list`\|`set_workspace`\|`add`\|`remove`), `path` | Manage coding workspace & saved folders |
| `read_memory` / `update_memory` | `content`, `mode` (`append`\|`replace`), `scope` (`global`\|`workspace`), `workspace` | Persistent `MEMORY.md` |
| `read_preferences` / `update_preferences` | `content`, `mode` (`append`\|`replace`) | Persistent `PREFERENCES.md` |
| `end_conversation` | `farewell` | Close chat *only after* user confirms goodbye |

### Open Tools (`permission = open`, ON by default)
| Tool | Key Parameters | Purpose |
| --- | --- | --- |
| `discover_drives` | *(none)* | List mounted USB/SD/MP3/MTP drives & home dirs |
| `list_directory` | `path`, `include_hidden` | List immediate directory contents |
| `scan_directory` | `path` | Fast metadata index & category summary |
| `find_files` | `path`, `pattern`, `ext`, `larger`, `smaller`, `older`, `empty_only`, `category` | Filtered metadata search |
| `disk_stats` | `path`, `top` | Space breakdown & largest files |
| `music_audit` | `path`, `recursive` | Inspect `001 - ...` numbering, gaps, collisions & mixed sets |
| `folder_tree` | `path`, `max_depth`, `include_hidden`, `max_entries` | Bounded ASCII directory tree |
| `compare_folders` | `path_a`, `path_b`, `recursive` | Only in A, only in B, different sizes |
| `symlink_info` | `path`, `broken_only` | List symlinks & detect dangling links |
| `system_snapshot` | `path` | Read-only OS, arch, CPU cores, Python & disk usage |

### Read Tools (`permission = read`, ON by default)
| Tool | Key Parameters | Purpose |
| --- | --- | --- |
| `read_file` | `path`, `start_line`, `max_lines` | Read file text lines |
| `search_text` | `path`, `query`, `max_results` | Substring search across text files |
| `file_info` | `path` | Inode, mode, size, mtime, magic signature, SHA-256, ID3 |
| `find_duplicates` | `path`, `cross_folder`, `content_hash` | Duplicate finder |
| `check_integrity` | `path` | 0-byte, dangling symlink & header validation |
| `inspect_trash` | `path` | List `.dysfunc_trash` items |
| `inspect_receipt` | `path`, `which` (`undo`\|`redo`) | Inspect receipt actions & size deltas |
| `diff_files` | `path_a`, `path_b`, `context_lines` | Unified diff between two text files |

### Write Tools (`permission = write`, ON by default)
| Tool | Key Parameters | Purpose |
| --- | --- | --- |
| `write_file` | `path`, `content` \| `content_base64`, `executable`, `overwrite`, `receipt_root` | Create/overwrite any file type (with Undo/Redo snapshot) |
| `create_directory` | `path`, `receipt_root` | Create nested directory |
| `batch_create_files` | `root`, `files` (`[{path, content, content_base64, executable}]`) | Scaffold multiple files in one receipt |
| `edit_file` | `path`, `old_text`, `new_text`, `receipt_root` | Exact substring replace with byte snapshot |
| `patch_file` | `path`, `append` \| `replacements` \| `start_line`/`end_line`/`replacement_text` | Multi-chunk / line-range / append patch |
| `replace_in_files` | `path`, `old_text`, `new_text`, `pattern`, `ext`, `dry_run`, `max_files` | Bulk find-and-replace with full Undo/Redo snapshots |
| `edit_metadata` | `path`, `mtime`, `atime`, `mode`, `id3` (`{title, artist, album, track, year, genre}`) | Edit timestamps, octal `chmod`, & ID3v2.3 tags |
| `move_or_copy` | `src` or `sources`, `dst`, `mode` (`move`\|`copy`), `conflict` (`skip`\|`rename`\|`overwrite`), `overwrite`, `receipt_root` | Move/copy Downloads, files, folders & globs with Undo/Redo receipt |
| `archive_files` | `sources`, `output_path` (`.zip`/`.tar.gz`/`.tgz`), `overwrite` | Pack archives cleanly |
| `extract_archive` | `archive_path`, `dest_dir`, `dry_run` | Safely extract `.zip`/`.tar*` with zip-slip/path-traversal blocking |
| `delete_files` | `paths`, `root`, `permanent` | Quarantine (default) or unlink files |
| `organize_files` | `path`, `strategy` (`number`\|`music`\|`type`\|`date`\|`alpha`), `mode`, `sort_by`, `recursive`, `include_artist`, `dry_run` | Full DysFunc organization strategies |
| `sanitize_names` | `path`, `dry_run` | FAT32 / MP3-player Rename Doctor |
| `prune_empty_dirs` | `path`, `dry_run` | Bottom-up empty folder sweeper |
| `create_playlist` | `path` | Generate relative `playlist.m3u` files |
| `restore_undo` | `path`, `dry_run` | LIFO rollback (writes redo receipt) |
| `redo_last_undo` | `path`, `dry_run` | Re-apply redo receipt |

### Admin Tool (`permission = admin`, **OFF by default**)
See Section 10 below for `run_shell_command`. Also includes `view_recycle_bin(query, sort_by, limit, extra_path)` to inspect the Linux desktop Recycle Bin (`~/.local/share/Trash`) and workspace `.dysfunc_trash` when Admin is ON.

---

## 10. Terminal Command Execution (`run_shell_command`)

When `[Admin]` permission is enabled in `dysfunc settings` or `/permissions` (after explicit confirmation), DysFunc AI can run **any Linux terminal command** with granular output control:

| Parameter | Default | Description |
| --- | --- | --- |
| `command` *(required)* | — | Any shell command (pipes, scripts, builds, package tools, git, etc.) |
| `cwd` | `default_workspace` or cwd | Working directory |
| `timeout` | `30` | Seconds before timeout (max `300`) |
| `env` | `{}` | Extra environment variables |
| `stdin_text` | `None` | Text piped into command stdin |
| `grep` | `""` | Case-insensitive regex/substring filter applied before slicing |
| `head_lines` | `None` | Keep only the first N lines |
| `tail_lines` | `None` | Keep only the last N lines (ideal for build/test logs!) |
| `max_output_chars` | `12000` | Max chars returned per stream (max `50000`) |
| `strip_ansi` | `true` | Removes ANSI color escape sequences for clean AI reading |
| `merge_stderr` | `false` | Combine stderr into stdout |
| `save_output_to` | `""` | Save the **full raw output** to `<cwd>/dysfunc-data/<filename>` |

Returns structured JSON: `ok`, `command`, `cwd`, `returncode`, `timed_out`, `elapsed_sec`, `stdout`, `stderr`, `total_stdout_lines`, `total_stderr_lines`, `stdout_truncated`, `stderr_truncated`, and `saved_path`. In the chat UI, results render inside a compact green/red **TERMINAL** card.

---

## 11. Security & Linux Safety Model

- **Permission gates enforced twice:** Both in the AI's system prompt AND strictly inside `execute_tool()` in Python.
- **Protected system paths:** `/`, `/etc`, `/usr`, `/var`, `/boot`, `/lib`, `/bin`, `/sbin`, `/proc`, `/sys`, `/dev` are blocked unless `[Admin]` is explicitly enabled.
- **API keys:** Masked everywhere in output (`mask_key()`), written atomically with `chmod 0600`, chowned back to `SUDO_USER` when run under `sudo`.
- **Archive safety:** `extract_archive` blocks zip-slip (`../`), absolute paths, device nodes, and escaping symlinks.
- **System-file honesty:** DysFunc Undo never touches system paths and points you to **Timeshift** on Linux.

---

## 12. Practical End-to-End Recipes

### Recipe A: Organize an MP3 player without breaking `001 - Mood fr.mp3`
```bash
dysfunc music /media/$USER/MP3PLAYER --dry-run
dysfunc music /media/$USER/MP3PLAYER --mode append --sort mtime --m3u
dysfunc rename /media/$USER/MP3PLAYER
```

### Recipe B: Free up space safely with full rollback
```bash
dysfunc stats ~/Downloads --top 15
dysfunc dupes ~/Downloads --hash --quarantine
dysfunc rm -p ~/Downloads --ext .tmp,.part --older 14d
dysfunc jobs              # Check retention timer
dysfunc undo ~/Downloads  # Instant rollback if needed!
```

### Recipe C: Run local Ollama with zero API costs
1. Start `ollama serve` and pull a tool-capable model (e.g. `ollama pull qwen2.5-coder:7b`).
2. Add the `## ollama` block to `~/.config/dysfunc/PROVIDERS.md` with `auth_required: false`.
3. Run `dysfunc ai` → `/provider` → **Ollama (Local)** → `/model` (fetched live from `localhost:11434/v1/models`).

### Recipe D: Let the AI inspect logs with tight output control
Enable `[Admin]` via `/permissions`, then ask:
> *"Run our build script, filter for errors or warnings, show the last 40 lines, and save the full log to `build.log` inside `dysfunc-data/`."*

The AI calls:
```json
{
  "command": "./build.sh",
  "grep": "error|warn",
  "tail_lines": 40,
  "merge_stderr": true,
  "save_output_to": "build.log"
}
```

---

## 13. Troubleshooting

- **`sudo: dysfunc: command not found`:** Use the system-wide installer or run `sudo ~/.local/bin/dysfunc` for `--user` installs. Run `hash -r` if your shell cached an old path.
- **Thinking looks cluttered:** Run `/think compact` (single line) or `/think stream` (single-line speed-reader ticker that erases old lines) or `/think off` (saves tokens).
- **Rate limit / tokens depleted:** Add backup keys with `/keys` for automatic rotation, switch to OpenRouter free models or local Ollama via `/provider`, or run `dysfunc manual` (100% free, zero tokens).
- **Undo manifest not found:** Run `dysfunc jobs` to see every tracked directory and its remaining retention countdown.
- **Where did my reports go?** Check `<folder>/dysfunc-data/dysfunc-report.txt`.
