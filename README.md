# DysFunction

**v3.5.9** · Organize your digital life · Made by **SimplStudios**

**DysFunction** is a free, and open-source alternative to Claude Code and Cowork!

**DysFunction turns a messy drive into a clean one in minutes.** It hunts down duplicates, corrupted files, and junk, then sorts, renumbers, and renames everything so your files and folders finally behave. 

Prefer to just *tell* it what you want? Plug in any AI provider (Cohere, Gemini, Groq, OpenRouter, or a local Ollama) and let the built-in agent do the work for you. It's like Claude Code, but better.

Every change is backed by one-command **Undo/Redo**, meaning you can undo and redo any changes you made to your file with dysfunc.json (like a personal recycle bin) with zero dependencies, and zero subscriptions, so you can run it on anything without fear of breaking anything. It not only organizes your system, but other systems too! Plug in any drive or device that mounts as a folder: USB sticks, SD cards, MP3 players, external drives. And you can organize your files in a matter of minutes! Take back your digital life with **DysFunction**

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

## What's New in v3.5.9
- **Fixed mid-session auto-update crash (`ImportError: __cli_name__`)** — when auto-update installs new files on launch, `dysfunc` now exits cleanly right away instead of mixing old in-memory modules with freshly written files on disk.
- **Cleaner startup banner & natural copy** — removed redundant `dysfunc` labels from the title/caption box (caption is now simply **`Organize your digital life`**), removed `"Have a wonderful day!"` from the installer (saved strictly for exiting after a command finishes), and replaced robotic status messages with casual, clear wording.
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
Built-in: **Cohere**, **Gemini**, **Groq**, **OpenRouter** + any OpenAI-compatible **custom provider** via `PROVIDERS.md` (Ollama, LM Studio, vLLM, DeepSeek, Mistral, Together, Fireworks, etc.).
Add multiple keys via `dysfunc settings` or `/keys` — DysFunction rotates automatically when a key hits rate/token limits.

### AI Slash Commands
| Command | Action |
|---|---|
| `/search <query>` | Tavily web search with clean numbered card |
| `/inspect <url>` | Fetch & inspect readable text from a webpage |
| `/tavily` | Set or remove your Tavily API key |
| `/jobs` | View running & recent background shell jobs |
| `/provider` | Switch AI provider or add a custom one |
| `/keys` | Manage API key ring & automatic rotation |
| `/model` | Fetch & pick a live model (newest first) |
| `/think [mode]` | `compact` · `stream` · `expanded` · `off` (or interactive dropdown) |
| `/permissions` | Toggle Open / Read / Write / Admin live mid-chat |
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
