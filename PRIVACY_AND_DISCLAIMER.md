# DysFunction — Privacy Policy, Open-Source Notice & Responsibility Disclaimer

**Effective Date:** December 20, 2026  
**Project:** DysFunction (CLI command: `dysfunc`)  
**Maintainer:** SimplStudios  
**Repository:** `https://github.com/SimplStudios/DysFunc`  
**Version Covered:** v3.5.7 and later  

> **Plain-English Notice (Not a Restrictive Terms of Service):**  
> DysFunction is free, open-source software licensed under the **MIT License**. This document **does not restrict your right to download, read, modify, fork, share, or use DysFunction** in any way allowed by the MIT License. Instead, it explains transparently **how your privacy is handled**, **what SimplStudios does and does not control**, **what third-party AI and network services do**, and **why responsibility for actions taken on your device stays with you**.

---

## 1. Summary at a Glance

| Question | Answer |
| --- | --- |
| Does DysFunction contain malware, spyware, or trackers? | **No.** The published source code is zero-dependency Python 3 standard library and tested by SimplStudios developers. You can read and test every single line yourself. |
| Does SimplStudios collect your files, prompts, or API keys? | **No.** SimplStudios operates no analytics server, telemetry pipeline, account system, or cloud storage for DysFunction. |
| Does SimplStudios control AI model responses or mistakes? | **No.** AI providers (Cohere, Google Gemini, Groq, OpenRouter, or custom endpoints) are independent third parties outside SimplStudios' control. |
| What does SimplStudios actually maintain? | Only the **open-source code, interactive interface, and usability** of DysFunction as published in the official repository. |
| Who is responsible for what happens on your device? | **You.** Your operating system, files, drives, credentials, backups, shell commands, Admin toggles, and downloads are solely under your control. |

---

## 2. Software Integrity, Open-Source Transparency & Zero Malware

1. **No Malware or Hidden Payloads:** Official releases of DysFunction published by SimplStudios contain **no malware, ransomware, trojans, keyloggers, cryptominers, adware, spyware, telemetry beacons, or hidden backdoors**.
2. **Developer Testing:** Releases are reviewed and tested by SimplStudios developers, including automated unit test suites covering core file handling, safety guards, undo/redo receipts, and installers.
3. **Inspect It Yourself:** Because DysFunction is written in plain, readable **Python 3 standard library** code with **zero third-party `pip` runtime dependencies**, you do not have to take anyone's word for it. You are explicitly encouraged to inspect every file inside `dysfunc_cli/`, review `install.sh` / `install.ps1` before running them, run the test suite locally, or execute commands with `--dry-run` first.
4. **Unofficial Copies & Modifications:** SimplStudios can only speak for unmodified releases published from the official repository (`https://github.com/SimplStudios/DysFunc`). Once anyone forks, modifies, repacks, or redistributes the code — or downloads a copy from an unofficial third-party site — SimplStudios cannot verify its safety, behavior, or integrity.

---

## 3. Privacy Policy — Local-First Data Handling

DysFunction is designed to be **local-first**. By default, **zero personal data is transmitted to SimplStudios**.

### 3.1 Data Stored Locally on Your Device
Depending on how you configure DysFunction, the following files may be created strictly on your own computer:

- **Configuration (`config.json`)** — Stores your chosen AI provider, active model name, permissions (`Open`, `Read`, `Write`, `Admin`), thinking mode, retention setting, update-check preference, saved default folders, and any API keys you enter or authorize from environment variables. On Linux and macOS, DysFunction sets owner-only file permissions (`chmod 0600`) when writing this file. On Windows, it is stored inside your user profile directory (`%APPDATA%\dysfunc`).
- **AI Memory & Preferences (`MEMORY.md`, `PREFERENCES.md`)** — Plain Markdown notes stored locally in your DysFunction config directory (and optionally inside `<workspace>/.dysfunc/MEMORY.md`). You can view, edit, or delete them at any time.
- **Custom Provider Definitions (`PROVIDERS.md`)** — Plain Markdown entries pointing to any OpenAI-compatible server you configure (such as Ollama, LM Studio, or another API host).
- **Live Model Cache (`models_cache.json`)** — A local cache of model names fetched from providers so the selector still works offline.
- **Undo / Redo Receipts & Quarantine (`.dysfunc-undo.json`, `.dysfunc-redo.json`, `.dysfunc-history/`, `.dysfunc_trash/`)** — Created inside folders you organize so actions on regular user files can be reviewed or rolled back locally.
- **Reports & Saved Command Outputs (`dysfunc-data/`)** — Human-readable audit summaries (`dysfunc-report.txt`) and any terminal output logs you choose to save.

### 3.2 What SimplStudios Does NOT Collect
SimplStudios does **not** collect, receive, store, sell, rent, or analyze:
- Your name, email address, IP address, or account credentials (there is no DysFunction account).
- Your filenames, directory structures, photos, music, documents, or backups.
- Your chat messages, AI prompts, thinking traces, or tool outputs.
- Your API keys, passwords, or environment variables.
- Usage telemetry, crash dumps, or advertising identifiers.

### 3.3 Deleting Your Local Data
You remain in full control of your local files. You may delete your configuration folder (`~/.config/dysfunc`, `~/Library/Application Support/dysfunc`, or `%APPDATA%\dysfunc`), any `dysfunc-data/` folders, `.dysfunc-undo.json` / `.dysfunc-redo.json`, `.dysfunc_trash/`, or uninstall DysFunction at any time using `uninstall.sh` or `install.ps1 -Uninstall`.

---

## 4. Network Requests & Third-Party Services

When you use certain optional features, **your computer** connects directly to the relevant third-party service — **never through a SimplStudios proxy server**. Each third-party service operates under its own terms of service and privacy policy:

1. **AI Providers (Cohere, Google Gemini, Groq, OpenRouter, or Custom Providers):** When you start an AI chat or fetch live models, DysFunction sends your prompt, active conversation context (including tool results and local `MEMORY.md`/`PREFERENCES.md` snippets when enabled), and your API key directly to the provider endpoint you selected. Review your chosen provider's privacy policy before sending sensitive information.
2. **Tavily Web Search (`search_tool`, `/search`, `/inspect`):** If you configure a Tavily API key, search queries (and URLs passed to Tavily extraction) are sent directly to `https://api.tavily.com`.
3. **Direct Site Inspection (`inspect_site`, `/inspect`):** When no Tavily key is present (or as a fallback), DysFunction performs a direct HTTP/HTTPS GET request from your device to the URL requested.
4. **GitHub Update Check (`dysfunc update` & optional startup check):** By default, DysFunction periodically checks `raw.githubusercontent.com/SimplStudios/DysFunc` to see if a newer version exists. You can disable automatic checks in `dysfunc settings` or by setting `DYSFUNC_NO_UPDATE_CHECK=1`. Standard HTTP metadata (such as your IP address and `User-Agent: DysFunction/<version>`) is visible to GitHub under GitHub's privacy policy.
5. **External Tools & Commands:** If you choose to invoke external binaries or commands installed on your device through shell execution (when Admin mode is enabled), DysFunction runs those commands directly on your machine and does not host or proxy their traffic.

---

## 5. AI Behavior, Autonomous Actions & Third-Party Control Disclaimer

**Please read this section carefully before using Automatic (AI) Mode.**

1. **No Control Over AI Models:** SimplStudios does **not** build, train, host, supervise, censor, or control the underlying artificial intelligence models accessed through Cohere, Google Gemini, Groq, OpenRouter, or custom providers. Any text, explanation, code, suggestion, hallucination, factual error, security oversight, or tool call generated by an AI model originates solely from that third-party model and your inputs.
2. **AI Can Make Mistakes:** Language models can misunderstand instructions, invent paths or flags, propose destructive commands, misclassify files, or return inaccurate information. Always review previews, use `--dry-run` when uncertain, and inspect proposed actions carefully — especially before granting elevated or `Admin` permissions.
3. **No Liability for AI Outputs:** SimplStudios is not responsible or liable for decisions made, content generated, code written, files moved/deleted, or commands proposed or executed based on AI model output.
4. **Prompt & Context Responsibility:** You control which folders, text, and files the AI can see through DysFunction's permission toggles (`Open`, `Read`, `Write`, `Admin`). Do not share secrets, private keys, or regulated data with a third-party AI provider unless you trust that provider's terms and security practices.

---

## 6. Scope of Control & Your Device Responsibility

**SimplStudios only has control over DysFunction's interactive design, usability, and published open-source code — not your machine.**

By using DysFunction, you acknowledge and understand that SimplStudios has **zero control over**:
- Your hardware, storage drives (SSD, HDD, USB, SD, MP3 players, MTP devices), power stability, or filesystem health.
- Your operating system (Linux, macOS, Windows), updates, permissions, drivers, antivirus software, or backup configuration.
- What directories you choose to target, what files you choose to rename/move/quarantine/delete, or whether you enable **Admin** mode.
- Any terminal or shell command executed through `run_shell_command`, `sudo`, Administrator PowerShell, or external binaries installed on your machine.
- Your API keys, passwords (including `sudo` passwords entered into your terminal), local account security, or network environment.
- Whether you comply with applicable local laws, workplace policies, software licenses, and website/platform terms of service.

### Elevated / Admin Mode & Backups
- **Admin** mode is **OFF by default** for safety. Turning it on grants the AI access to protected operating-system paths, Trash/Recycle Bin inspection, and arbitrary shell commands.
- DysFunction's local `.dysfunc-undo.json` / `.dysfunc-redo.json` receipts **cannot** undo permanent deletions, arbitrary shell side effects, external downloads, or modifications to operating-system files.
- Always maintain independent system backups before modifying important drives or system paths:
  - **Linux:** Timeshift (or Btrfs/ZFS snapshots)
  - **macOS:** Time Machine (or APFS local snapshots)
  - **Windows:** File History / System Restore

---

## 7. Security & API Key Handling

- API keys saved via DysFunction stay exclusively on your device (never transmitted to SimplStudios) and are written atomically with owner-only POSIX permissions (`0600`) on Linux and macOS.
- When DysFunction runs an interactive `sudo` prompt inside a POSIX PTY, it passes your keystrokes directly to the terminal prompt and redacts the password from the output captured for the AI.
- Even with these safeguards, **no local file is immune if your device itself is compromised** by malware, shared user accounts, or stolen backups. Protect your user account, consider rotating API keys periodically, and revoke any key immediately if you suspect exposure.

---

## 8. No Warranty ("AS IS")

Consistent with the **MIT License**, DysFunction is provided **"AS IS"**, **without warranty of any kind**, express or implied, including but not limited to warranties of merchantability, fitness for a particular purpose, accuracy, reliability, uninterrupted availability, compatibility with your specific hardware or operating system, or non-infringement.

You assume the entire risk regarding the quality, performance, and outcomes of using DysFunction on your device.

---

## 9. Limitation of Liability

To the maximum extent permitted by applicable law, **SimplStudios**, its developers, maintainers, and contributors **shall not be liable** for any direct, indirect, incidental, special, exemplary, consequential, or punitive damages — including, without limitation:
- Loss, corruption, overwriting, misplacement, or unintended deletion of files, folders, media, metadata, or drives.
- System instability, boot failures, or broken OS configurations (especially when using Admin mode, `sudo`, Administrator privileges, or shell commands).
- Costs, charges, rate limits, overages, or account suspensions incurred with third-party AI providers or API services.
- Exposure of API keys, prompts, or local data caused by device compromise, misconfiguration, or third-party service breaches.
- Legal claims arising from third-party content accessed, downloaded, or processed by you (including via web search, site inspection, or shell commands).
- Reliance on inaccurate, incomplete, or harmful outputs produced by third-party AI models.

---

## 10. Third-Party Content & External Tools

When using web search, site inspection, or any external tool on your device, **you** are solely responsible for ensuring you have the legal right to access, store, or process the content you request and for complying with copyright law and the applicable platform's terms.

---

## 11. Updates to This Document

Because DysFunction is actively developed open-source software, SimplStudios may update this Privacy Policy, Open-Source Notice & Responsibility Disclaimer alongside new releases. Changes will be published in the official repository and reflected in `CHANGELOG.md`.

---

## 12. Contact, Issues & Security Reports

- **Source Code & Bug Reports:** `https://github.com/SimplStudios/DysFunc`
- **Transparency:** Found a bug, unexpected behavior, or security issue? Please report it responsibly via the repository's Issues / Security tab so it can be investigated and fixed openly for everyone.

---

*Thank you for trusting open-source software built for simplicity and clarity — and please keep good backups!*  
**© SimplStudios · DysFunction (`dysfunc`) · Released under the MIT License**
