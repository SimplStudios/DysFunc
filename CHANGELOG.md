# Changelog — DysFunction (by SimplStudios)

All notable changes to **DysFunction** (CLI command: `dysfunc`) — a free, open-source file organizer and alternative to Claude Code / Claude Cowork.

> **Versioning:** `MAJOR.MID.SMALL` — first digit for big updates, middle digit for mid updates, last digit for small updates.

---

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
