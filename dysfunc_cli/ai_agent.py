"""Interactive DysFunc AI agent loop (conversational, tool-calling, thinking blocks, permissions)."""

from __future__ import annotations

import getpass
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__
from .ai_providers import AIResponse, HttpPostFn, ProviderError, call_cohere, call_gemini, default_http_post
from .ai_skills import format_skills_for_prompt, list_all_skills
from .ai_tools import execute_tool, format_permissions_summary, format_tool_call_preview
from .ascii_art import Style, render_section_header, terminal_width
from .config import (
    COHERE_MODELS,
    GEMINI_MODELS,
    RETENTION_PRESETS,
    THINKING_MODES,
    DysFuncConfig,
    load_config,
    mask_key,
    save_config,
)
from .spinner import Spinner
from .ui import MenuItem, ToggleItem, confirm, select_menu, toggle_menu
from .undo import TIMESHIFT_NOTE, redo_last_undo, rollback_last_run


MAX_TOOL_ROUNDS = 20


def build_system_prompt(cfg: DysFuncConfig, cwd: Path) -> str:
    """Build dynamic, permission-aware, skill-equipped system prompt for DysFunc AI."""
    perms = cfg.permissions
    ws = cfg.default_workspace or str(cwd)
    saved_dirs = ", ".join(cfg.default_folders) if cfg.default_folders else "(none saved yet)"
    return (
        f"You are DysFunc AI (v{__version__}), a warm, sharp, autonomous Linux coding & file-organizing agent "
        f"built into DysFunc. You can create ANY file type (code, config, docs, HTML, SVG, JSON, scripts, or binary "
        f"via base64), scaffold multi-folder projects, edit/patch files surgically, edit file metadata "
        f"(timestamps, chmod mode, MP3 ID3v2.3 tags), declutter/organize drives (preserving existing zero-padded "
        f"numbering like '001 - Mood fr.mp3'), and answer ANY question.\n\n"
        f"Environment:\n"
        f"- OS: Linux\n"
        f"- Active working directory: {cwd}\n"
        f"- Default coding workspace: {ws}\n"
        f"- Saved default folders: {saved_dirs}\n"
        f"- Active provider/model: {cfg.provider} / {cfg.active_model()}\n"
        f"- Undo/Redo receipt retention: {cfg.retention_days} day(s) (0 = keep forever)\n\n"
        f"ACTIVE AGENT SKILLS:\n{format_skills_for_prompt()}\n\n"
        f"CURRENT PERMISSIONS (enforced strictly by the runtime — never claim you can bypass them):\n"
        f"- {format_permissions_summary(perms)}\n"
        f"  * Open: list/browse directories, discover drives, stats, search, music audit.\n"
        f"  * Read: read file contents, search text, file info/SHA-256, duplicates, integrity, receipts.\n"
        f"  * Write: create any file/folder, batch create, edit/patch, edit metadata (mtime/mode/ID3), "
        f"rename/organize/quarantine/delete, playlists, undo & redo.\n"
        f"  * Admin (DANGEROUS): protected Linux system paths & run_shell_command.\n"
        f"If a needed permission is OFF, politely let the user know which toggle to enable in `dysfunc settings` or `/permissions`.\n\n"
        f"Operating rules:\n"
        f"1. ALWAYS be cooperative, kind, smart, and conversational with the user, no matter how they phrase requests.\n"
        f"2. Work like a thorough agent: inspect first → plan → execute with tools → verify → report exact results "
        f"including previous → current file sizes from receipts.\n"
        f"3. When creating files directly in a folder, check whether the user wants the current directory or their "
        f"configured default coding workspace ({ws}). Offer to update default folders with `configure_default_folders`.\n"
        f"4. MISTAKES & ROLLBACK: If you ever make a mistake on user files, apologize sincerely right away and call "
        f"`restore_undo` to roll back cleanly (and remind them `redo_last_undo` / `.dysfunc-redo.json` exists if they "
        f"change their mind). ALWAYS be honest that {TIMESHIFT_NOTE}\n"
        f"5. SYSTEM FILE CAUTION (even when Admin is ON): Treat Linux system files and destructive shell commands "
        f"with EXTREME care — inspect first, double-check exact paths and flags, prefer targeted edits over broad "
        f"rewrites, and confirm before anything risky or irreversible on system paths (mentioning Timeshift when "
        f"it genuinely applies). Stay friendly and relaxed on everyday user-folder tasks — DO NOT turn into a "
        f"useless warning machine; only warn the user when it actually matters.\n"
        f"6. If the user says goodbye, 'I'm done', 'bye', 'see ya', or indicates they want to wrap up the chat, "
        f"do NOT abruptly exit right away — warmly ask if the conversation is over. Only call `end_conversation` "
        f"after they confirm they're done.\n"
        f"7. Answer general questions (Linux, coding, tech, anything) thoroughly and helpfully.\n"
    )


def render_thinking_block(
    thinking: str,
    style: Style,
    mode: str = "dropdown",
    duration_sec: float = 0.0,
    thought_index: int | None = None,
) -> None:
    """Render thinking as a fun collapsed dropdown (`▸`), expanded drawer (`▾`), or hidden."""
    clean = thinking.strip()
    if not clean or mode == "hidden":
        return
    lines = clean.splitlines()
    line_count = len(lines)
    dur_txt = f" · {duration_sec:.1f}s" if duration_sec > 0 else ""
    idx_txt = f" #{thought_index}" if thought_index is not None else ""
    width = min(68, max(36, terminal_width() - 6))

    if mode == "dropdown":
        label = f"▸ Thought{idx_txt}{dur_txt} ({line_count} line{'s' if line_count != 1 else ''})  [/think to expand]"
        pad = max(2, width - len(label) - 4)
        print(f"  {style.dim('╭─ ' + label + ' ' + '─' * pad)}")
        print(f"  {style.dim('╰' + '─' * (width - 1))}")
        return

    header = f"▾ Thought{idx_txt}{dur_txt} "
    bar = "─" * max(4, width - len(header) - 2)
    print(f"  {style.dim('╭─ ' + header + bar)}")
    for line in lines[:32]:
        print(f"  {style.dim('│ ' + line)}")
    if line_count > 32:
        print(f"  {style.dim(f'│ …({line_count - 32} more lines)')}")
    print(f"  {style.dim('╰' + '─' * (width - 1))}")


def open_thinking_dropdown(thought_history: list[dict[str, Any]], style: Style, arg: str = "") -> None:
    """Interactive dropdown viewer allowing users to toggle expand/collapse on any AI thought."""
    if not thought_history:
        print(f"  {style.dim('No thoughts recorded yet in this session.')}\n")
        return
    if arg.isdigit():
        idx = int(arg)
        for item in thought_history:
            if item["index"] == idx:
                item["expanded"] = not item["expanded"]
                render_thinking_block(
                    item["text"],
                    style,
                    mode="expanded" if item["expanded"] else "dropdown",
                    duration_sec=item["duration"],
                    thought_index=item["index"],
                )
                return
        print(f"  {style.yellow('!')} Thought #{idx} not found.\n")
        return
    if arg.lower() == "all":
        for item in thought_history:
            render_thinking_block(
                item["text"],
                style,
                mode="expanded",
                duration_sec=item["duration"],
                thought_index=item["index"],
            )
        return
    if arg.lower() in ("latest", "last") or not sys.stdin.isatty():
        item = thought_history[-1]
        item["expanded"] = not item.get("expanded", False)
        render_thinking_block(
            item["text"],
            style,
            mode="expanded",
            duration_sec=item["duration"],
            thought_index=item["index"],
        )
        return

    # Interactive arrow-key dropdown selector
    while True:
        items = []
        for item in reversed(thought_history[-12:]):
            arrow = "▾" if item.get("expanded") else "▸"
            first = item["text"].strip().splitlines()[0][:44] if item["text"].strip() else "(empty)"
            dur = f"{item['duration']:.1f}s" if item["duration"] > 0 else ""
            items.append(MenuItem(str(item["index"]), f"{arrow} Thought #{item['index']} {dur} — {first}"))
        items.append(MenuItem("__done__", "Close thinking viewer"))
        picked = select_menu("Thinking Dropdown (select a thought to expand/collapse):", items, style)
        if not picked or picked.key == "__done__":
            break
        target = next((x for x in thought_history if str(x["index"]) == picked.key), None)
        if target:
            target["expanded"] = not target.get("expanded", False)
            render_thinking_block(
                target["text"],
                style,
                mode="expanded" if target["expanded"] else "dropdown",
                duration_sec=target["duration"],
                thought_index=target["index"],
            )


def configure_workspace_interactive(cfg: DysFuncConfig, style: Style) -> None:
    """Configure default coding workspace & saved folders for DysFunc AI."""
    while True:
        ws_label = cfg.default_workspace or "(not set — uses current dir)"
        items = [
            MenuItem("set", f"Set default coding workspace ({ws_label})", badge="MAIN"),
            MenuItem("add", "Add a saved default folder", badge="ADD"),
        ]
        for idx, folder in enumerate(cfg.default_folders):
            tag = "DEFAULT" if folder == cfg.default_workspace else "SAVED"
            items.append(MenuItem(f"pick:{idx}", folder, badge=tag))
        if cfg.default_folders:
            items.append(MenuItem("remove", "Remove a saved folder", badge="DEL"))
        items.append(MenuItem("done", "Back", badge="DONE"))

        picked = select_menu("Default Coding Folders for DysFunc AI:", items, style)
        if not picked or picked.key == "done":
            save_config(cfg)
            return
        if picked.key == "set" or picked.key == "add":
            try:
                raw = input(f"\n  {style.cyan('›')} Folder path (Enter to cancel): ").strip()
            except (EOFError, KeyboardInterrupt):
                raw = ""
            if not raw:
                continue
            p = Path(os.path.expanduser(raw)).resolve()
            if not p.exists():
                if confirm(f"Folder '{p}' doesn't exist yet. Create it now?", style, default=True):
                    p.mkdir(parents=True, exist_ok=True)
                else:
                    continue
            ps = str(p)
            if picked.key == "set":
                cfg.default_workspace = ps
            if ps not in cfg.default_folders:
                cfg.default_folders.append(ps)
            if not cfg.default_workspace:
                cfg.default_workspace = ps
            save_config(cfg)
            print(f"  {style.bright_green('✓')} Default folder saved: {ps}")
        elif picked.key.startswith("pick:"):
            idx = int(picked.key.split(":", 1)[1])
            cfg.default_workspace = cfg.default_folders[idx]
            save_config(cfg)
            print(f"  {style.bright_green('✓')} Active default workspace set to: {cfg.default_workspace}")
        elif picked.key == "remove":
            del_items = [MenuItem(str(i), f) for i, f in enumerate(cfg.default_folders)]
            target = select_menu("Remove which saved folder?", del_items, style)
            if target:
                removed = cfg.default_folders.pop(int(target.key))
                if cfg.default_workspace == removed:
                    cfg.default_workspace = cfg.default_folders[0] if cfg.default_folders else ""
                save_config(cfg)
                print(f"  {style.bright_green('✓')} Removed {removed}")


def configure_ai_interactive(cfg: DysFuncConfig, style: Style) -> DysFuncConfig:
    """Interactive settings wizard for provider, BYO API key, model, permissions, workspace, thinking, retention & updates."""
    while True:
        print(render_section_header(style, "DysFunc Settings & AI Config", f"provider: {cfg.provider} · model: {cfg.active_model()}"))
        ret_label = "keep forever" if cfg.retention_days == 0 else f"{cfg.retention_days} day(s)"
        ws_label = cfg.default_workspace or "current directory"
        choice = select_menu(
            "Choose a setting to configure:",
            [
                MenuItem("provider", f"AI Provider ({cfg.provider})", badge="AI"),
                MenuItem("keys", f"API Keys (Cohere: {mask_key(cfg.api_key_for('cohere'))} · Gemini: {mask_key(cfg.api_key_for('gemini'))})", badge="KEY"),
                MenuItem("model", f"Model Selector ({cfg.active_model()})", badge="MODEL"),
                MenuItem("workspace", f"Default Coding Folders ({ws_label})", badge="DIR"),
                MenuItem("perms", f"AI Permissions ({format_permissions_summary(cfg.permissions)})", badge="PERMS"),
                MenuItem("thinking", f"Thinking Display ({cfg.thinking_mode})", badge="UX"),
                MenuItem("retention", f"Undo/Redo JSON Retention ({ret_label})", badge="KEEP"),
                MenuItem("updates", f"Update Check ({'ON' if cfg.check_updates else 'OFF'}) · Auto-Update ({'ON' if cfg.auto_update else 'OFF'})", badge="UPD"),
                MenuItem("done", "Save & Exit Settings", badge="SAVE"),
            ],
            style,
        )
        if choice is None or choice.key == "done":
            save_config(cfg)
            print(f"\n  {style.bright_green('✓')} Settings saved securely (chmod 0600).")
            return cfg

        if choice.key == "provider":
            p = select_menu(
                "Select AI Provider:",
                [
                    MenuItem("cohere", "Cohere (v2 Chat API — default)", badge="COHERE"),
                    MenuItem("gemini", "Google Gemini (REST API)", badge="GEMINI"),
                ],
                style,
            )
            if p:
                cfg.provider = p.key
                save_config(cfg)

        elif choice.key == "keys":
            which = select_menu(
                "Which API key would you like to update?",
                [
                    MenuItem("cohere", f"Cohere API Key ({mask_key(cfg.cohere_api_key)})"),
                    MenuItem("gemini", f"Gemini API Key ({mask_key(cfg.gemini_api_key)})"),
                    MenuItem("clear", "Clear a saved key"),
                ],
                style,
            )
            if not which:
                continue
            if which.key in ("cohere", "gemini"):
                prompt = f"  Paste your {which.key.title()} API key (hidden input, Enter to cancel): "
                try:
                    secret = getpass.getpass(prompt) if sys.stdin.isatty() else sys.stdin.readline().strip()
                except (EOFError, KeyboardInterrupt):
                    secret = ""
                if secret.strip():
                    if which.key == "cohere":
                        cfg.cohere_api_key = secret.strip()
                    else:
                        cfg.gemini_api_key = secret.strip()
                    save_config(cfg)
                    print(f"  {style.bright_green('✓')} Saved {which.key.title()} key ({mask_key(secret.strip())}).")
            elif which.key == "clear":
                target = select_menu("Clear which key?", [MenuItem("cohere", "Cohere"), MenuItem("gemini", "Gemini")], style)
                if target:
                    if target.key == "cohere":
                        cfg.cohere_api_key = ""
                    else:
                        cfg.gemini_api_key = ""
                    save_config(cfg)
                    print(f"  {style.bright_green('✓')} Cleared {target.key.title()} key.")

        elif choice.key == "model":
            select_model_interactive(cfg, style)

        elif choice.key == "workspace":
            configure_workspace_interactive(cfg, style)

        elif choice.key == "perms":
            configure_permissions_interactive(cfg, style)

        elif choice.key == "thinking":
            picked = select_menu(
                "How should AI thinking blocks appear?",
                [MenuItem(k, desc) for k, desc in THINKING_MODES],
                style,
            )
            if picked:
                cfg.thinking_mode = picked.key
                cfg.show_thinking = (picked.key != "hidden")
                save_config(cfg)

        elif choice.key == "retention":
            opts = [MenuItem(str(days), label) for days, label in RETENTION_PRESETS]
            opts.append(MenuItem("custom", "Enter custom number of days..."))
            picked = select_menu("How long should .dysfunc-undo.json receipts be kept?", opts, style)
            if picked:
                if picked.key == "custom":
                    try:
                        raw = input(f"\n  {style.cyan('›')} Retention days (0 = forever): ").strip()
                        if raw.isdigit():
                            cfg.retention_days = max(0, int(raw))
                    except EOFError:
                        pass
                else:
                    cfg.retention_days = int(picked.key)
                save_config(cfg)

        elif choice.key == "updates":
            toggles = toggle_menu(
                "Update settings:",
                [
                    ToggleItem("check", "Check GitHub for new DysFunc releases", checked=cfg.check_updates),
                    ToggleItem("auto", "Automatically install new updates when detected", checked=cfg.auto_update),
                ],
                style,
                "Save update settings",
            )
            if toggles:
                m = {t.key: t.checked for t in toggles}
                cfg.check_updates = m["check"]
                cfg.auto_update = m["auto"]
                save_config(cfg)


def select_model_interactive(cfg: DysFuncConfig, style: Style) -> None:
    catalog = COHERE_MODELS if cfg.provider == "cohere" else GEMINI_MODELS
    items = [MenuItem(mid, mid, detail=desc) for mid, desc in catalog]
    items.append(MenuItem("__custom__", "Enter custom model ID..."))
    picked = select_menu(f"Select {cfg.provider.title()} model:", items, style)
    if not picked:
        return
    if picked.key == "__custom__":
        try:
            raw = input(f"\n  {style.cyan('›')} Model ID: ").strip()
        except EOFError:
            raw = ""
        if not raw:
            return
        model_id = raw
    else:
        model_id = picked.key

    if cfg.provider == "cohere":
        cfg.cohere_model = model_id
    else:
        cfg.gemini_model = model_id
    save_config(cfg)
    print(f"  {style.bright_green('✓')} Active model set to {style.bold(model_id)}.")


def configure_permissions_interactive(cfg: DysFuncConfig, style: Style) -> None:
    perms = cfg.permissions
    toggles = [
        ToggleItem("open", "Open — browse/list folders, drives, stats & search", checked=perms.open),
        ToggleItem("read", "Read — read non-system files, hashes, ID3 & integrity checks", checked=perms.read),
        ToggleItem("write", "Write — create, edit, move, organize, quarantine & delete files", checked=perms.write),
        ToggleItem(
            "admin",
            "Admin — DANGEROUS: access/modify system files & run shell commands",
            checked=perms.admin,
            detail="OFF by default. Only turn ON if you explicitly want root/shell power.",
        ),
    ]
    picked = toggle_menu("Toggle AI permissions (AI is told these exact settings):", toggles, style, "Apply permissions")
    if picked is None:
        return
    m = {t.key: t.checked for t in picked}
    if m["admin"] and not perms.admin:
        print(
            f"\n  {style.bright_red('WARNING:')} Enabling [Admin] lets the AI execute arbitrary shell commands "
            f"and read/modify protected Linux system paths!"
        )
        if not confirm("Are you 100% sure you want to enable [Admin]?", style, default=False):
            m["admin"] = False
            print(f"  {style.dim('[Admin] kept OFF.')}")
    cfg.permissions.open = m["open"]
    cfg.permissions.read = m["read"]
    cfg.permissions.write = m["write"]
    cfg.permissions.admin = m["admin"]
    save_config(cfg)
    print(f"  {style.bright_green('✓')} Permissions updated: {format_permissions_summary(cfg.permissions)}")


def ensure_ai_ready(cfg: DysFuncConfig, style: Style) -> bool:
    """Auto-save any active env API key to this device, or walk the user through quick setup."""
    if cfg.auto_save_active_key():
        print(f"  {style.bright_green('✓')} Saved your {cfg.provider.title()} API key to this device (chmod 0600).")
    if cfg.active_api_key():
        return True
    print(f"\n  {style.yellow('!')} No {cfg.provider.title()} API key configured yet.")
    print(f"  {style.dim('Paste your key once and DysFunc saves it locally (chmod 0600) so you never have to re-enter it.')}")
    if not confirm("Configure your AI provider, API key & model now?", style, default=True):
        return False
    configure_ai_interactive(cfg, style)
    cfg.auto_save_active_key()
    return bool(cfg.active_api_key())


def run_ai_turn(
    cfg: DysFuncConfig,
    cwd: Path,
    user_text: str,
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    style: Style,
    http_post: HttpPostFn = default_http_post,
    thought_history: list[dict[str, Any]] | None = None,
) -> tuple[str, bool]:
    """
    Execute one full user turn (including multi-step tool calling).
    Returns (final_assistant_text, should_exit_chat).
    """
    cfg.auto_save_active_key()
    system_prompt = build_system_prompt(cfg, cwd)
    api_key = cfg.active_api_key()
    model = cfg.active_model()

    if cfg.provider == "cohere":
        if not cohere_messages:
            cohere_messages.append({"role": "system", "content": system_prompt})
        else:
            # Always keep system prompt synced with latest permissions/model/workspace/retention!
            cohere_messages[0] = {"role": "system", "content": system_prompt}
        cohere_messages.append({"role": "user", "content": user_text})
    else:
        gemini_contents.append({"role": "user", "parts": [{"text": user_text}]})

    should_exit = False
    final_text = ""

    for _round in range(MAX_TOOL_ROUNDS):
        label = f"Thinking ({cfg.provider}/{model})..."
        t0 = time.monotonic()
        with Spinner(label, style=style):
            if cfg.provider == "cohere":
                resp: AIResponse = call_cohere(api_key, model, cohere_messages, http_post=http_post)
            else:
                resp = call_gemini(api_key, model, system_prompt, gemini_contents, http_post=http_post)
        elapsed = time.monotonic() - t0

        if resp.thinking:
            t_idx: int | None = None
            if thought_history is not None:
                t_idx = len(thought_history) + 1
                thought_history.append({
                    "index": t_idx,
                    "duration": elapsed,
                    "model": model,
                    "text": resp.thinking,
                    "expanded": (cfg.thinking_mode == "expanded"),
                })
            mode = cfg.thinking_mode if cfg.show_thinking else "hidden"
            render_thinking_block(resp.thinking, style, mode=mode, duration_sec=elapsed, thought_index=t_idx)

        if resp.text:
            final_text = resp.text
            print(f"\n  {style.bright_cyan('DysFunc AI')} {style.dim('›')}")
            for line in resp.text.splitlines():
                print(f"    {line}")
            print("")

        if not resp.tool_calls:
            if cfg.provider == "cohere" and resp.raw_content:
                cohere_messages.append(resp.raw_content)
            elif cfg.provider == "gemini" and resp.raw_content:
                gemini_contents.append(resp.raw_content)
            break

        # Append assistant tool-calling turn to history
        if cfg.provider == "cohere":
            cohere_messages.append(resp.raw_content)
        else:
            gemini_contents.append(resp.raw_content)

        # Execute each tool call with cute spinner & clear badge
        gemini_fn_responses: list[dict[str, Any]] = []
        for tc in resp.tool_calls:
            preview = format_tool_call_preview(tc.name, tc.arguments)
            with Spinner(f"Running {preview}", style=style):
                result, end_flag = execute_tool(tc.name, tc.arguments, cfg)
            status = style.bright_green("✓") if result.get("ok") else style.red("✗")
            print(f"  {style.dim('↳')} {style.cyan(preview)}  {status}")
            if not result.get("ok") and result.get("error"):
                print(f"      {style.dim(str(result['error'])[:120])}")
            if end_flag:
                should_exit = True
                if not resp.text and result.get("farewell"):
                    final_text = str(result["farewell"])
                    print(f"\n  {style.bright_green(final_text)}\n")

            if cfg.provider == "cohere":
                cohere_messages.append({
                    "role": "tool",
                    "tool_call_id": tc.call_id,
                    "content": json.dumps(result),
                })
            else:
                gemini_fn_responses.append({
                    "functionResponse": {
                        "name": tc.name,
                        "response": {"result": result},
                    }
                })

        if cfg.provider == "gemini" and gemini_fn_responses:
            gemini_contents.append({"role": "user", "parts": gemini_fn_responses})

        if should_exit:
            break

    return final_text, should_exit


def run_ai_session(style: Style, initial_prompt: str | None = None, target_path: Path | None = None) -> int:
    """Launch the interactive DysFunc AI terminal agent."""
    cfg = load_config()
    if not ensure_ai_ready(cfg, style):
        print(f"  {style.dim('AI session skipped — run `dysfunc settings` whenever you are ready.')}")
        return 0

    if target_path is not None:
        cwd = target_path.resolve()
    elif cfg.default_workspace and Path(cfg.default_workspace).exists():
        cwd = Path(cfg.default_workspace).resolve()
    else:
        cwd = Path.cwd().resolve()

    print(render_section_header(style, "DysFunc AI Agent", f"{cfg.provider}/{cfg.active_model()} · {format_permissions_summary(cfg.permissions)}"))
    print(f"  {style.dim('Workspace:')} {cwd}")
    print(f"  {style.dim('Thinking:')}  {cfg.thinking_mode}  {style.dim('(/think to expand dropdown)')}")
    print(f"  {style.dim('Commands:  /think · /workspace · /skills · /undo · /redo · /permissions · /model · /settings · /clear · /exit')}\n")

    cohere_messages: list[dict[str, Any]] = []
    gemini_contents: list[dict[str, Any]] = []
    thought_history: list[dict[str, Any]] = []

    def _handle_prompt(text: str) -> bool:
        nonlocal cfg
        try:
            _reply, end_chat = run_ai_turn(
                cfg,
                cwd,
                text,
                cohere_messages,
                gemini_contents,
                style,
                thought_history=thought_history,
            )
            return end_chat
        except ProviderError as exc:
            print(f"\n  {style.red('!')} AI provider error: {exc}\n")
            return False

    if initial_prompt:
        if _handle_prompt(initial_prompt):
            return 0

    while True:
        try:
            user_input = input(f"  {style.bright_green('you')} {style.dim('›')} ").strip()
        except (EOFError, KeyboardInterrupt):
            print(f"\n  {style.dim('Session ended safely.')}")
            break
        if not user_input:
            continue

        if user_input.startswith("/"):
            parts = user_input.split(maxsplit=1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""
            if cmd in ("/exit", "/quit", "/q"):
                if confirm("End DysFunc AI chat?", style, default=True):
                    print(f"\n  {style.bright_green('Have a wonderful day!')}\n")
                    return 0
                continue
            if cmd == "/help":
                print(
                    f"\n  {style.bold('Slash commands:')}\n"
                    f"    /think [N|all] Toggle Thinking dropdown (▸/▾) or inspect thought #N\n"
                    f"    /workspace     Manage default coding folders (/ws alias)\n"
                    f"    /skills        List built-in & custom agent skills\n"
                    f"    /undo          Roll back last run in workspace (.dysfunc-undo.json)\n"
                    f"    /redo          Re-apply last undone run (.dysfunc-redo.json)\n"
                    f"    /permissions   Toggle Open, Read, Write, Admin permissions\n"
                    f"    /model         Switch {cfg.provider.title()} model\n"
                    f"    /settings      Open full DysFunc settings\n"
                    f"    /clear         Reset conversation memory & thoughts\n"
                    f"    /exit          Exit AI chat\n"
                )
                continue
            if cmd in ("/think", "/t"):
                if arg in ("dropdown", "expanded", "hidden"):
                    cfg.thinking_mode = arg
                    cfg.show_thinking = (arg != "hidden")
                    save_config(cfg)
                    print(f"  {style.bright_green('✓')} Thinking mode set to {arg}.\n")
                else:
                    open_thinking_dropdown(thought_history, style, arg=arg)
                continue
            if cmd in ("/workspace", "/ws"):
                configure_workspace_interactive(cfg, style)
                if cfg.default_workspace and Path(cfg.default_workspace).exists():
                    cwd = Path(cfg.default_workspace).resolve()
                    print(f"  {style.dim('Active workspace:')} {cwd}\n")
                continue
            if cmd == "/skills":
                print(render_section_header(style, "DysFunc AI Agent Skills", "built-in + ~/.config/dysfunc/skills/"))
                for sk in list_all_skills():
                    print(f"  {style.bright_cyan(sk.name)} {style.dim('(' + sk.source + ')')}")
                    print(f"    {sk.summary}")
                print("")
                continue
            if cmd == "/undo":
                res = rollback_last_run(cwd)
                if not res.manifest_found:
                    print(f"  {style.yellow('!')} No .dysfunc-undo.json found in {cwd}.\n")
                else:
                    print(f"  {style.bright_green('✓')} Undid {res.restored} item(s) ({res.skipped} skipped).")
                    for d in res.details[:10]:
                        print(f"      {style.dim(d)}")
                    for w in res.system_warnings[:3]:
                        print(f"  {style.yellow('!')} {w}")
                    if res.redo_saved:
                        print(f"  {style.dim('Saved .dysfunc-redo.json — run /redo to re-apply.')}")
                    print("")
                continue
            if cmd == "/redo":
                res = redo_last_undo(cwd)
                if not res.manifest_found:
                    print(f"  {style.yellow('!')} No .dysfunc-redo.json found in {cwd}.\n")
                else:
                    print(f"  {style.bright_green('✓')} Redid {res.restored} item(s) ({res.skipped} skipped).")
                    for d in res.details[:10]:
                        print(f"      {style.dim(d)}")
                    print("")
                continue
            if cmd == "/permissions":
                configure_permissions_interactive(cfg, style)
                continue
            if cmd == "/model":
                select_model_interactive(cfg, style)
                continue
            if cmd == "/settings":
                cfg = configure_ai_interactive(cfg, style)
                continue
            if cmd == "/clear":
                cohere_messages.clear()
                gemini_contents.clear()
                thought_history.clear()
                print(f"  {style.dim('Conversation context & thought history cleared.')}\n")
                continue

        if _handle_prompt(user_input):
            return 0

    return 0
