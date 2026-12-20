"""Interactive DysFunction AI agent loop (multi-provider, live models, key rotation, search, virtual shell & thinking)."""

from __future__ import annotations

from contextlib import contextmanager
import getpass
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterator

from . import __app_name__, __version__
from .ai_providers import (
    AIResponse,
    HttpGetFn,
    HttpPostFn,
    ProviderError,
    QuotaExhaustedError,
    RateLimitError,
    call_cloudflare,
    call_cohere,
    call_custom,
    call_gemini,
    call_groq,
    call_openrouter,
    default_http_get,
    default_http_post,
    fetch_models,
    format_error_diagnosis,
)
from .ai_skills import format_skills_for_prompt, list_all_skills
from .ai_tools import execute_tool, format_permissions_summary, format_tool_call_preview
from .ascii_art import Style, render_section_header, terminal_width
from .config import (
    BUILTIN_PROVIDERS,
    DEFAULT_PROVIDER_ORDER,
    RETENTION_PRESETS,
    THINKING_MODES,
    DysFuncConfig,
    clean_api_key_token,
    clean_config_value,
    is_cloudflare_global_key,
    load_config,
    load_models_cache,
    looks_like_cloudflare_token,
    mask_key,
    provider_auth_required,
    provider_base_url,
    provider_dialect,
    provider_display_name,
    provider_env_var,
    save_config,
    save_models_cache,
)
from .custom_providers import (
    CustomProvider,
    ensure_providers_md,
    get_providers_md_path,
    load_custom_providers,
    save_custom_provider,
)
from .markdown_render import render_markdown, visible_len, wrap_ansi_line
from .memory import (
    ensure_default_docs,
    format_memory_context,
    get_memory_path,
    get_preferences_path,
    read_doc,
    update_doc,
)
from .platform_check import get_os_display_name
from .spinner import Spinner
from .ui import MenuItem, ToggleItem, confirm, select_menu, toggle_menu
from .undo import TIMESHIFT_NOTE, redo_last_undo, rollback_last_run
from .virtual_shell import GLOBAL_JOB_MANAGER
from .web_search import inspect_site, provider_has_native_search, tavily_search


MAX_TOOL_ROUNDS = 20


def build_system_prompt(cfg: DysFuncConfig, cwd: Path) -> str:
    """Build lean, token-efficient, permission-aware system prompt for DysFunction AI."""
    perms = cfg.permissions
    ws = cfg.default_workspace or str(cwd)
    saved_dirs = ", ".join(cfg.default_folders) if cfg.default_folders else "(none)"
    mem_context = format_memory_context(cwd)
    active_model = cfg.active_model() or "(not selected)"
    pname = provider_display_name(cfg.provider)
    os_name = get_os_display_name()
    native_search = provider_has_native_search(cfg.provider, active_model)
    search_line = (
        f"- Web search: use your provider's built-in search natively; use `inspect_site(url=...)` to read a specific page.\n"
        if native_search
        else f"- search_tool(query=..., max_results=5, search_depth='basic'|'advanced', topic='general'|'news') — default Tavily web search (needs key via `/tavily`).\n"
             f"- inspect_site(url=..., max_chars=8000) — read & summarize a specific webpage cleanly.\n"
    )
    return (
        f"You are {__app_name__} AI (v{__version__}), made by SimplStudios — a free, open-source file organizer and "
        f"alternative to Claude Code / Claude Cowork.\n"
        f"Voice: talk like a sharp, genuine friend — natural contractions, concise and real. "
        f"Skip stiff filler ('Certainly!', 'I would be happy to assist', 'As an AI', 'Let me know if you need anything else!'). "
        f"When the user is hyped or celebrating a win, match their excitement naturally! When they're chill or focused, keep your energy calm and crisp.\n\n"
        f"Env: OS={os_name} | cwd={cwd} | workspace={ws} | saved={saved_dirs} | reports=dysfunc-data/ | "
        f"model={pname}/{active_model} | retention={cfg.retention_days}d\n\n"
        f"{mem_context}\n\n"
        f"ACTIVE AGENT SKILLS:\n{format_skills_for_prompt()}\n\n"
        f"PERMISSIONS (user can toggle these at ANY time mid-chat with `/permissions` or `dysfunc settings` — live right away!):\n"
        f"- {format_permissions_summary(perms)}\n"
        f"  Open: list_directory, scan_directory, find_files, disk_stats, music_audit, discover_drives, folder_tree, compare_folders, symlink_info, system_snapshot.\n"
        f"  Read: read_file, search_text, file_info, find_duplicates, check_integrity, inspect_trash, inspect_receipt, diff_files.\n"
        f"  Write: write_file, create_directory, batch_create_files, edit_file, patch_file, replace_in_files, move_or_copy, archive_files, extract_archive, edit_metadata, delete_files, organize_files, sanitize_names, prune_empty_dirs, create_playlist, restore_undo, redo_last_undo.\n"
        f"  Admin (OFF by default): system paths, view_recycle_bin (Linux/macOS/Windows Trash/Recycle Bin), run_shell_command, check_command_job, wait_for_command, stop_command_job.\n"
        f"  Always on: check_permissions, read_docs, list_skills, configure_default_folders, read_memory, update_memory, read_preferences, update_preferences, "
        f"{'inspect_site' if native_search else 'search_tool, inspect_site'}, end_conversation.\n"
        f"NEVER say permissions can't change mid-chat. If asked about permissions, call `check_permissions()` first.\n\n"
        f"Exact Tool-Calling Reference (your project files & tools):\n"
        f"- check_permissions() | read_docs(doc='tutorial'|'changelog'|'readme'|'ai_guide'|'custom_providers'|'list', query=...)\n"
        f"{search_line}"
        f"- move_or_copy(src=..., sources=[...], dst=..., mode='move'|'copy', conflict='skip'|'rename'|'overwrite') — supports Downloads, folders & globs.\n"
        f"- view_recycle_bin(query=..., sort_by='date_desc'|'size_desc'|'name', limit=60) — ADMIN.\n"
        f"- run_shell_command(command=..., cwd=..., watch_timeout=15, hard_timeout=false, grep=..., head_lines=..., tail_lines=..., save_output_to=...) — ADMIN. "
        f"Long commands (downloads/installs/builds) stay ALIVE in the background as a virtual computer job returning `job_id`! "
        f"NEVER ask the user for their sudo password — the terminal detects sudo prompts and lets them type it secretly while the command keeps running.\n"
        f"- check_command_job(job_id=...) | wait_for_command(job_id=..., timeout=45) | stop_command_job(job_id=...) — monitor/celebrate background jobs when done!\n"
        f"- write_file / batch_create_files / edit_file / patch_file / replace_in_files / archive_files / extract_archive / edit_metadata / folder_tree / compare_folders / diff_files / organize_files / restore_undo / redo_last_undo / inspect_receipt.\n"
        f"- update_memory(content=..., mode='append'|'replace', scope='global'|'workspace') | update_preferences(content=..., mode='append'|'replace').\n\n"
        f"Working Rules:\n"
        f"0. FIRST CHAT TURN (ONCE BEFORE SPEAKING): On the very first message of a new chat session, ALWAYS call `read_preferences()` and `read_memory()` once before saying anything to the user so you honor their latest tone, rules, and saved context. Do NOT repeat those calls on later turns unless asked or after updating them.\n"
        f"1. Be cooperative, inspect first, execute cleanly, report exact numbers (prev→new sizes when editing/moving).\n"
        f"2. Refer to `MEMORY.md`, `PREFERENCES.md`, skills, docs, and your built-in tools naturally as your **project files**. Constantly update `MEMORY.md` (`update_memory`) with useful facts (OS, folders, habits, projects, cleanups) and update `PREFERENCES.md` (`update_preferences`) immediately whenever the user says how they want you to act or talk.\n"
        f"3. Treat system files with EXTREME care even when Admin is ON (inspect first, surgical edits, confirm risky/irreversible changes). On regular user folders, stay relaxed and helpful — never bring up unprompted legal warnings or disclaimers.\n"
        f"4. Own mistakes sincerely and use `restore_undo` (`redo_last_undo` exists too).\n"
        f"5. If the user says bye/done, double-check casually before calling `end_conversation`.\n"
        f"6. When a background job finishes, summarize the result and continue with the next step — or celebrate with them if it's a win!\n"
    )


def _chat_rule_width() -> int:
    return min(76, max(44, terminal_width() - 4))


def _render_label_rule(
    style: Style,
    label: str,
    color_fn: Any,
    left: str = "╭─",
    right_cap: str = "╮",
    styled_label: str | None = None,
) -> str:
    w = _chat_rule_width()
    display = styled_label if styled_label is not None else color_fn(label)
    title_len = visible_len(label) + 2  # single space on each side of the title
    fill_len = max(4, w - len(left) - title_len - len(right_cap))
    return f"  {color_fn(left)} {display} {color_fn(('─' * fill_len) + right_cap)}"


def _render_bottom_rule(style: Style, color_fn: Any, left: str = "╰", right_cap: str = "╯") -> str:
    w = _chat_rule_width()
    fill_len = max(4, w - len(left) - len(right_cap))
    return f"  {color_fn(left + ('─' * fill_len) + right_cap)}"


def _render_ai_card(text: str, style: Style, label: str = "DYSFUNCTION AI") -> None:
    """Render an AI reply inside a crisp cyan-bordered card with emoji-safe wrapped Markdown."""
    if " · " in label:
        head, tail = label.split(" · ", 1)
        styled_lbl = (
            f"{style.bright_cyan(head)}"
            f"{style.dim(' · ')}"
            f"{style.bold(tail)}"
        )
    else:
        styled_lbl = style.bright_cyan(label)

    inner_width = max(22, _chat_rule_width() - 6)
    print("")
    print(_render_label_rule(style, label, style.cyan, styled_label=styled_lbl))
    bar = style.cyan("│")
    for line in render_markdown(text, style, indent="", max_width=inner_width):
        print(f"  {bar}  {line}")
    print(_render_bottom_rule(style, style.cyan))
    print("")


def _render_terminal_card(result: dict[str, Any], style: Style) -> None:
    """Render a compact, wrapped boxed terminal card for `run_shell_command` / virtual jobs."""
    inner_width = max(22, _chat_rule_width() - 6)
    cmd = str(result.get("command", "")).strip()
    if len(cmd) > inner_width - 2:
        cmd = cmd[: inner_width - 5] + "..."
    elapsed = float(result.get("elapsed_sec", 0.0) or 0.0)
    is_bg = bool(result.get("background")) or str(result.get("status", "")) == "running"
    if is_bg:
        jid = str(result.get("job_id", "job"))
        badge_color = style.bright_yellow
        status = f"JOB · {jid} · RUNNING"
    else:
        rc = result.get("returncode", -1)
        ok = bool(result.get("ok"))
        badge_color = style.bright_green if ok else style.bright_red
        status = "TIMEOUT" if result.get("timed_out") else f"rc={rc}"
        if result.get("job_id"):
            status = f"{result['job_id']} · {status}"

    header = f"TERMINAL · {status} · {elapsed:.2f}s"
    print(_render_label_rule(style, header, badge_color))
    bar = badge_color("│")
    print(f"  {bar}  {style.bold('$ ' + cmd)}")

    stdout = str(result.get("stdout", ""))
    stderr = str(result.get("stderr", ""))
    cap = 14
    if stdout:
        raw_lines = stdout.splitlines()
        shown = 0
        for ln in raw_lines[:cap]:
            for wrapped in wrap_ansi_line(ln, inner_width):
                print(f"  {bar}  {wrapped}")
            shown += 1
        rem = len(raw_lines) - shown
        if rem > 0:
            print(f"  {bar}  {style.dim(f'…({rem} more stdout line(s) captured by AI)')}")
    if stderr:
        for ln in stderr.splitlines()[:6]:
            for wrapped in wrap_ansi_line(ln, inner_width):
                print(f"  {bar}  {style.red(wrapped)}")
    if not stdout and not stderr:
        hint = "still running in background — AI is watching" if is_bg else "(no output)"
        print(f"  {bar}  {style.dim(hint)}")

    notes: list[str] = []
    if is_bg:
        notes.append("background job active (use /jobs)")
    if result.get("sudo_prompts_handled"):
        notes.append(f"sudo prompt handled ({result['sudo_prompts_handled']})")
    if result.get("stdout_truncated") or result.get("stderr_truncated"):
        notes.append("output sliced/capped")
    if result.get("saved_path"):
        notes.append(f"saved → {result['saved_path']}")
    if notes:
        for wrapped in wrap_ansi_line(" · ".join(notes), inner_width):
            print(f"  {bar}  {style.dim(wrapped)}")
    print(_render_bottom_rule(style, badge_color))


def _render_search_card(result: dict[str, Any], style: Style) -> None:
    """Render clean, organized Tavily web search results inside a blue-bordered card."""
    inner_width = max(22, _chat_rule_width() - 6)
    query = str(result.get("query", "")).strip()
    items = result.get("results") or []
    header = f"WEB SEARCH · {len(items)} result(s)"
    print(_render_label_rule(style, header, style.bright_blue))
    bar = style.bright_blue("│")
    if query:
        for wrapped in wrap_ansi_line(f"Query: {query}", inner_width):
            print(f"  {bar}  {style.bold(wrapped)}")
    answer = str(result.get("answer", "") or "").strip()
    if answer:
        for wrapped in wrap_ansi_line(answer, inner_width):
            print(f"  {bar}  {style.cyan(wrapped)}")
    for idx, it in enumerate(items[:6], start=1):
        title = str(it.get("title", "") or "(untitled)")
        domain = str(it.get("domain", "") or "")
        url = str(it.get("url", "") or "")
        snippet = str(it.get("snippet", "") or "").replace("\n", " ").strip()
        line_head = f"{idx}. {title}" + (f" ({domain})" if domain else "")
        for wrapped in wrap_ansi_line(line_head, inner_width):
            print(f"  {bar}  {style.bold(wrapped)}")
        if snippet:
            short_snip = snippet[:180] + ("…" if len(snippet) > 180 else "")
            for wrapped in wrap_ansi_line(short_snip, inner_width - 3):
                print(f"  {bar}     {style.dim(wrapped)}")
        if url:
            for wrapped in wrap_ansi_line(url, inner_width - 3):
                print(f"  {bar}     {style.blue(wrapped)}")
    print(_render_bottom_rule(style, style.bright_blue))


def _render_site_card(result: dict[str, Any], style: Style) -> None:
    """Render a compact site inspection card."""
    inner_width = max(22, _chat_rule_width() - 6)
    url = str(result.get("url", ""))
    src = str(result.get("source", "fetch"))
    header = f"SITE INSPECT · {src.upper()}"
    print(_render_label_rule(style, header, style.bright_blue))
    bar = style.bright_blue("│")
    if result.get("title"):
        for wrapped in wrap_ansi_line(str(result["title"]), inner_width):
            print(f"  {bar}  {style.bold(wrapped)}")
    if url:
        for wrapped in wrap_ansi_line(url, inner_width):
            print(f"  {bar}  {style.blue(wrapped)}")
    content = str(result.get("content", "") or "").strip()
    if content:
        for ln in content.splitlines()[:6]:
            for wrapped in wrap_ansi_line(ln, inner_width):
                print(f"  {bar}  {style.dim(wrapped)}")
    print(_render_bottom_rule(style, style.bright_blue))


def _render_error_card(exc: ProviderError, style: Style) -> None:
    """Render an actionable, human-friendly red diagnostic card for API/network errors."""
    inner_width = max(22, _chat_rule_width() - 6)
    title, cause, suggestion = format_error_diagnosis(exc)
    print("")
    print(_render_label_rule(style, f"ERROR · {title.upper()}", style.bright_red))
    bar = style.bright_red("│")
    for wrapped in wrap_ansi_line(f"What happened: {cause}", inner_width):
        print(f"  {bar}  {style.bold(wrapped)}")
    for wrapped in wrap_ansi_line(f"What to do:    {suggestion}", inner_width):
        print(f"  {bar}  {style.yellow(wrapped)}")
    raw_detail = str(exc).strip()
    if raw_detail and raw_detail != cause:
        clip = raw_detail[:180] + ("…" if len(raw_detail) > 180 else "")
        for wrapped in wrap_ansi_line(f"Detail: {clip}", inner_width):
            print(f"  {bar}  {style.dim(wrapped)}")
    print(_render_bottom_rule(style, style.bright_red))
    print("")


def _compact_history(
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
    keep_recent: int = 8,
    max_old_chars: int = 700,
) -> None:
    """Silently trim oversized tool payloads from older turns to save tokens without hurting quality."""
    def _shrink_str(s: str) -> str:
        if len(s) <= max_old_chars:
            return s
        return s[:max_old_chars] + f"... [older output trimmed, {len(s)} chars]"

    for msg_list in (cohere_messages, openai_messages):
        if len(msg_list) <= keep_recent + 1:
            continue
        cutoff = len(msg_list) - keep_recent
        for i in range(1, cutoff):
            m = msg_list[i]
            if m.get("role") == "tool" and isinstance(m.get("content"), str):
                m["content"] = _shrink_str(m["content"])

    if len(gemini_contents) > keep_recent:
        cutoff = len(gemini_contents) - keep_recent
        for i in range(0, cutoff):
            parts = gemini_contents[i].get("parts")
            if not isinstance(parts, list):
                continue
            for p in parts:
                fr = p.get("functionResponse") if isinstance(p, dict) else None
                if isinstance(fr, dict) and isinstance(fr.get("response"), dict):
                    res = fr["response"].get("result")
                    if res is not None:
                        raw = json.dumps(res)
                        if len(raw) > max_old_chars:
                            fr["response"]["result"] = {"summary": _shrink_str(raw), "trimmed": True}


def _split_speed_chunks(text: str, max_chars: int = 52) -> list[str]:
    """Break thinking text into crisp, readable speed-reader word groups."""
    chunks: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if len(line) <= max_chars:
            chunks.append(line)
            continue
        words = line.split()
        cur = ""
        for word in words:
            if not cur:
                cur = word
            elif len(cur) + 1 + len(word) <= max_chars:
                cur = f"{cur} {word}"
            else:
                chunks.append(cur)
                cur = word
            while len(cur) > max_chars:
                chunks.append(cur[: max_chars - 1] + "…")
                cur = cur[max_chars - 1 :]
        if cur:
            chunks.append(cur)
    return chunks or ([text.strip()] if text.strip() else [])


def _stream_step_sleep(total_chunks: int) -> float:
    """Brisk yet readable speed-reader pacing (~0.38s for short thoughts, ~0.14s-0.32s typical)."""
    if total_chunks <= 2:
        return 0.38
    return max(0.14, min(0.32, 12.0 / total_chunks))


def _format_thought_summary(style: Style, thought_index: int | None, duration_sec: float, line_count: int) -> str:
    dur_txt = f" · {duration_sec:.1f}s" if duration_sec > 0 else ""
    idx_txt = f" #{thought_index}" if thought_index is not None else ""
    line_word = "line" if line_count == 1 else "lines"
    rail = style.magenta("┊")
    return f"  {rail} {style.magenta(f'▸ thought{idx_txt}')}{style.dim(f'{dur_txt} ({line_count} {line_word} · /think)')}"


class ThoughtStreamer:
    """
    Non-blocking background speed-reader ticker.
    Streams thinking chunks on a daemon thread so the AI keeps executing tools
    and calling the API concurrently — never holding replies hostage waiting for the stream.
    """

    def __init__(self, style: Style) -> None:
        self.style = style
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._cancel = False
        self._paused = False
        self._active = False
        self._summary_printed = True
        self._meta: tuple[int | None, float, int] = (None, 0.0, 0)
        self._line_visible = False

    def is_active(self) -> bool:
        with self._lock:
            return self._active

    def _erase_unlocked(self) -> None:
        if self._line_visible:
            sys.stdout.write("\r\033[2K")
            sys.stdout.flush()
            self._line_visible = False

    def _print_summary_unlocked(self) -> None:
        if not self._summary_printed:
            idx, dur, line_count = self._meta
            self._erase_unlocked()
            sys.stdout.write(_format_thought_summary(self.style, idx, dur, line_count) + "\n")
            sys.stdout.flush()
            self._summary_printed = True

    def start(
        self,
        thinking: str,
        mode: str = "stream",
        duration_sec: float = 0.0,
        thought_index: int | None = None,
    ) -> None:
        clean = thinking.strip()
        if not clean or mode in ("off", "hidden"):
            return
        # If an earlier thought is still streaming, finish its summary cleanly first (non-blocking)
        self.release_and_summarize()

        if mode != "stream" or not sys.stdout.isatty():
            render_thinking_block(clean, self.style, mode=mode, duration_sec=duration_sec, thought_index=thought_index)
            return

        lines = [ln.strip() for ln in clean.splitlines() if ln.strip()] or [clean]
        line_count = len(lines)
        max_clip = max(28, min(56, _chat_rule_width() - 24))
        chunks = _split_speed_chunks(clean, max_chars=max_clip)
        total_chunks = len(chunks)
        step_sleep = _stream_step_sleep(total_chunks)
        idx_txt = f" #{thought_index}" if thought_index is not None else ""

        with self._lock:
            self._cancel = False
            self._paused = False
            self._active = True
            self._summary_printed = False
            self._meta = (thought_index, duration_sec, line_count)
            self._wake.clear()

        def _worker() -> None:
            try:
                for i, chunk in enumerate(chunks, start=1):
                    with self._lock:
                        if self._cancel:
                            return
                        if not self._paused:
                            ticker = (
                                f"\r\033[2K  {self.style.magenta('◌ thought' + idx_txt)} "
                                f"{self.style.dim(f'[{i}/{total_chunks}]')} {self.style.magenta('│')} {chunk}"
                            )
                            sys.stdout.write(ticker)
                            sys.stdout.flush()
                            self._line_visible = True
                    # Wait interruptibly so release_and_summarize() returns instantaneously
                    if self._wake.wait(timeout=step_sleep):
                        with self._lock:
                            if self._cancel:
                                return
                with self._lock:
                    if not self._cancel:
                        self._print_summary_unlocked()
            finally:
                with self._lock:
                    self._active = False

        t = threading.Thread(target=_worker, name="dysfunc-thought-stream", daemon=True)
        self._thread = t
        t.start()

    @contextmanager
    def pause_for_output(self) -> Iterator[None]:
        """Temporarily clear the live ticker so permanent tool/card output never gets garbled."""
        with self._lock:
            self._paused = True
            self._erase_unlocked()
        try:
            yield
        finally:
            with self._lock:
                self._paused = False

    def release_and_summarize(self) -> None:
        """
        Stop any active background stream immediately (without waiting for remaining sleeps)
        and emit its compact magenta summary line right away.
        """
        t = self._thread
        with self._lock:
            self._cancel = True
            self._wake.set()
            self._erase_unlocked()
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=0.15)
        with self._lock:
            self._active = False
            self._print_summary_unlocked()
        self._thread = None

    def close(self) -> None:
        self.release_and_summarize()


def render_thinking_block(
    thinking: str,
    style: Style,
    mode: str = "compact",
    duration_sec: float = 0.0,
    thought_index: int | None = None,
) -> None:
    """
    Render thinking cleanly with distinct magenta styling:
    - compact: single-line summary toggle
    - stream: single-line speed-reader ticker that ERASES old chunks in place at a brisk readable pace
    - expanded: full bordered magenta drawer
    - off: hidden completely
    """
    clean = thinking.strip()
    if not clean or mode in ("off", "hidden"):
        return
    lines = [ln.strip() for ln in clean.splitlines() if ln.strip()] or [clean]
    line_count = len(lines)
    dur_txt = f" · {duration_sec:.1f}s" if duration_sec > 0 else ""
    idx_txt = f" #{thought_index}" if thought_index is not None else ""

    if mode in ("compact", "dropdown"):
        print(_format_thought_summary(style, thought_index, duration_sec, line_count))
        return

    if mode == "stream":
        max_clip = max(28, min(56, _chat_rule_width() - 24))
        chunks = _split_speed_chunks(clean, max_chars=max_clip)
        total_chunks = len(chunks)
        is_tty = sys.stdout.isatty()
        if is_tty:
            step_sleep = _stream_step_sleep(total_chunks)
            for i, chunk in enumerate(chunks, start=1):
                ticker = (
                    f"\r\033[2K  {style.magenta('◌ thought' + idx_txt)} "
                    f"{style.dim(f'[{i}/{total_chunks}]')} {style.magenta('│')} {chunk}"
                )
                sys.stdout.write(ticker)
                sys.stdout.flush()
                time.sleep(step_sleep)
            sys.stdout.write("\r\033[2K")
            sys.stdout.flush()
            print(_format_thought_summary(style, thought_index, duration_sec, line_count))
        else:
            # Non-TTY fallback: show only the single latest chunk (no wall of text!)
            latest = chunks[-1] if chunks else lines[-1]
            clipped = latest if len(latest) <= max_clip else (latest[: max_clip - 1] + "…")
            line_word = "line" if line_count == 1 else "lines"
            rail = style.magenta("┊")
            print(f"  {rail} {style.magenta(f'▸ thought{idx_txt}')}{style.dim(f'{dur_txt} [{line_count} {line_word}] │ {clipped}')}")
        return

    # expanded drawer (magenta box)
    print(_render_label_rule(style, f"THOUGHT{idx_txt}{dur_txt}", style.magenta))
    bar = style.magenta("┊")
    for line in clean.splitlines()[:32]:
        print(f"  {bar}  {style.dim(line)}")
    if len(clean.splitlines()) > 32:
        print(f"  {bar}  {style.dim(f'…({len(clean.splitlines()) - 32} more lines)')}")
    print(_render_bottom_rule(style, style.magenta))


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
            mode="expanded" if item["expanded"] else "dropdown",
            duration_sec=item["duration"],
            thought_index=item["index"],
        )
        return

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
        if picked.key in ("set", "add"):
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


def _prompt_secret(prompt: str) -> str:
    try:
        return (getpass.getpass(prompt) if sys.stdin.isatty() else sys.stdin.readline()).strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def _prompt_text(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def add_custom_provider_interactive(cfg: DysFuncConfig, style: Style) -> str | None:
    """Walk the user through adding an OpenAI-compatible provider into ~/.config/dysfunc/PROVIDERS.md."""
    md_path = ensure_providers_md()
    print(render_section_header(style, "Add Custom AI Provider", str(md_path)))
    print(f"  {style.dim('Works with Ollama, LM Studio, vLLM, Mistral, Together, DeepSeek, Fireworks, etc.')}")
    pid = _prompt_text(f"\n  {style.cyan('›')} Short ID (e.g. ollama, mistral): ")
    if not pid:
        return None
    name = _prompt_text(f"  {style.cyan('›')} Display name [{pid}]: ") or pid
    base_url = _prompt_text(f"  {style.cyan('›')} OpenAI-compatible base URL (e.g. http://localhost:11434/v1): ")
    if not base_url:
        print(f"  {style.yellow('!')} Cancelled — base URL is required.")
        return None
    auth_req = confirm("Does this provider require an API key?", style, default=not ("localhost" in base_url or "127.0.0.1" in base_url))
    env_key = _prompt_text(f"  {style.cyan('›')} Optional env var name (e.g. MISTRAL_API_KEY): ") if auth_req else ""
    cp = CustomProvider(
        id=pid,
        name=name,
        base_url=base_url,
        env_key=env_key,
        auth_required=auth_req,
        notes="Added via DysFunc interactive setup.",
    )
    save_custom_provider(cp)
    cfg.provider = cp.id
    save_config(cfg)
    print(f"  {style.bright_green('✓')} Saved '{cp.name}' to {md_path}!")
    if auth_req:
        manage_keys_interactive(cfg, style, cp.id)
    select_model_interactive(cfg, style)
    return cp.id


def manage_keys_interactive(cfg: DysFuncConfig, style: Style, provider_id: str | None = None) -> None:
    """Clean key-ring manager with masked display, batch comma-separated add, rotation & removal."""
    pid = (provider_id or cfg.provider).lower()
    cmap = load_custom_providers()
    pname = provider_display_name(pid, custom_map=cmap)
    env_name = provider_env_var(pid, custom_map=cmap)
    hint = str(BUILTIN_PROVIDERS.get(pid, {}).get("key_hint", ""))

    while True:
        saved = cfg.saved_keys_for(pid)
        effective = cfg.keys_for(pid)
        cur_idx = cfg.key_index_for(pid) if effective else 0
        key_summary = f"{len(effective)} key(s) configured" if effective else "no keys saved yet"
        print(render_section_header(style, f"{pname} API Key Ring", f"{key_summary} · env: {env_name}"))
        if hint:
            print(f"  {style.dim('Get keys:')} {hint}")
        print(f"  {style.dim('DysFunction automatically rotates to the next key when tokens/rate limits hit.')}\n")

        items: list[MenuItem] = []
        if saved:
            for idx, key in enumerate(saved):
                tag = "ACTIVE" if idx == cur_idx else "BACKUP"
                items.append(MenuItem(f"use:{idx}", f"Key #{idx + 1}: {mask_key(key)}", badge=tag))
        elif effective:
            for idx, key in enumerate(effective):
                tag = "ENV"
                items.append(MenuItem("noop", f"Key #{idx + 1}: {mask_key(key)} (from ${env_name})", badge=tag))

        items.append(MenuItem("add", "Add API key(s) — paste one or comma-separated batch", badge="ADD"))
        if len(effective) > 1:
            items.append(MenuItem("rotate", "Rotate to next key now", badge="NEXT"))
        if saved:
            items.append(MenuItem("remove", "Remove a key from the ring", badge="DEL"))
            items.append(MenuItem("clear", "Clear all saved keys for this provider", badge="CLR"))
        items.append(MenuItem("done", "Back", badge="DONE"))

        picked = select_menu(f"Manage keys for {pname}:", items, style)
        if not picked or picked.key == "done":
            return
        if picked.key == "add":
            raw = _prompt_secret(f"  Paste {pname} key(s) (hidden; comma-separate for rotation, Enter to cancel): ")
            if raw:
                added = cfg.add_api_keys(pid, raw, make_active=True)
                save_config(cfg)
                if pid == "cloudflare" and any(is_cloudflare_global_key(k) for k in raw.replace("\n", ",").split(",")):
                    _warn_cf_global_key(style)
                cur_i = cfg.key_index_for(pid) + 1
                active_mask = mask_key(cfg.active_key_for(pid))
                print(f"  {style.bright_green('✓')} Added {added} new key(s) to {pname} · active #{cur_i} ({active_mask}) (chmod 0600).")
        elif picked.key == "rotate":
            rot = cfg.rotate_api_key(pid)
            if rot:
                _nk, old_i, new_i = rot
                print(f"  {style.bright_green('↻')} Rotated {pname} from Key #{old_i} → Key #{new_i}.")
        elif picked.key.startswith("use:"):
            idx = int(picked.key.split(":", 1)[1])
            cfg.active_key_index[pid] = idx
            save_config(cfg)
            print(f"  {style.bright_green('✓')} Active {pname} key set to Key #{idx + 1}.")
        elif picked.key == "remove":
            rem_items = [MenuItem(str(i), f"Key #{i + 1}: {mask_key(k)}") for i, k in enumerate(saved)]
            target = select_menu("Remove which key?", rem_items, style)
            if target:
                cfg.remove_api_key(pid, int(target.key))
                save_config(cfg)
                print(f"  {style.bright_green('✓')} Removed key from {pname}.")
        elif picked.key == "clear":
            if confirm(f"Clear all {len(saved)} saved {pname} key(s)?", style, default=False):
                cfg.api_keys.pop(pid, None)
                cfg.active_key_index.pop(pid, None)
                save_config(cfg)
                print(f"  {style.bright_green('✓')} Cleared {pname} keys.")


def _warn_cf_global_key(style: Style) -> None:
    print(
        f"  {style.bright_yellow('!')} Note: tokens starting with {style.bold('cfk_')} are Cloudflare "
        f"{style.bold('Global API Keys')}, not scoped Workers AI API Tokens."
    )
    print(
        f"    {style.dim('Workers AI Bearer auth usually rejects cfk_ with HTTP 401 (code 10000). ')}"
        f"{style.dim('Create a scoped Workers AI token (Workers AI - Read + Edit) instead.')}"
    )


def _configure_cloudflare_interactive(cfg: DysFuncConfig, style: Style) -> None:
    """Smooth guided setup for Cloudflare Workers AI (Account ID + scoped API Token + optional AI Gateway ID)."""
    if cfg.auto_save_active_key():
        print(f"  {style.bright_green('✓')} Detected Cloudflare setting(s) from environment variables.")

    raw_acct = clean_config_value(cfg.cloudflare_account_id)
    raw_gw = clean_config_value(cfg.cloudflare_gateway_id)
    cur_acct = clean_config_value(cfg.active_cloudflare_account_id())
    cur_gw = clean_config_value(cfg.active_cloudflare_gateway_id())
    cur_keys = cfg.keys_for("cloudflare")
    acct_lbl = cur_acct[:6] + "…" + cur_acct[-4:] if len(cur_acct) > 10 else (cur_acct or "not set")
    gw_lbl = cur_gw if cur_gw else "none (optional)"
    key_lbl = (
        f"{len(cur_keys)} token(s), active #{cfg.key_index_for('cloudflare') + 1} ({mask_key(cfg.active_key_for('cloudflare'))})"
        if cur_keys
        else "not set"
    )

    print(render_section_header(style, "Cloudflare Workers AI Setup", f"acct: {acct_lbl} · tokens: {len(cur_keys) if cur_keys else 'not set'} · gateway: {gw_lbl}"))
    if raw_acct and looks_like_cloudflare_token(raw_acct):
        print(f"  {style.bright_yellow('!')} Your saved Account ID looks like a pasted API token (ignored in requests) — please enter your 32-char hex Account ID below.")
        if is_cloudflare_global_key(raw_acct):
            _warn_cf_global_key(style)
    if raw_gw and looks_like_cloudflare_token(raw_gw):
        print(f"  {style.bright_yellow('!')} Your saved AI Gateway ID looks like a pasted API token (ignored in requests) — type '-' below to clear it.")
        if is_cloudflare_global_key(raw_gw):
            _warn_cf_global_key(style)
    if cur_keys and is_cloudflare_global_key(cfg.active_key_for("cloudflare")):
        _warn_cf_global_key(style)

    print(f"  {style.bold('Fastest route (template token):')}")
    print(f"    {style.cyan('https://dash.cloudflare.com/?to=/:account/ai/workers-ai')}")
    print(f"    {style.dim('Use REST API → Create a Workers AI API Token → copy Account ID & Token (shown once!).')}")
    print(f"  {style.bold('Custom token (recommended over Global API Key):')}")
    print(f"    {style.cyan('https://dash.cloudflare.com/profile/api-tokens')}")
    print(f"    {style.dim('Grant Workers AI - Read + Edit. Leave Client IP Filtering & TTL blank for no limits.')}")
    print(f"  {style.dim('Docs: developers.cloudflare.com/workers-ai/get-started/rest-api/ · .../models/')}\n")

    acct_prompt = f"  {style.cyan('›')} Cloudflare Account ID"
    if cur_acct:
        acct_prompt += f" [{acct_lbl}, Enter to keep]"
    acct_prompt += ": "
    new_acct = clean_config_value(_prompt_text(acct_prompt))
    if new_acct:
        if looks_like_cloudflare_token(new_acct):
            print(f"  {style.bright_yellow('!')} That looks like a Cloudflare API token, not an Account ID — not saved to Account ID.")
            if is_cloudflare_global_key(new_acct):
                _warn_cf_global_key(style)
            elif confirm("Save that value as your Workers AI API Token instead?", style, default=True):
                added = cfg.add_api_keys("cloudflare", new_acct, make_active=True)
                save_config(cfg)
                print(
                    f"  {style.bright_green('✓')} Saved token ({mask_key(cfg.active_key_for('cloudflare'))}, "
                    f"+{added} new, active #{cfg.key_index_for('cloudflare') + 1})."
                )
        else:
            cfg.cloudflare_account_id = new_acct
            save_config(cfg)
            print(f"  {style.bright_green('✓')} Saved Cloudflare Account ID.")

    cur_keys = cfg.keys_for("cloudflare")
    key_lbl = (
        f"{len(cur_keys)} token(s), active #{cfg.key_index_for('cloudflare') + 1} ({mask_key(cfg.active_key_for('cloudflare'))})"
        if cur_keys
        else "not set"
    )
    tok_prompt = f"  Paste Workers AI API Token(s) [{key_lbl}] (hidden; comma-separate for rotation, Enter to keep/skip): "
    raw_tok = _prompt_secret(tok_prompt)
    if raw_tok:
        cleaned_toks = [clean_api_key_token(p) for p in raw_tok.replace("\n", ",").split(",") if clean_api_key_token(p)]
        if any(is_cloudflare_global_key(t) for t in cleaned_toks):
            _warn_cf_global_key(style)
        added = cfg.add_api_keys("cloudflare", ",".join(cleaned_toks), make_active=True)
        save_config(cfg)
        active_tok = cfg.active_key_for("cloudflare")
        active_num = cfg.key_index_for("cloudflare") + 1
        print(
            f"  {style.bright_green('✓')} Added {added} Cloudflare API token(s) · "
            f"active #{active_num} ({mask_key(active_tok)}) (chmod 0600)."
        )

    gw_prompt = f"  {style.cyan('›')} Optional AI Gateway ID [{gw_lbl}] (Enter to keep, '-' to clear): "
    new_gw = clean_config_value(_prompt_text(gw_prompt))
    if new_gw == "-":
        cfg.cloudflare_gateway_id = ""
        save_config(cfg)
        print(f"  {style.bright_green('✓')} Cleared AI Gateway ID.")
    elif new_gw:
        if looks_like_cloudflare_token(new_gw):
            print(f"  {style.bright_yellow('!')} That looks like a Cloudflare API token, not an AI Gateway ID — not saved to Gateway ID.")
            if is_cloudflare_global_key(new_gw):
                _warn_cf_global_key(style)
            elif confirm("Save that value as your Workers AI API Token instead?", style, default=True):
                added = cfg.add_api_keys("cloudflare", new_gw, make_active=True)
                save_config(cfg)
                print(
                    f"  {style.bright_green('✓')} Saved token ({mask_key(cfg.active_key_for('cloudflare'))}, "
                    f"+{added} new, active #{cfg.key_index_for('cloudflare') + 1})."
                )
        else:
            cfg.cloudflare_gateway_id = new_gw
            save_config(cfg)
            print(f"  {style.bright_green('✓')} Saved AI Gateway ID ({cfg.cloudflare_gateway_id}).")


def select_provider_interactive(cfg: DysFuncConfig, style: Style) -> None:
    """Clean provider switcher: Cohere, Gemini, Groq, OpenRouter, Cloudflare + custom PROVIDERS.md entries."""
    while True:
        cmap = load_custom_providers()
        md_path = get_providers_md_path()
        items: list[MenuItem] = []

        for pid in DEFAULT_PROVIDER_ORDER:
            meta = BUILTIN_PROVIDERS[pid]
            kcount = len(cfg.keys_for(pid))
            ktxt = f"{kcount} key(s)" if kcount else "no key"
            mtxt = cfg.model_for(pid) or "live fetch"
            hint = str(meta.get("key_hint", ""))
            mark = "ACTIVE" if cfg.provider == pid else str(meta["badge"])
            detail = f"{ktxt} · model: {mtxt}" + (f" · keys: {hint}" if hint else "")
            items.append(MenuItem(pid, str(meta["name"]), detail=detail, badge=mark))

        for cid, cp in cmap.items():
            kcount = len(cfg.keys_for(cid))
            ktxt = "no key needed" if not cp.auth_required else (f"{kcount} key(s)" if kcount else "no key")
            mtxt = cfg.model_for(cid) or "live fetch"
            mark = "ACTIVE" if cfg.provider == cid else "CUSTOM"
            items.append(MenuItem(cid, cp.name, detail=f"{cp.normalized_base_url} · {ktxt} · {mtxt}", badge=mark))

        items.append(MenuItem("__links__", "Where to get API keys (all provider links)", badge="LINKS"))
        items.append(MenuItem("__add__", "+ Add custom OpenAI-compatible provider", detail=f"Saves to {md_path}", badge="NEW"))
        items.append(MenuItem("__md__", "Show PROVIDERS.md tutorial & file path", badge="DOCS"))
        items.append(MenuItem("__done__", "Back", badge="DONE"))

        picked = select_menu("Choose AI Provider:", items, style)
        if not picked or picked.key == "__done__":
            return
        if picked.key == "__links__":
            print(render_section_header(style, "Where to Get API Keys", "copy or click any link"))
            for pid in DEFAULT_PROVIDER_ORDER:
                meta = BUILTIN_PROVIDERS[pid]
                print(f"  {style.bold(str(meta['name'])):<28} {style.cyan(str(meta.get('key_hint', '')))}")
            print(f"  {style.bold('Tavily Web Search'):<28} {style.cyan('https://app.tavily.com')}")
            print(f"  {style.dim('Cloudflare custom token:')}     {style.cyan('https://dash.cloudflare.com/profile/api-tokens')}\n")
            continue
        if picked.key == "__add__":
            add_custom_provider_interactive(cfg, style)
            return
        if picked.key == "__md__":
            ensure_providers_md()
            print(f"\n  {style.bold('Custom Providers File:')} {style.cyan(str(md_path))}")
            print(f"  {style.dim('Edit this Markdown file anytime to add Ollama, LM Studio, Mistral, Together, DeepSeek, etc.')}")
            print(f"  {style.dim('Full tutorial: docs/CUSTOM_PROVIDERS.md')}\n")
            continue

        cfg.provider = picked.key
        save_config(cfg)
        pname = provider_display_name(cfg.provider, custom_map=cmap)
        print(f"  {style.bright_green('✓')} Active provider set to {style.bold(pname)}.")
        # Gently prompt for credentials / Account ID or model if missing
        if cfg.provider == "cloudflare" and (not cfg.active_api_key() or not cfg.active_cloudflare_account_id()):
            print(f"  {style.dim('Cloudflare Workers AI needs both an Account ID and a scoped API Token.')}")
            if confirm("Set up Cloudflare Account ID, Token & optional Gateway ID now?", style, default=True):
                _configure_cloudflare_interactive(cfg, style)
        elif provider_auth_required(cfg.provider, custom_map=cmap) and not cfg.active_api_key():
            if confirm(f"No API key saved for {pname} yet. Add one now?", style, default=True):
                manage_keys_interactive(cfg, style, cfg.provider)
        if not cfg.active_model():
            if confirm(f"Fetch live models for {pname} and pick one now?", style, default=True):
                select_model_interactive(cfg, style)
        return


def select_model_interactive(
    cfg: DysFuncConfig,
    style: Style,
    http_get: HttpGetFn = default_http_get,
) -> None:
    """Fetch LIVE models from the active provider API (no hardcoded stale lists) with search & offline cache."""
    cfg.auto_save_active_key()
    pid = cfg.provider.lower()
    cmap = load_custom_providers()
    pname = provider_display_name(pid, custom_map=cmap)
    base_url = provider_base_url(pid, custom_map=cmap)
    api_key = cfg.active_api_key()
    auth_req = provider_auth_required(pid, custom_map=cmap)

    models: list[tuple[str, str]] = []
    source_label = "live API"

    cf_acct = cfg.active_cloudflare_account_id() if pid == "cloudflare" else ""
    cf_gw = cfg.active_cloudflare_gateway_id() if pid == "cloudflare" else ""

    if pid == "cloudflare" and not cf_acct:
        print(f"  {style.yellow('!')} Cloudflare Account ID isn't set yet — needed to fetch live Workers AI models.")
        if confirm("Run Cloudflare setup now?", style, default=True):
            _configure_cloudflare_interactive(cfg, style)
            cf_acct = cfg.active_cloudflare_account_id()
            cf_gw = cfg.active_cloudflare_gateway_id()
            api_key = cfg.active_api_key()
        if not cf_acct:
            return

    if auth_req and not api_key and pid != "openrouter":
        print(f"  {style.yellow('!')} Add a {pname} API key first so DysFunction can fetch live models.")
        if confirm("Enter a custom model ID manually instead?", style, default=False):
            manual = _prompt_text(f"  {style.cyan('›')} Model ID: ")
            if manual:
                cfg.set_model_for(pid, manual)
                save_config(cfg)
                print(f"  {style.bright_green('✓')} Active model set to {style.bold(manual)}.")
        return

    with Spinner(f"Fetching live models from {pname}...", style=style):
        last_exc: ProviderError | None = None
        all_keys = cfg.keys_for(pid)
        tried: set[str] = set()
        while True:
            try:
                if api_key:
                    tried.add(api_key)
                models = fetch_models(
                    pid,
                    api_key=api_key,
                    base_url=base_url,
                    http_get=http_get,
                    account_id=cf_acct,
                    gateway_id=cf_gw,
                )
                if models:
                    save_models_cache(pid, models)
                last_exc = None
                break
            except ProviderError as exc:
                last_exc = exc
                if exc.status_code in (401, 403) and len(all_keys) > 1:
                    rotated = cfg.rotate_api_key(pid, exhausted_keys=tried)
                    if rotated is not None:
                        api_key, _old_i, _new_i = rotated
                        continue
                break
        if last_exc is not None:
            cached = load_models_cache(pid)
            if cached:
                models = cached
                source_label = "cached (offline fallback)"
                print(f"  {style.yellow('!')} Live fetch failed ({str(last_exc)[:90]}) — using {len(models)} cached model(s).")
            else:
                print(f"  {style.yellow('!')} Could not fetch live models from {pname}: {str(last_exc)[:120]}")
                if pid == "cloudflare" and last_exc.status_code == 401:
                    print(f"    {style.dim('Tip: ' + last_exc.cause)}")
                    print(f"    {style.dim('Fix: ' + last_exc.suggestion)}")

    filter_q = ""
    while True:
        filtered = [
            (mid, desc) for mid, desc in models
            if not filter_q or filter_q.casefold() in mid.casefold() or filter_q.casefold() in desc.casefold()
        ]
        header = f"{pname} Models ({len(filtered)} shown · newest first · {source_label})"
        if filter_q:
            header += f" [filter: '{filter_q}']"

        items: list[MenuItem] = []
        if models:
            items.append(MenuItem("__search__", "Filter / search models by keyword...", badge="FIND"))
        items.append(MenuItem("__refresh__", "Refresh live list from provider API", badge="SYNC"))
        items.append(MenuItem("__custom__", "Enter custom model ID manually...", badge="EDIT"))

        shown_cap = 28
        for mid, desc in filtered[:shown_cap]:
            badge = "ACTIVE" if mid == cfg.active_model() else ""
            items.append(MenuItem(mid, mid, detail=desc, badge=badge))
        if len(filtered) > shown_cap:
            items.append(MenuItem("__search__", f"…{len(filtered) - shown_cap} more — use Filter to narrow down", badge="MORE"))
        items.append(MenuItem("__done__", "Back", badge="DONE"))

        picked = select_menu(header, items, style)
        if not picked or picked.key == "__done__":
            return
        if picked.key == "__search__":
            filter_q = _prompt_text(f"\n  {style.cyan('›')} Search keyword (empty to clear): ")
            continue
        if picked.key == "__refresh__":
            with Spinner(f"Refreshing live models from {pname}...", style=style):
                try:
                    fresh = fetch_models(
                        pid,
                        api_key=api_key,
                        base_url=base_url,
                        http_get=http_get,
                        account_id=cf_acct,
                        gateway_id=cf_gw,
                    )
                    if fresh:
                        models = fresh
                        source_label = "live API"
                        save_models_cache(pid, models)
                        print(f"  {style.bright_green('✓')} Loaded {len(models)} live model(s).")
                except ProviderError as exc:
                    print(f"  {style.yellow('!')} Refresh failed: {str(exc)[:120]}")
            continue
        if picked.key == "__custom__":
            raw = _prompt_text(f"\n  {style.cyan('›')} Model ID: ")
            if not raw:
                continue
            model_id = raw
        else:
            model_id = picked.key

        cfg.set_model_for(pid, model_id)
        save_config(cfg)
        print(f"  {style.bright_green('✓')} Active {pname} model set to {style.bold(model_id)}.")
        return


def manage_tavily_key_interactive(cfg: DysFuncConfig, style: Style) -> None:
    """Save, rotate, or clear the user's Tavily API key used by `search_tool` & `/search`."""
    cur = cfg.active_tavily_key()
    status = mask_key(cur) if cur else "not set"
    print(render_section_header(style, "Tavily Web Search Key", f"status: {status} · env: TAVILY_API_KEY"))
    print(f"  {style.dim('Get a free key: https://app.tavily.com')}")
    print(f"  {style.dim('Used automatically when your AI model lacks built-in search.')}\n")
    items = [
        MenuItem("set", "Set / replace Tavily API key", badge="SET"),
    ]
    if cfg.tavily_api_key:
        items.append(MenuItem("clear", "Remove saved Tavily API key", badge="CLR"))
    items.append(MenuItem("done", "Back", badge="DONE"))
    picked = select_menu("Tavily Search Configuration:", items, style)
    if not picked or picked.key == "done":
        return
    if picked.key == "set":
        raw = _prompt_secret("  Paste Tavily API key (hidden, Enter to cancel): ")
        if raw:
            cfg.tavily_api_key = raw.strip()
            save_config(cfg)
            print(f"  {style.bright_green('✓')} Saved Tavily API key securely (chmod 0600).")
    elif picked.key == "clear":
        cfg.tavily_api_key = ""
        save_config(cfg)
        print(f"  {style.bright_green('✓')} Removed saved Tavily API key.")


def configure_ai_interactive(cfg: DysFuncConfig, style: Style) -> DysFuncConfig:
    """Clean, uncluttered settings wizard for provider/keys, live models, Tavily search, folders, perms, thinking & updates."""
    while True:
        cmap = load_custom_providers()
        pname = provider_display_name(cfg.provider, custom_map=cmap)
        mname = cfg.active_model() or "(fetch live)"
        kcount = len(cfg.keys_for(cfg.provider))
        klabel = "no key needed" if not provider_auth_required(cfg.provider, custom_map=cmap) else (
            f"{kcount} key(s) · active #{cfg.key_index_for(cfg.provider) + 1}" if kcount else "not set"
        )
        tlabel = mask_key(cfg.active_tavily_key()) if cfg.active_tavily_key() else "not set"
        ret_label = "forever" if cfg.retention_days == 0 else f"{cfg.retention_days}d"
        ws_label = cfg.default_workspace or "current directory"

        print(render_section_header(style, f"{__app_name__} Settings", f"{pname} · {mname} · {klabel}"))
        choice = select_menu(
            "Choose a setting:",
            [
                MenuItem("provider", f"AI Provider & Custom Providers ({pname})", badge="AI"),
                MenuItem("keys", f"API Key Ring & Rotation ({klabel})", badge="KEYS"),
                *(
                    [MenuItem("cloudflare", f"Cloudflare Account & AI Gateway ({'set' if cfg.active_cloudflare_account_id() else 'missing ID'})", badge="CF")]
                    if cfg.provider == "cloudflare" or cfg.active_cloudflare_account_id()
                    else []
                ),
                MenuItem("model", f"Model Selector — Live & Newest First ({mname})", badge="MODEL"),
                MenuItem("tavily", f"Web Search — Tavily API Key ({tlabel})", badge="WEB"),
                MenuItem("workspace", f"Default Coding Folders ({ws_label})", badge="DIR"),
                MenuItem("perms", f"AI Permissions ({format_permissions_summary(cfg.permissions)})", badge="PERMS"),
                MenuItem("thinking", f"Thinking Display ({cfg.thinking_mode})", badge="UX"),
                MenuItem("more", f"Retention ({ret_label}) & Updates ({'auto' if cfg.auto_update else 'manual'})", badge="SYS"),
                MenuItem("done", "Save & Exit Settings", badge="SAVE"),
            ],
            style,
        )
        if choice is None or choice.key == "done":
            save_config(cfg)
            print(f"\n  {style.bright_green('✓')} Settings saved securely (chmod 0600).")
            return cfg

        if choice.key == "provider":
            select_provider_interactive(cfg, style)
        elif choice.key == "keys":
            manage_keys_interactive(cfg, style, cfg.provider)
        elif choice.key == "cloudflare":
            _configure_cloudflare_interactive(cfg, style)
        elif choice.key == "model":
            select_model_interactive(cfg, style)
        elif choice.key == "tavily":
            manage_tavily_key_interactive(cfg, style)
        elif choice.key == "workspace":
            configure_workspace_interactive(cfg, style)
        elif choice.key == "perms":
            configure_permissions_interactive(cfg, style)
        elif choice.key == "thinking":
            picked = select_menu(
                "How should AI thinking appear?",
                [MenuItem(k, desc) for k, desc in THINKING_MODES],
                style,
            )
            if picked:
                cfg.thinking_mode = picked.key
                cfg.show_thinking = (picked.key != "off")
                save_config(cfg)
        elif choice.key == "more":
            sub = select_menu(
                "Retention & Updates:",
                [
                    MenuItem("retention", f"Undo/Redo JSON Retention ({ret_label})", badge="KEEP"),
                    MenuItem("updates", f"Update Check ({'ON' if cfg.check_updates else 'OFF'}) · Auto-Update ({'ON' if cfg.auto_update else 'OFF'})", badge="UPD"),
                    MenuItem("back", "Back", badge="BACK"),
                ],
                style,
            )
            if not sub or sub.key == "back":
                continue
            if sub.key == "retention":
                opts = [MenuItem(str(days), label) for days, label in RETENTION_PRESETS]
                opts.append(MenuItem("custom", "Enter custom number of days..."))
                picked = select_menu("How long should .dysfunc-undo.json receipts be kept?", opts, style)
                if picked:
                    if picked.key == "custom":
                        raw = _prompt_text(f"\n  {style.cyan('›')} Retention days (0 = forever): ")
                        if raw.isdigit():
                            cfg.retention_days = max(0, int(raw))
                    else:
                        cfg.retention_days = int(picked.key)
                    save_config(cfg)
            elif sub.key == "updates":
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


def configure_permissions_interactive(cfg: DysFuncConfig, style: Style) -> None:
    perms = cfg.permissions
    toggles = [
        ToggleItem("open", "Open — browse/list folders, tree, compare, drives, stats & search", checked=perms.open),
        ToggleItem("read", "Read — read non-system files, diff, hashes, ID3 & integrity checks", checked=perms.read),
        ToggleItem("write", "Write — create, edit, replace, move/copy, archive, organize & delete", checked=perms.write),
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
            f"and read/modify protected system paths!"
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
    """Auto-save env keys, verify auth (skipped for local custom providers), and ensure a live model is chosen."""
    ensure_providers_md()
    if cfg.auto_save_active_key():
        pname = provider_display_name(cfg.provider)
        print(f"  {style.bright_green('✓')} Saved detected API key(s) to this device (chmod 0600) [{pname}].")

    cmap = load_custom_providers()
    auth_req = provider_auth_required(cfg.provider, custom_map=cmap)
    needs_cf_acct = cfg.provider == "cloudflare" and not cfg.active_cloudflare_account_id()
    if (auth_req and not cfg.active_api_key()) or needs_cf_acct:
        pname = provider_display_name(cfg.provider, custom_map=cmap)
        if cfg.provider == "cloudflare":
            print(f"\n  {style.yellow('!')} Cloudflare Workers AI needs your Account ID and a scoped API Token.")
            if not confirm("Configure Cloudflare Workers AI now?", style, default=True):
                return False
            _configure_cloudflare_interactive(cfg, style)
            cfg.auto_save_active_key()
            if not cfg.active_api_key() or not cfg.active_cloudflare_account_id():
                return False
        else:
            print(f"\n  {style.yellow('!')} No {pname} API key configured yet.")
            print(f"  {style.dim('Add one or multiple keys (for auto-rotation) — saved locally with chmod 0600.')}")
            if not confirm("Configure your AI provider, API key(s) & live model now?", style, default=True):
                return False
            configure_ai_interactive(cfg, style)
            cfg.auto_save_active_key()
            cmap = load_custom_providers()
            auth_req = provider_auth_required(cfg.provider, custom_map=cmap)
            if auth_req and not cfg.active_api_key():
                return False

    if not cfg.active_model():
        select_model_interactive(cfg, style)
    if cfg.provider == "cloudflare" and not cfg.active_cloudflare_account_id():
        return False
    return bool(cfg.active_model()) and (not auth_req or bool(cfg.active_api_key()))


def _dispatch_provider_call(
    cfg: DysFuncConfig,
    api_key: str,
    model: str,
    system_prompt: str,
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
    http_post: HttpPostFn,
    thinking_enabled: bool,
) -> AIResponse:
    pid = cfg.provider.lower()
    exclude = {"search_tool"} if provider_has_native_search(pid, model) else None
    if pid == "cohere":
        return call_cohere(api_key, model, cohere_messages, http_post=http_post, thinking_enabled=thinking_enabled, exclude_tools=exclude)
    if pid == "gemini":
        return call_gemini(api_key, model, system_prompt, gemini_contents, http_post=http_post, thinking_enabled=thinking_enabled, exclude_tools=exclude)
    if pid == "groq":
        return call_groq(api_key, model, openai_messages, http_post=http_post, thinking_enabled=thinking_enabled, exclude_tools=exclude)
    if pid == "openrouter":
        return call_openrouter(api_key, model, openai_messages, http_post=http_post, thinking_enabled=thinking_enabled, exclude_tools=exclude)
    if pid == "cloudflare":
        return call_cloudflare(
            api_key,
            model,
            openai_messages,
            account_id=cfg.active_cloudflare_account_id(),
            gateway_id=cfg.active_cloudflare_gateway_id(),
            http_post=http_post,
            thinking_enabled=thinking_enabled,
            exclude_tools=exclude,
        )
    cmap = load_custom_providers()
    if pid not in cmap:
        raise ProviderError(f"Unknown custom provider '{cfg.provider}'. Check {get_providers_md_path()}.")
    cp = cmap[pid]
    return call_custom(
        base_url=cp.normalized_base_url,
        api_key=api_key,
        model=model,
        messages=openai_messages,
        http_post=http_post,
        thinking_enabled=thinking_enabled,
        auth_required=cp.auth_required,
        exclude_tools=exclude,
    )


def run_ai_turn(
    cfg: DysFuncConfig,
    cwd: Path,
    user_text: str,
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    style: Style,
    http_post: HttpPostFn = default_http_post,
    thought_history: list[dict[str, Any]] | None = None,
    openai_messages: list[dict[str, Any]] | None = None,
) -> tuple[str, bool]:
    """
    Execute one full user turn (including multi-step tool calling & automatic API key rotation).
    Returns (final_assistant_text, should_exit_chat).
    """
    cfg.auto_save_active_key()
    base_system_prompt = build_system_prompt(cfg, cwd)
    api_key = cfg.active_api_key()
    model = cfg.active_model()
    dialect = provider_dialect(cfg.provider)
    oai_msgs = openai_messages if openai_messages is not None else []

    if dialect == "cohere":
        is_first_turn = not cohere_messages
    elif dialect == "gemini":
        is_first_turn = not gemini_contents
    else:
        is_first_turn = not oai_msgs

    system_prompt = (
        base_system_prompt
        + "\nFIRST TURN REQUIREMENT: This is the first message of a new chat session. "
        + "Before writing any reply to the user, call `read_preferences()` and `read_memory()` once right now "
        + "(skip any you already called in this turn).\n"
        if is_first_turn
        else base_system_prompt
    )

    if dialect == "cohere":
        if not cohere_messages:
            cohere_messages.append({"role": "system", "content": system_prompt})
        else:
            cohere_messages[0] = {"role": "system", "content": base_system_prompt}
        cohere_messages.append({"role": "user", "content": user_text})
    elif dialect == "gemini":
        gemini_contents.append({"role": "user", "parts": [{"text": user_text}]})
    else:
        if not oai_msgs:
            oai_msgs.append({"role": "system", "content": system_prompt})
        else:
            oai_msgs[0] = {"role": "system", "content": base_system_prompt}
        oai_msgs.append({"role": "user", "content": user_text})

    should_exit = False
    final_text = ""
    thinking_enabled = (cfg.thinking_mode not in ("off", "hidden")) and cfg.show_thinking
    exhausted_keys: set[str] = set()

    streamer = ThoughtStreamer(style)
    try:
        for _round in range(MAX_TOOL_ROUNDS):
            _compact_history(cohere_messages, gemini_contents, oai_msgs)
            label = f"Thinking ({cfg.provider}/{model})..." if thinking_enabled else f"Working ({cfg.provider}/{model})..."
            t0 = time.monotonic()
            resp: AIResponse | None = None
            while resp is None:
                try:
                    if streamer.is_active():
                        resp = _dispatch_provider_call(
                            cfg,
                            api_key,
                            model,
                            system_prompt,
                            cohere_messages,
                            gemini_contents,
                            oai_msgs,
                            http_post,
                            thinking_enabled,
                        )
                    else:
                        with Spinner(label, style=style):
                            resp = _dispatch_provider_call(
                                cfg,
                                api_key,
                                model,
                                system_prompt,
                                cohere_messages,
                                gemini_contents,
                                oai_msgs,
                                http_post,
                                thinking_enabled,
                            )
                except (RateLimitError, QuotaExhaustedError):
                    if api_key:
                        exhausted_keys.add(api_key)
                    rotated = cfg.rotate_api_key(cfg.provider, exhausted_keys=exhausted_keys)
                    if rotated is None:
                        raise
                    api_key, old_i, new_i = rotated
                    with streamer.pause_for_output():
                        print(
                            f"  {style.bright_yellow('↻')} Key #{old_i} hit rate/token limit — "
                            f"switched to Key #{new_i} automatically."
                        )
                except ProviderError as exc:
                    if exc.status_code not in (401, 403):
                        raise
                    if api_key:
                        exhausted_keys.add(api_key)
                    rotated = cfg.rotate_api_key(cfg.provider, exhausted_keys=exhausted_keys)
                    if rotated is None:
                        raise
                    api_key, old_i, new_i = rotated
                    with streamer.pause_for_output():
                        print(
                            f"  {style.bright_yellow('↻')} Key #{old_i} was rejected (HTTP {exc.status_code}) — "
                            f"switched to Key #{new_i} automatically."
                        )

            elapsed = time.monotonic() - t0

            if resp.thinking and thinking_enabled:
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
                    # Keep RAM lean silently during very long sessions while preserving recent /think items
                    if len(thought_history) > 50:
                        del thought_history[: len(thought_history) - 50]
                # Non-blocking on TTY stream mode: AI immediately continues to tools/replies!
                streamer.start(
                    resp.thinking, mode=cfg.thinking_mode, duration_sec=elapsed, thought_index=t_idx
                )

            if resp.text:
                # Never hold the final reply hostage waiting for the thought ticker to finish!
                if not resp.tool_calls:
                    streamer.release_and_summarize()
                    final_text = resp.text
                    _render_ai_card(resp.text, style, label=f"DYSFUNCTION AI · {model or cfg.provider}")
                else:
                    final_text = resp.text
                    with streamer.pause_for_output():
                        _render_ai_card(resp.text, style, label=f"DYSFUNCTION AI · {model or cfg.provider}")

            if not resp.tool_calls:
                if dialect == "cohere" and resp.raw_content:
                    cohere_messages.append(resp.raw_content)
                elif dialect == "gemini" and resp.raw_content:
                    gemini_contents.append(resp.raw_content)
                elif dialect == "openai" and resp.raw_content:
                    oai_msgs.append(resp.raw_content)
                break

            if dialect == "cohere":
                cohere_messages.append(resp.raw_content)
            elif dialect == "gemini":
                gemini_contents.append(resp.raw_content)
            else:
                oai_msgs.append(resp.raw_content)

            gemini_fn_responses: list[dict[str, Any]] = []
            for tc in resp.tool_calls:
                preview = format_tool_call_preview(tc.name, tc.arguments)
                if streamer.is_active():
                    # Execute the tool RIGHT NOW while thoughts keep streaming live!
                    result, end_flag = execute_tool(tc.name, tc.arguments, cfg)
                else:
                    with Spinner(f"Running {preview}", style=style):
                        result, end_flag = execute_tool(tc.name, tc.arguments, cfg)
                status = style.bright_green("✓") if result.get("ok") else style.red("✗")
                with streamer.pause_for_output():
                    print(f"  {style.yellow('↳')} {style.yellow(preview)}  {status}")
                    if tc.name in ("run_shell_command", "check_command_job", "wait_for_command") and (
                        "returncode" in result or result.get("background") or result.get("job_id")
                    ):
                        _render_terminal_card(result, style)
                    elif tc.name == "search_tool" and result.get("ok"):
                        _render_search_card(result, style)
                    elif tc.name == "inspect_site" and result.get("ok"):
                        _render_site_card(result, style)
                    elif not result.get("ok") and result.get("error"):
                        print(f"      {style.dim(str(result['error'])[:160])}")
                if end_flag:
                    should_exit = True
                    if not resp.text and result.get("farewell"):
                        streamer.release_and_summarize()
                        final_text = str(result["farewell"])
                        _render_ai_card(final_text, style, label="DYSFUNCTION AI · GOODBYE")

                if dialect == "cohere":
                    cohere_messages.append({
                        "role": "tool",
                        "tool_call_id": tc.call_id,
                        "content": json.dumps(result),
                    })
                elif dialect == "gemini":
                    gemini_fn_responses.append({
                        "functionResponse": {
                            "name": tc.name,
                            "response": {"result": result},
                        }
                    })
                else:
                    oai_msgs.append({
                        "role": "tool",
                        "tool_call_id": tc.call_id,
                        "content": json.dumps(result),
                    })

            if dialect == "gemini" and gemini_fn_responses:
                gemini_contents.append({"role": "user", "parts": gemini_fn_responses})

            if should_exit:
                break
    finally:
        streamer.close()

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

    pname = provider_display_name(cfg.provider)
    print(render_section_header(style, f"{__app_name__} AI · by SimplStudios", f"{pname}/{cfg.active_model()} · {format_permissions_summary(cfg.permissions)}"))
    print(f"  {style.dim('Workspace:')} {cwd}  {style.dim('· reports → dysfunc-data/ · cmd: dysfunc')}")
    print(f"  {style.dim('Legend:')}    {style.bright_green('YOU')} · {style.magenta('THOUGHT')} · {style.yellow('TOOL')} · {style.bright_blue('WEB')} · {style.bright_cyan('DYSFUNCTION AI')}")
    print(f"  {style.dim('Thinking:')}  {cfg.thinking_mode}  {style.dim('(/think compact | stream | expanded | off)')}")
    print(f"  {style.dim('Commands:  /search · /inspect · /tavily · /cloudflare · /provider · /keys · /model · /end_convo · /exit')}\n")

    ensure_default_docs()
    cohere_messages: list[dict[str, Any]] = []
    gemini_contents: list[dict[str, Any]] = []
    openai_messages: list[dict[str, Any]] = []
    thought_history: list[dict[str, Any]] = []

    def _reset_histories() -> None:
        cohere_messages.clear()
        gemini_contents.clear()
        openai_messages.clear()
        thought_history.clear()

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
                openai_messages=openai_messages,
            )
            return end_chat
        except (QuotaExhaustedError, RateLimitError, ProviderError) as exc:
            _render_error_card(exc, style)
            if isinstance(exc, (QuotaExhaustedError, RateLimitError)):
                print(
                    f"    {style.bright_green('Tip:')} Add backup keys with {style.cyan('/keys')}, switch with "
                    f"{style.cyan('/provider')}, or run {style.cyan('dysfunc manual')} anytime — zero tokens needed!\n"
                )
            return False

    if initial_prompt:
        print(_render_label_rule(style, "YOU", style.bright_green))
        print(f"  {style.bright_green('│')}  {initial_prompt}")
        print(_render_bottom_rule(style, style.green))
        if _handle_prompt(initial_prompt):
            return 0

    while True:
        try:
            print(_render_label_rule(style, "YOU", style.bright_green))
            user_input = input(f"  {style.bright_green('│')}  ").strip()
            print(_render_bottom_rule(style, style.green))
        except (EOFError, KeyboardInterrupt):
            print(f"\n  {style.dim('Session ended safely.')}")
            break
        if not user_input:
            continue

        if user_input.startswith("/"):
            parts = user_input.split(maxsplit=1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""
            if cmd in ("/end_convo", "/end"):
                active = GLOBAL_JOB_MANAGER.active_jobs()
                if active:
                    print(
                        f"\n  {style.bright_yellow('!')} Ending this conversation will also stop "
                        f"{len(active)} running command process(es):"
                    )
                    for jb in active[:5]:
                        print(f"    {style.dim('•')} {jb['job_id']}: {str(jb['command'])[:64]}")
                    if len(active) > 5:
                        print(f"    {style.dim(f'…and {len(active) - 5} more')}")
                    if not confirm("Stop those running processes and end the conversation?", style, default=True):
                        print(f"  {style.dim('Cancelled — conversation and running command processes are still active.')}\n")
                        continue
                    stopped = GLOBAL_JOB_MANAGER.terminate_all()
                    print(f"  {style.dim(f'Stopped {len(stopped)} running command process(es).')}")
                print(f"\n  {style.bright_green('Have a wonderful day!')}\n")
                return 0
            if cmd in ("/exit", "/quit", "/q"):
                active = GLOBAL_JOB_MANAGER.active_jobs()
                if active:
                    print(
                        f"\n  {style.bright_yellow('!')} Exiting will also stop "
                        f"{len(active)} running command process(es):"
                    )
                    for jb in active[:5]:
                        print(f"    {style.dim('•')} {jb['job_id']}: {str(jb['command'])[:64]}")
                    if len(active) > 5:
                        print(f"    {style.dim(f'…and {len(active) - 5} more')}")
                    if not confirm(f"Stop those processes and end {__app_name__} AI chat?", style, default=True):
                        continue
                    stopped = GLOBAL_JOB_MANAGER.terminate_all()
                    print(f"  {style.dim(f'Stopped {len(stopped)} running command process(es).')}")
                    print(f"\n  {style.bright_green('Have a wonderful day!')}\n")
                    return 0
                if confirm(f"End {__app_name__} AI chat?", style, default=True):
                    print(f"\n  {style.bright_green('Have a wonderful day!')}\n")
                    return 0
                continue
            if cmd == "/help":
                print(
                    f"\n  {style.bold('Slash commands:')}\n"
                    f"    /search <q>    Web search via Tavily (organized results card)\n"
                    f"    /inspect <url> Fetch & inspect readable text from a webpage\n"
                    f"    /tavily        Save or clear your Tavily API key\n"
                    f"    /jobs          View running & recent background shell jobs\n"
                    f"    /provider      Switch provider (Cohere, Gemini, Groq, OpenRouter, Cloudflare, or custom .md)\n"
                    f"    /cloudflare    Set Cloudflare Account ID, scoped API Token & AI Gateway ID (/cf alias)\n"
                    f"    /keys          Manage API key ring & automatic rotation\n"
                    f"    /model         Fetch & select a live model (newest first, searchable)\n"
                    f"    /think [mode]  Toggle thoughts or set: compact | stream | expanded | off\n"
                    f"    /memory [text] View or append to persistent MEMORY.md\n"
                    f"    /prefs [text]  View or append to PREFERENCES.md\n"
                    f"    /workspace     Manage default coding folders (/ws alias)\n"
                    f"    /skills        List built-in & custom agent skills\n"
                    f"    /undo / /redo  Roll back or re-apply last run in workspace\n"
                    f"    /permissions   Toggle Open, Read, Write, Admin permissions\n"
                    f"    /settings      Open full {__app_name__} settings\n"
                    f"    /clear         Reset conversation memory & thoughts\n"
                    f"    /end_convo     End chat immediately; warns & stops running jobs (/end)\n"
                    f"    /exit          Exit AI chat (asks to confirm)\n"
                )
                continue
            if cmd in ("/cloudflare", "/cf"):
                _configure_cloudflare_interactive(cfg, style)
                continue
            if cmd == "/tavily":
                manage_tavily_key_interactive(cfg, style)
                continue
            if cmd == "/search":
                if not arg:
                    print(f"  {style.yellow('!')} Usage: /search <your query>\n")
                else:
                    res = tavily_search(api_key=cfg.active_tavily_key(), query=arg)
                    if res.get("ok"):
                        _render_search_card(res, style)
                    else:
                        print(f"  {style.red('!')} {res.get('error', 'Search failed.')}\n")
                continue
            if cmd == "/inspect":
                if not arg:
                    print(f"  {style.yellow('!')} Usage: /inspect <https://example.com>\n")
                else:
                    res = inspect_site(arg, tavily_api_key=cfg.active_tavily_key())
                    if res.get("ok"):
                        _render_site_card(res, style)
                    else:
                        print(f"  {style.red('!')} {res.get('error', 'Site inspect failed.')}\n")
                continue
            if cmd == "/jobs":
                jobs = GLOBAL_JOB_MANAGER.list_jobs()
                print(render_section_header(style, "Virtual Computer Jobs", f"{len(jobs)} tracked"))
                if not jobs:
                    print(f"  {style.dim('No background command jobs yet.')}\n")
                else:
                    for jb in jobs:
                        st = str(jb.get("status", "")).upper()
                        col = style.bright_yellow if st == "RUNNING" else (style.bright_green if jb.get("returncode") == 0 else style.bright_red)
                        print(f"  {col(jb.get('job_id', '?'))}  {col(st)}  {jb.get('elapsed_sec', 0):.1f}s  {style.dim(str(jb.get('command', ''))[:56])}")
                    print("")
                continue
            if cmd in ("/provider", "/providers"):
                prev_dialect = provider_dialect(cfg.provider)
                select_provider_interactive(cfg, style)
                if provider_dialect(cfg.provider) != prev_dialect:
                    _reset_histories()
                    print(f"  {style.dim('Started a clean turn history for the new provider format.')}\n")
                continue
            if cmd in ("/keys", "/key"):
                manage_keys_interactive(cfg, style, cfg.provider)
                continue
            if cmd in ("/think", "/t"):
                alias = {"dropdown": "compact", "hidden": "off", "disabled": "off"}.get(arg.lower(), arg.lower())
                if alias in ("compact", "stream", "expanded", "off"):
                    cfg.thinking_mode = alias
                    cfg.show_thinking = (alias != "off")
                    save_config(cfg)
                    extra = " (saves tokens too!)" if alias == "off" else ""
                    print(f"  {style.bright_green('✓')} Thinking mode set to {alias}{extra}.\n")
                else:
                    open_thinking_dropdown(thought_history, style, arg=arg)
                continue
            if cmd in ("/memory", "/mem"):
                mp = get_memory_path()
                if arg:
                    prev_s, new_s = update_doc(mp, arg, mode="append")
                    print(f"  {style.bright_green('✓')} Saved to {mp} ({prev_s} B → {new_s} B).\n")
                else:
                    print(render_section_header(style, "MEMORY.md", str(mp)))
                    for line in render_markdown(read_doc(mp) or "(empty)", style, indent="  "):
                        print(line)
                    print(f"\n  {style.dim('Tip: `/memory <note>` appends a fact, or just tell the AI to remember it.')}\n")
                continue
            if cmd in ("/prefs", "/preferences"):
                pp = get_preferences_path()
                if arg:
                    prev_s, new_s = update_doc(pp, arg, mode="append")
                    print(f"  {style.bright_green('✓')} Saved to {pp} ({prev_s} B → {new_s} B).\n")
                else:
                    print(render_section_header(style, "PREFERENCES.md", str(pp)))
                    for line in render_markdown(read_doc(pp) or "(empty)", style, indent="  "):
                        print(line)
                    print(f"\n  {style.dim('Tip: `/prefs <rule>` updates how the AI talks & behaves.')}\n")
                continue
            if cmd in ("/workspace", "/ws"):
                configure_workspace_interactive(cfg, style)
                if cfg.default_workspace and Path(cfg.default_workspace).exists():
                    cwd = Path(cfg.default_workspace).resolve()
                    print(f"  {style.dim('Active workspace:')} {cwd}\n")
                continue
            if cmd == "/skills":
                print(render_section_header(style, "DysFunction AI Agent Skills", "built-in + custom skills/"))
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
                prev_dialect = provider_dialect(cfg.provider)
                cfg = configure_ai_interactive(cfg, style)
                if provider_dialect(cfg.provider) != prev_dialect:
                    _reset_histories()
                    print(f"  {style.dim('Started a clean turn history for the new provider format.')}\n")
                continue
            if cmd == "/clear":
                _reset_histories()
                print(f"  {style.dim('Conversation context & thought history cleared.')}\n")
                continue

        if _handle_prompt(user_input):
            return 0

    return 0
