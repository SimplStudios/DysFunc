# DysFunc AI Agent Guide

**DysFunc AI** is a conversational, tool-using Linux coding & file-organizing agent built right into DysFunc v2.1.1 — zero extra pip packages required. It supports both **Cohere** (default) and **Google Gemini** using your own API key (BYO key).

---

## 1. Quick Start

Run `dysfunc` and pick **Automatic (AI)**, or jump straight in:

```bash
dysfunc ai
```

By default, `dysfunc ai` opens your configured **default coding workspace** (if set in `dysfunc settings` or `/workspace`), or your current directory:

```bash
dysfunc ai -p /path/to/project
dysfunc ai "scaffold a python script and add a README"
```

---

## 2. Default Coding Folders & Agent Skills

Configure one primary **default coding workspace** plus any number of saved default folders:

- In settings: `dysfunc settings` → **Default Coding Folders**
- In AI chat: `/workspace` (or `/ws`)
- By asking the AI directly (via `configure_default_folders`)

### Built-In Agent Skills
- **`create-any-file`** — Create any file type directly in a folder (code, config, Markdown, HTML, SVG, JSON, shell scripts with `+x`, or binary files via `content_base64`).
- **`scaffold-project`** — Create nested folder trees and starter files in one single Undo/Redo receipt.
- **`edit-and-patch`** — Read first, then apply exact edits, line-range replacements, multi-chunk patches, or appends with full before/after snapshots.
- **`metadata-editor`** — Edit file timestamps (`mtime`/`atime`), POSIX octal permissions (`chmod`), and **MP3 ID3v2.3 tags** (`title`, `artist`, `album`, `track`, `year`, `genre`) using pure Python stdlib.
- **`safe-rollback`** — If the AI makes a mistake, it sincerely apologizes and immediately rolls back via `.dysfunc-undo.json` (and writes `.dysfunc-redo.json`!).
- **`mp3-librarian`** — Preserves existing zero-padded numbering (`001 - Mood fr.mp3`), fixes mixed sets, sanitizes FAT32 names, and builds `.m3u` playlists.

Drop optional custom `.md` skill files in `~/.config/dysfunc/skills/` to extend the agent with your own workflows.

---

## 3. Undo & Redo Receipts (with Previous & Current File Sizes)

Every file creation, directory creation, edit, patch, metadata change, rename, move, and quarantine writes a **`.dysfunc-undo.json`** receipt (plus exact byte snapshots inside `.dysfunc-history/`).

- **Undo:** `dysfunc undo [path]` (or `/undo` in chat) reverses every action in LIFO order, prints **previous → current file sizes**, and writes **`.dysfunc-redo.json`**.
- **Redo:** `dysfunc redo [path]` (or `/redo` in chat) re-applies the undone run in forward order and restores `.dysfunc-undo.json`.
- **Inspect:** AI tool `inspect_receipt` previews either `undo` or `redo` receipts with size deltas.
- **Retention:** Kept for **3 days by default** (configurable **1–5 days**, custom, or **0 = keep forever** via `dysfunc settings`). Check with `dysfunc jobs` or prune expired ones with `dysfunc jobs --prune`. Your actual files are never deleted by retention expiry.

> **Important Linux safety note:** System files (`/etc`, `/usr`, `/var`, `/boot`, `/lib`, etc.) **cannot be rolled back by DysFunc Undo**. For Linux system-level rollbacks, install and use **Timeshift** (or Btrfs/ZFS snapshots).

---

## 4. Thinking Dropdown & Loading Wheel

By default, thinking renders as a fun, collapsed dropdown bar right above the AI's reply:

```text
╭─ ▸ Thought #1 · 1.4s (4 lines)  [/think to expand] ────╮
╰─────────────────────────────────────────────────────────╯
```

- Run `/think` (or `/t`) inside chat to open the interactive **arrow-key thinking dropdown** and toggle `▸` ↔ `▾` on any thought from the session.
- Use `/think latest`, `/think <number>`, or `/think all` for quick peeks.
- Switch modes anytime with `/think dropdown`, `/think expanded`, or `/think hidden` (or in `dysfunc settings`).
- A crisp animated **loading wheel** spins while thinking, reading, scanning, hashing, or writing files.

---

## 5. Bring Your Own API Key & Model Selector

Open settings anytime with `dysfunc settings` (or `/settings`). Keys are stored in `~/.config/dysfunc/config.json` with **`0600` (owner-only)** permissions — and if you launch with `COHERE_API_KEY` or `GEMINI_API_KEY` in your environment, DysFunc automatically saves it to this device so you don't have to re-enter it.

### Cohere Models
| Model | Best For |
| --- | --- |
| `command-a-03-2025` *(default)* | Flagship multi-step tool calling & intricate reasoning |
| `command-a-reasoning-08-2025` | Deep thinking blocks & hard problems |
| `command-r-plus-08-2024` | Long-context file reading & tool use |
| `command-r-08-2024` | Fast, lightweight tasks |
| *Custom model ID* | Enter any Cohere model string |

### Gemini Models
| Model | Best For |
| --- | --- |
| `gemini-helium` *(default)* | Fast everyday Q&A, organizing & tool calling |
| `gemini-4-neon` | Complex reasoning, scripting & multi-step tasks |
| `gemini-4-carbon` | Deep root-cause reasoning & intricate analysis |
| `gemini-3.5-flash-lite` | Ultra-lightweight & fast |
| *Custom model ID* | Enter any Gemini model string |

---

## 6. Granular Permissions (Strictly Enforced)

| Permission | Default | What It Controls |
| --- | --- | --- |
| **Open** | **ON** | Drives, list dirs, scan, search, disk stats, music audits |
| **Read** | **ON** | Read files, search text, file info/SHA-256/ID3, dupes, integrity, trash, **inspect receipts** |
| **Write** | **ON** | Create any file/dir, batch create, edit/patch, **edit metadata**, delete/quarantine, organize, playlists, **undo & redo** |
| **Admin** | **OFF** | **DANGEROUS:** `run_shell_command` & protected Linux system paths *(extra confirmation required; AI stays extremely cautious on system files even when ON, and only warns when it matters)* |

---

## 7. Slash Commands Inside AI Chat

- `/think [N|all|dropdown|expanded|hidden]` — Interactive thinking dropdown & display mode
- `/workspace` (alias `/ws`) — Manage default coding workspace & saved folders
- `/skills` — View built-in and custom agent skills
- `/undo` / `/redo` — Roll back or re-apply in the active workspace (shows prev → new sizes)
- `/permissions` — Toggle `Open`, `Read`, `Write`, `Admin` live
- `/model` — Switch active Cohere or Gemini model
- `/settings` — Full settings menu
- `/clear` — Reset conversation & thought history
- `/help` / `/exit`

And if you tell the AI "goodbye" or "I'm done", it warmly confirms the conversation is over before closing the session.
