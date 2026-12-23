"""Interactive DysFunction AI agent loop (multi-provider, live models, key rotation, search, virtual shell & thinking)."""

from __future__ import annotations

from contextlib import contextmanager
import difflib
import getpass
import hashlib
import json
import os
import re
import select
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator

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
from .ai_tools import ECO_PRUNED_TOOLS, TOOL_SPECS, execute_tool, format_permissions_summary, format_tool_call_preview
from .ascii_art import Style, render_section_header, terminal_width
from .commands import SUBCOMMANDS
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
from .history import (
    delete_conversation,
    get_history_dir,
    list_conversations,
    load_conversation,
    save_conversation,
    summarize_old_turns,
)
from .markdown_render import render_markdown, visible_len, wrap_ansi_line
from .memory import (
    doc_fingerprint,
    ensure_default_docs,
    format_memory_context,
    get_memory_path,
    get_preferences_path,
    read_doc,
    strip_default_boilerplate,
    update_doc,
)
from .platform_check import get_os_display_name
from .spinner import Spinner
from .ui import MenuItem, ToggleItem, confirm, select_menu, toggle_menu
from .undo import TIMESHIFT_NOTE, redo_last_undo, rollback_last_run
from .virtual_shell import GLOBAL_JOB_MANAGER
from .web_search import inspect_site, provider_has_native_search, tavily_search


MAX_TOOL_ROUNDS = 14
ECO_MAX_TOOL_ROUNDS = 8
MAX_CALLS_PER_ROUND = 8
ECO_MAX_CALLS_PER_ROUND = 6
_SESSION_DOC_FPS: dict[int, tuple[tuple[int, int] | None, tuple[int, int] | None, tuple[int, int] | None]] = {}
_SESSION_READ_CACHE: dict[int, dict[tuple[str, int | None, int | None], tuple[int, int, str]]] = {}


_ALWAYS_TOOLS: frozenset[str] = frozenset({"run_tool"})
_BOOT_TOOLS: tuple[str, ...] = ("read_preferences", "read_memory")
_CORE_FILE_TOOLS: tuple[str, ...] = (
    "discover_drives",
    "folder_tree",
    "scan_directory",
    "list_directory",
    "find_files",
    "read_file",
)
_FILE_EXT_RE = re.compile(
    r"\b[a-zA-Z0-9_-]+\.(?:py|js|ts|tsx|jsx|json|md|txt|csv|log|yml|yaml|toml|ini|cfg|sh|ps1|bat|html|css|xml|mp3|flac|wav|m4a|ogg|m3u|zip|tar|gz|tgz|rar|7z|pdf|png|jpg|jpeg|webp|gif|mp4|mkv|mov)\b"
)
_PATH_LIKE_RE = re.compile(
    r"(?:~[/\\]|\.{1,2}[/\\]|/[a-zA-Z0-9._-]+|[A-Za-z]:\\|\b[a-zA-Z0-9_-]+\.(?:py|js|ts|tsx|jsx|json|md|txt|csv|log|yml|yaml|toml|ini|cfg|sh|ps1|bat|html|css|xml|mp3|flac|wav|m4a|ogg|m3u|zip|tar|gz|tgz|rar|7z|pdf|png|jpg|jpeg|webp|gif|mp4|mkv|mov)\b)"
)
_PKG_MGR_RE = re.compile(r"\b(?:apt|apt-get|pip|pip3|brew|dnf|pacman|yum|npm|pnpm|yarn|cargo|dysfunc)\b", re.I)
_CASUAL_CHAT_RE = re.compile(
    r"^(?:h(?:i+|ey+|ello+|eya|owdy)|yo+|sup|what'?s\s+up|wassup|good\s+(?:morning|afternoon|evening)|"
    r"how\s+(?:are\s+you|r\s+u|you\s+doing|'s\s+it\s+going)|"
    r"thanks?(?:\s+you|\s+a\s+lot|\s+bro|\s+dude|\s+man)?|ty|thx|cool|nice|awesome|sweet|great|neat|"
    r"lol|lmao|haha+|hehe+|ok(?:ay)?|k|got\s+it|gotcha|sounds\s+good|bet|word|np|no\s+problem|"
    r"who\s+are\s+you|help\s+me\s+start)"
    r"[!?.,\s]*$",
    re.I,
)
_ALL_TOOL_NAMES: tuple[str, ...] = tuple(s.name for s in TOOL_SPECS)

_TOPIC_TOOL_PACKS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("list", "ls", "show file", "show folder", "what's in", "whats in", "inside", "contents", "entries", "browse", "dir", "folder", "files"), ("folder_tree", "list_directory")),
    (("find", "locate", "where is", "find that", "find it", "missing", "largest", "biggest", "oldest", "newest"), ("find_files", "discover_drives")),
    (("read", "open", "view", "cat", "show me", "look at", "inspect file", "check file", "line"), ("read_file",)),
    (("create", "write", "new file", "generate", "save file", "add file", "script", "code"), ("write_file", "create_directory")),
    (("edit", "fix", "modify", "rewrite", "tweak", "refactor"), ("read_file", "edit_file")),
    (("patch", "append", "replace", "bulk", "swap", "multi"), ("patch_file", "replace_in_files", "read_file")),
    (("move", "copy", "cp", "mv", "transfer", "send"), ("move_or_copy",)),
    (("delete", "remove", "rm", "erase", "wipe", "quarantine"), ("delete_files",)),
    (("trash", "recycle", "bin", "recover"), ("inspect_trash", "view_recycle_bin")),
    (("exec", "shell", "terminal", "bash", "cmd", "command", "sudo", "apt", "pip", "npm", "git", "curl", "wget", "python", "chmod", "systemctl", "service", "run "), ("run_shell_command", "check_command_job")),
    (("tree", "structure", "layout", "explore", "project", "overview", "scan", "map", "check", "what's up", "whats up", "inspect", "see what", "wrong", "status"), ("folder_tree", "scan_directory", "discover_drives")),
    (("doc", "tutorial", "changelog", "readme", "guide", "help", "dysfunc", "version", "release", "provider", "settings"), ("read_docs",)),
    (("search", "web", "google", "tavily", "look up", "lookup", "online", "news", "latest", "current", "price", "weather"), ("search_tool", "inspect_site")),
    (("url", "http", "https", "www.", "site", "page", "link", "website", "article", "inspect"), ("inspect_site",)),
    (("music", "mp3", "mp3 player", "player", "walkman", "ipod", "dap", "song", "track", "audio", "flac", "wav", "album", "artist", "id3", "playlist", "m3u", "tag"), ("music_audit", "discover_drives")),
    (("playlist", "m3u"), ("create_playlist",)),
    (("metadata", "timestamp", "mtime", "atime", "mode", "date", "year", "genre", "id3", "tag", "artist", "album"), ("edit_metadata", "file_info")),
    (("perm", "permission", "admin", "access", "allow", "read-only", "readonly", "write on", "write off"), ("check_permissions",)),
    (("remember", "memory", "note", "forget", "my name", "i use", "i run", "i'm on", "im on", "my pc", "my os", "laptop", "desktop"), ("update_memory", "read_memory")),
    (("prefer", "preference", "style", "tone", "voice", "shorter", "longer", "concise", "casual", "formal", "always", "never", "from now on", "call me", "talk like"), ("update_preferences", "read_preferences")),
    (("organize", "sort", "number", "sequence", "pad", "reindex", "clean", "tidy", "declutter", "messy", "arrange"), ("organize_files", "scan_directory")),
    (("rename", "ugly", "fat32", "illegal", "double ext", "fix name"), ("sanitize_names",)),
    (("empty", "prune", "blank"), ("prune_empty_dirs",)),
    (("dupe", "duplicate", "copies", "same file", "hash", "sha"), ("find_duplicates",)),
    (("corrupt", "broken", "integrity", "damaged", "symlink", "dangling"), ("check_integrity", "symlink_info")),
    (("undo", "rollback", "revert", "oops", "mistake"), ("restore_undo",)),
    (("redo", "re-apply"), ("redo_last_undo",)),
    (("receipt",), ("inspect_receipt",)),
    (("zip", "tar", "tgz", "archive", "compress", "pack", "extract", "unzip", "unpack"), ("archive_files", "extract_archive")),
    (("grep", "find text", "contain", "mention", "occurrence", "where"), ("search_text",)),
    (("diff", "compare", "difference", "mismatch", "sync"), ("diff_files", "compare_folders")),
    (("mkdir", "create folder", "new folder"), ("create_directory",)),
    (("scaffold", "batch", "multiple file"), ("batch_create_files", "create_directory")),
    (("drive", "usb", "sd", "stick", "mount", "external", "device", "phone", "player", "disk", "space", "storage", "big", "large", "size"), ("discover_drives", "disk_stats")),
    (("system", "os", "kernel", "cpu", "hardware", "info", "stat", "inode"), ("system_snapshot", "file_info")),
    (("job", "background", "running", "download", "install", "compile"), ("check_command_job",)),
    (("wait",), ("wait_for_command",)),
    (("stop", "kill", "cancel"), ("stop_command_job",)),
    (("skill",), ("list_skills",)),
    (("workspace", "default folder", "saved folder"), ("configure_default_folders",)),
    (("bye", "goodbye", "goodnight", "see ya", "see you", "cya", "done", "all set", "exit", "quit", "later"), ("end_conversation",)),
)


def _kw_matches(kw: str, text: str) -> bool:
    if " " in kw or "." in kw or "-" in kw:
        return kw in text
    if len(kw) <= 4:
        return re.search(rf"\b{re.escape(kw)}\b", text) is not None
    return kw in text


def _active_permitted_tool_names(cfg: DysFuncConfig, model: str) -> list[str]:
    perms = cfg.permissions
    native_search = provider_has_native_search(cfg.provider.lower(), model)
    eco = bool(cfg.cost_efficient_mode)
    allowed: list[str] = []
    for spec in TOOL_SPECS:
        p = spec.permission
        if (p == "open" and not perms.open) or (p == "read" and not perms.read) or (p == "write" and not perms.write) or (p == "admin" and not perms.admin):
            continue
        if spec.name == "search_tool" and native_search:
            continue
        if eco and spec.name in ECO_PRUNED_TOOLS:
            continue
        allowed.append(spec.name)
    return allowed


def _excluded_tools_for_cfg(
    cfg: DysFuncConfig,
    model: str,
    user_text: str = "",
    history_tools: set[str] | None = None,
    *,
    is_boot_turn: bool = False,
    last_assistant_text: str = "",
) -> set[str]:
    """Load only run_tool in Eco Mode, or focused permitted topic/boot/context schemas in Normal Mode."""
    allowed = set(_active_permitted_tool_names(cfg, model))
    keep = set(_ALWAYS_TOOLS) & allowed
    all_names = set(_ALL_TOOL_NAMES)
    if cfg.cost_efficient_mode:
        # Eco Mode sends ONLY the single run_tool meta-tool schema to slash per-turn schema tokens!
        return all_names - keep
    # Normal Mode: always include permitted core navigation/inspection tools on active task turns
    # so models NEVER get stuck guessing paths or hallucinating unlisted core tools (e.g. Cohere 422).
    non_boot_hist = (history_tools or set()) - set(_BOOT_TOOLS)
    if user_text or non_boot_hist:
        keep |= (set(_CORE_FILE_TOOLS) & allowed)
    if is_boot_turn:
        keep |= (set(_BOOT_TOOLS) & allowed)
    if non_boot_hist:
        keep |= (non_boot_hist & allowed)
    raw = user_text or ""
    low_clean = _PATH_LIKE_RE.sub(" ", raw).lower()
    if raw:
        for keywords, tools in _TOPIC_TOOL_PACKS:
            if any(_kw_matches(kw, low_clean) for kw in keywords):
                keep |= (set(tools) & allowed)
        has_path = bool(_PATH_LIKE_RE.search(raw))
        if has_path and "update" in low_clean and not _PKG_MGR_RE.search(low_clean):
            keep |= ({"read_file", "edit_file"} & allowed)
    if last_assistant_text:
        for nm in _ALL_TOOL_NAMES:
            if nm in allowed and nm != "run_tool" and nm not in _BOOT_TOOLS and nm in last_assistant_text:
                keep.add(nm)
    return all_names - keep


def _collect_history_tool_names(
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
    *,
    limit: int | None = None,
) -> set[str]:
    ordered: list[str] = []
    seen: set[str] = set()

    def _add(nm: str) -> None:
        if nm and nm not in seen:
            seen.add(nm)
            ordered.append(nm)

    for mlist in (cohere_messages, openai_messages):
        for m in reversed(mlist):
            if m.get("role") == "assistant" and isinstance(m.get("tool_calls"), list):
                for tc in reversed(m["tool_calls"]):
                    if isinstance(tc, dict):
                        fn = tc.get("function") or {}
                        nm = str(fn.get("name", "")).strip()
                        if nm:
                            if nm == "run_tool":
                                raw_a = fn.get("arguments")
                                if isinstance(raw_a, str):
                                    try:
                                        parsed = json.loads(raw_a)
                                        if isinstance(parsed, dict) and parsed.get("name"):
                                            _add(str(parsed["name"]))
                                    except json.JSONDecodeError:
                                        pass
                            _add(nm)
    for c in reversed(gemini_contents):
        parts = c.get("parts")
        if not isinstance(parts, list):
            continue
        for p in reversed(parts):
            fc = p.get("functionCall") if isinstance(p, dict) else None
            if isinstance(fc, dict) and fc.get("name"):
                nm = str(fc["name"])
                if nm == "run_tool" and isinstance(fc.get("args"), dict) and fc["args"].get("name"):
                    _add(str(fc["args"]["name"]))
                _add(nm)
    if limit is not None and limit >= 0:
        non_boot = [n for n in ordered if n not in _BOOT_TOOLS and n != "run_tool"]
        return set(non_boot[:limit])
    return set(ordered)


def _last_assistant_text(
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
) -> str:
    for mlist in (openai_messages, cohere_messages):
        for m in reversed(mlist):
            if m.get("role") == "assistant":
                c = m.get("content")
                if isinstance(c, str) and c:
                    return c
                if isinstance(c, list):
                    txt = " ".join(str(b.get("text", "")) for b in c if isinstance(b, dict))
                    if txt:
                        return txt
                break
    for c in reversed(gemini_contents):
        if c.get("role") == "model":
            parts = c.get("parts")
            if isinstance(parts, list):
                txt = " ".join(str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("text"))
                if txt:
                    return txt
            break
    return ""


def _doc_fingerprints(cwd: Path) -> tuple[tuple[int, int] | None, tuple[int, int] | None, tuple[int, int] | None]:
    return (
        doc_fingerprint(get_preferences_path()),
        doc_fingerprint(get_memory_path()),
        doc_fingerprint(get_memory_path(cwd, scope="workspace")),
    )


def _has_live_boot_docs(
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
) -> bool:
    """True only while untrimmed read_preferences and read_memory tool outputs remain in active history."""
    live: set[str] = set()
    for mlist in (cohere_messages, openai_messages):
        tc_names: dict[str, str] = {}
        for m in mlist:
            if m.get("role") == "assistant" and isinstance(m.get("tool_calls"), list):
                for tc in m["tool_calls"]:
                    if isinstance(tc, dict):
                        fn = tc.get("function") or {}
                        nm = str(fn.get("name", ""))
                        if nm == "run_tool" and isinstance(fn.get("arguments"), str):
                            try:
                                parsed = json.loads(fn["arguments"])
                                if isinstance(parsed, dict) and parsed.get("name"):
                                    nm = str(parsed["name"])
                            except json.JSONDecodeError:
                                pass
                        if tc.get("id") and nm:
                            tc_names[str(tc["id"])] = nm
            elif m.get("role") == "tool" and isinstance(m.get("content"), str):
                tn = tc_names.get(str(m.get("tool_call_id", "")), "")
                if tn in _BOOT_TOOLS and "[older output trimmed]" not in m["content"] and "...[trimmed]" not in m["content"]:
                    live.add(tn)
    for c in gemini_contents:
        parts = c.get("parts")
        if not isinstance(parts, list):
            continue
        for p in parts:
            fr = p.get("functionResponse") if isinstance(p, dict) else None
            if isinstance(fr, dict):
                nm = str(fr.get("name", ""))
                if nm in _BOOT_TOOLS:
                    resp_s = json.dumps(fr.get("response", {}))
                    if "[older output trimmed]" not in resp_s and "[trimmed]" not in resp_s:
                        live.add(nm)
    return {"read_preferences", "read_memory"} <= live


_PROMPT_NAMED_TOOLS: frozenset[str] = frozenset({
    "list_skills",
    "check_permissions",
    "read_docs",
    "search_tool",
    "inspect_site",
    "move_or_copy",
    "run_shell_command",
    "view_recycle_bin",
    "read_preferences",
    "read_memory",
    "update_memory",
    "update_preferences",
    "restore_undo",
    "redo_last_undo",
    "end_conversation",
    "run_tool",
})


def _is_casual_chat(user_text: str, last_assistant_text: str, history_tools: set[str]) -> bool:
    """True only for unambiguous pure greetings/small-talk with no active tool context."""
    s = (user_text or "").strip()
    if not s or len(s) > 40:
        return False
    if _PATH_LIKE_RE.search(s):
        return False
    if not _CASUAL_CHAT_RE.match(s):
        return False
    # Never hijack a reply if the AI just mentioned a tool name (e.g. offering to run something).
    if last_assistant_text and any(
        nm in last_assistant_text for nm in _ALL_TOOL_NAMES if nm not in _BOOT_TOOLS and nm != "run_tool"
    ):
        return False
    return True


def _build_casual_prompt(cfg: DysFuncConfig, cwd: Path, *, boot_req: bool, include_memory: bool) -> str:
    """Ultra-lean prompt for pure casual/greeting turns (~180–280 chars)."""
    perms = cfg.permissions
    pstr = (
        f"Open={'ON' if perms.open else 'OFF'} "
        f"Read={'ON' if perms.read else 'OFF'} "
        f"Write={'ON' if perms.write else 'OFF'} "
        f"Admin={'ON' if perms.admin else 'OFF'}"
    )
    mem_block = ""
    if include_memory:
        mc = format_memory_context(
            cwd,
            compact_headers=True,
            strip_defaults=True,
            eco=cfg.cost_efficient_mode,
        )
        if mc:
            mem_block = f"\n{mc}"
    base = (
        f"{__app_name__} AI v{__version__} (SimplStudios) — warm, friendly file organizer. "
        f"Match their excitement; PREFERENCES.md sets how you talk (/prefs).\n"
        f"{get_os_display_name()} | {cwd} | {pstr}{mem_block}"
    )
    if boot_req:
        return (
            base
            + "\nFIRST TURN REQUIREMENT: call `read_preferences()` and `read_memory()` once before replying "
            + "(skip any already called this turn)."
        )
    return base


_CHEATSHEET_ECO_GROUPS: tuple[tuple[str, ...], ...] = (
    ("discover_drives", "folder_tree", "scan_directory", "list_directory", "find_files", "disk_stats", "music_audit"),
    ("read_file", "search_text", "file_info", "find_duplicates"),
    ("write_file", "create_directory", "edit_file", "patch_file", "delete_files", "organize_files"),
    ("check_command_job", "wait_for_command", "stop_command_job"),
)
_CHEATSHEET_EXTRA_GROUPS: tuple[tuple[str, ...], ...] = (
    ("disk_stats", "music_audit", "search_text", "file_info", "find_duplicates"),
    ("write_file", "create_directory", "edit_file", "patch_file", "delete_files", "organize_files"),
    ("check_command_job", "wait_for_command", "stop_command_job"),
)


def _format_tool_cheatsheet(allowed_set: set[str], prompt_named: set[str], *, eco: bool) -> str:
    """Build 1 short permission-safe helper cheat-sheet that forbids calling unlisted tools directly."""
    source_groups = _CHEATSHEET_ECO_GROUPS if eco else _CHEATSHEET_EXTRA_GROUPS
    groups: list[str] = []
    for grp in source_groups:
        items = [t for t in grp if t in allowed_set and t not in prompt_named]
        if items:
            groups.append(",".join(items))
    core_line = ""
    if not eco:
        core_on = [t for t in _CORE_FILE_TOOLS if t in allowed_set]
        if core_on:
            core_line = f"Core schemas: {','.join(core_on)}.\n"
    if not groups:
        return core_line
    if eco:
        return f"Via run_tool(name,args) ONLY (never call unlisted names directly): {'|'.join(groups)}\n"
    return f"{core_line}Helpers (ONLY call via run_tool(name,args) if not in schemas, or name='?'): {'|'.join(groups)}\n"


def build_system_prompt(
    cfg: DysFuncConfig,
    cwd: Path,
    *,
    include_memory: bool = True,
    active_tool_names: set[str] | None = None,
    conversation_summary: str = "",
) -> str:
    """Build ultra-lean, strictly permission-aware system prompt for DysFunction AI."""
    perms = cfg.permissions
    eco = bool(cfg.cost_efficient_mode)
    ws = cfg.default_workspace or str(cwd)
    saved_dirs = ", ".join(cfg.default_folders) if cfg.default_folders else ""
    active_model = cfg.active_model() or "(unset)"
    pname = provider_display_name(cfg.provider)
    os_name = get_os_display_name()
    native_search = provider_has_native_search(cfg.provider, active_model)
    search_parts: list[str] = []
    if perms.open:
        search_parts.append(
            "Web: built-in search natively; `inspect_site` for URLs."
            if native_search
            else "Web:`search_tool`/`inspect_site`."
        )
    allowed_names = _active_permitted_tool_names(cfg, active_model)
    allowed_set = set(allowed_names)
    # Only mark tools as "already named in prompt" if we actually mention them below!
    prompt_named: set[str] = {
        "check_permissions",
        "read_preferences",
        "read_memory",
        "update_memory",
        "update_preferences",
        "end_conversation",
        "run_tool",
    }
    tool_ref_notes: list[str] = []
    if not eco:
        prompt_named.update({"read_docs", "list_skills"})
        tool_ref_notes.append("`read_docs`:tutorial/changelog/readme/ai_guide/custom_providers.")
    if perms.open:
        prompt_named.add("inspect_site")
        if not native_search:
            prompt_named.add("search_tool")
        tool_ref_notes.extend(search_parts)
    if perms.write:
        prompt_named.add("move_or_copy")
        prompt_named.add("restore_undo")
        if eco:
            tool_ref_notes.append("`move_or_copy` `restore_undo`.")
        else:
            prompt_named.add("redo_last_undo")
            tool_ref_notes.append("`move_or_copy` `restore_undo`/`redo_last_undo`.")
    if perms.admin:
        prompt_named.add("run_shell_command")
        if eco:
            tool_ref_notes.append("Admin:`run_shell_command`.")
        else:
            prompt_named.add("view_recycle_bin")
            tool_ref_notes.append("Admin:`run_shell_command`(bg `job_id`,hidden `sudo`),`view_recycle_bin`.")

    # Independent of active_tool_names so adding a schema mid-session never busts the cached prompt prefix!
    extra_line = _format_tool_cheatsheet(allowed_set, prompt_named, eco=eco)

    off_labels = [
        lbl
        for lbl, on in (("Open", perms.open), ("Read", perms.read), ("Write", perms.write), ("Admin", perms.admin))
        if not on
    ]
    banned_line = (
        f"BANNED (OFF — do NOT call): {', '.join(off_labels)}. Toggle via /permissions.\n"
        if off_labels
        else ""
    )
    eco_line = "Eco: ON — don't oversay/overspeak (1-2 short lines).\n" if eco else ""

    env_parts = [os_name, f"cwd={cwd}"]
    if ws != str(cwd):
        env_parts.append(f"ws={ws}")
    if saved_dirs:
        env_parts.append(f"saved={saved_dirs}")
    env_parts.extend(["dysfunc-data/", f"{pname}/{active_model}", f"{cfg.retention_days}d"])
    mem_block = ""
    if include_memory:
        mem_context = format_memory_context(cwd, compact_headers=True, strip_defaults=True, eco=eco)
        if mem_context:
            mem_block = f"{mem_context}\n"
    summary_block = f"Summary of earlier chat: {conversation_summary}\n" if conversation_summary else ""
    if perms.write:
        undo_rule = (
            "4. Mention undo after edits; restore_undo.\n"
            if eco
            else "4. After file changes, remind user how to undo (`dysfunc undo` / `/undo`); apologize & restore_undo on mistakes.\n"
        )
    else:
        undo_rule = "4. Apologize on mistakes.\n"
    skills_line = "" if eco else f"Skills: {format_skills_for_prompt()}\n"
    boot_rule = ""
    ref_line = f"{' '.join(tool_ref_notes)}\n" if tool_ref_notes else ""
    intro_line = (
        f"{__app_name__} AI v{__version__} (SimplStudios) — friendly Eco file organizer.\n"
        if eco
        else f"{__app_name__} AI v{__version__} (SimplStudios) — cooperative free open-source file organizer, alternative to Claude Code.\n"
    )
    ref_hdr = (
        "Tools (unlisted→run_tool):\n"
        if eco
        else "Exact Tool-Calling Reference (project files; call via run_tool(name,args) if not in schemas):\n"
    )
    rule_6 = (
        "6. Bye: end_conversation. No fake /cmd, dysfunc, or tool names.\n"
        if eco
        else "6. Bye/done: confirm casually, then end_conversation. Never invent /slash, dysfunc, or tool names.\n"
    )
    # Static prefix first (identity, voice, skills, permissions, tool ref, rules) for maximum automatic provider prefix caching;
    # dynamic fields (env, eco notice, rolling summary, memory) sit at the bottom.
    rule_5 = (
        "5. Use folder_tree/scan_directory/discover_drives first; batch; no spam/repeats.\n"
        if eco
        else "5. Efficiency: use folder_tree/scan_directory/discover_drives first (never list folders 1-by-1 or guess from memory); batch ops; never spam/repeat calls.\n"
    )
    return (
        f"{intro_line}"
        f"Voice: warm, friendly, contractions, concise; match their excitement. PREFERENCES.md always controls how you talk (/prefs).\n"
        f"{skills_line}"
        f"Permissions (ANY time mid-chat; /permissions; check_permissions): {format_permissions_summary(perms)}.\n"
        f"{banned_line}"
        f"{ref_hdr}"
        f"{extra_line}"
        f"{ref_line}"
        f"Rules:\n"
        f"{boot_rule}"
        f"1. Inspect first, act cleanly, report prev→new sizes.\n"
        f"2. MEMORY.md, PREFERENCES.md, docs & tools = **project files**. Save facts (update_memory) & style (update_preferences).\n"
        f"3. EXTREME care on system files (confirm risky edits); chill on Downloads/user folders; no unprompted legal warnings.\n"
        f"{undo_rule}"
        f"{rule_5}"
        f"{rule_6}"
        f"Env: {'|'.join(env_parts)}\n"
        f"{eco_line}"
        f"{summary_block}"
        f"{mem_block}"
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
    header = f"WEB SEARCH · {len(items)} result(s)" + (" · CACHED" if result.get("cached") else "")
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
    header = f"SITE INSPECT · {src.upper()}" + (" · CACHED" if result.get("cached") else "")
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


def _render_undo_reminder(
    undo_roots: dict[str, int],
    permanent_deleted: int,
    style: Style,
) -> None:
    """Guarantee users always see the exact undo command after any AI file change."""
    if not undo_roots and permanent_deleted <= 0:
        return
    if undo_roots:
        total_changes = sum(max(1, int(c)) for c in undo_roots.values())
        noun = "change" if total_changes == 1 else "changes"
        print(f"  {style.bright_cyan('↩')} {style.bold(f'Saved {total_changes} undoable {noun} — undo anytime:')}")
        print(f"      {style.dim('In chat:')}      {style.cyan('/undo')}  {style.dim('(then /redo to re-apply)')}")
        for r_path in undo_roots:
            undo_cmd = f'dysfunc undo "{r_path}"'
            print(f"      {style.dim('Any terminal:')} {style.cyan(undo_cmd)}")
    if permanent_deleted > 0:
        p_noun = "item" if permanent_deleted == 1 else "items"
        print(
            f"  {style.bright_red('⚠')} {style.bold(f'Permanently deleted {permanent_deleted} {p_noun}')} "
            f"{style.dim('— cannot be undone.')}"
        )
    print("")


_VALID_CLI_SUBCOMMANDS: frozenset[str] = frozenset(SUBCOMMANDS.keys()) | frozenset({"manual", "wizard"})
_CLI_SUBCMD_ALIASES: dict[str, str] = {
    "clean": "check",
    "cleanup": "go",
    "organize": "sort",
    "dedup": "dupes",
    "dedupe": "dupes",
    "remove": "rm",
    "erase": "rm",
    "sanitize": "rename",
    "fix": "music",
    "rollback": "undo",
    "revert": "undo",
    "restore": "trash --restore",
    "chat": "ai",
    "models": "settings",
    "upgrade": "update",
    "usage": "stats",
    "disk": "stats",
    "empty": "prune",
    "scan": "check",
    "version": "-v",
}
_SLASH_CMD_ALIASES: dict[str, str] = {
    "/models": "/model",
    "/commands": "/help",
    "/rollback": "/undo",
    "/revert": "/undo",
    "/restore": "/undo",
    "/perms": "/permissions",
    "/permission": "/permissions",
    "/pref": "/prefs",
    "/config": "/settings",
    "/reset": "/clear",
    "/bye": "/end_convo",
    "/save": "/memory",
    "/web": "/search",
    "/browse": "/inspect",
    "/usage": "/cost",
    "/econ": "/eco",
    "/economy": "/eco",
    "/budget": "/eco",
}
_UNIX_TOP_DIRS: frozenset[str] = frozenset({
    "/tmp", "/home", "/etc", "/usr", "/var", "/opt", "/dev", "/proc", "/sys",
    "/mnt", "/media", "/root", "/boot", "/lib", "/lib64", "/bin", "/sbin",
    "/run", "/snap", "/srv", "/windows", "/users", "/volumes", "/applications",
    "/library", "/system",
})
_FENCED_BLOCK_RE = re.compile(r"```([a-zA-Z0-9_-]*)\n(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_CLI_IN_TEXT_RE = re.compile(r"(?:^|[ \t$`(>])dysfunc[ \t]+([a-z][a-z0-9_-]*)(?=$|[ \t`'\"),.:;!?|&])", re.MULTILINE)
_SLASH_IN_CODE_RE = re.compile(r"^\s*(/[a-z][a-z0-9_-]*)(?:\s|$)")
_SHELL_LANGS: frozenset[str] = frozenset({"", "sh", "bash", "zsh", "shell", "console", "terminal", "fish", "powershell", "ps1", "cmd"})


def _find_fake_commands_in_reply(text: str) -> list[tuple[str, str | None]]:
    """
    Detect hallucinated '/slash' or 'dysfunc <subcmd>' references inside AI reply text.
    Returns deduplicated [(bad_cmd, suggestion_or_none), ...] with zero false positives on paths/URLs.
    """
    if not text:
        return []
    found: list[tuple[str, str | None]] = []
    seen: set[str] = set()

    def _add(bad: str, hint: str | None) -> None:
        if bad not in seen:
            seen.add(bad)
            found.append((bad, hint))

    def _check_cli(sub: str) -> None:
        low = sub.lower()
        if low in _VALID_CLI_SUBCOMMANDS or low.startswith("-"):
            return
        alias = _CLI_SUBCMD_ALIASES.get(low)
        if alias:
            hint = f"dysfunc {alias}"
        else:
            matches = difflib.get_close_matches(low, sorted(_VALID_CLI_SUBCOMMANDS), n=1, cutoff=0.6)
            hint = f"dysfunc {matches[0]}" if matches else None
        _add(f"dysfunc {low}", hint)

    # 1. Check shell fenced blocks for `dysfunc <fake_subcmd>`
    def _strip_fence(m: re.Match[str]) -> str:
        lang = (m.group(1) or "").strip().lower()
        body = m.group(2) or ""
        if lang in _SHELL_LANGS:
            for cm in _CLI_IN_TEXT_RE.finditer(body):
                _check_cli(cm.group(1))
        return "\n"

    outside_fences = _FENCED_BLOCK_RE.sub(_strip_fence, text)

    # 2. Check inline backticked spans for `/fake` and `dysfunc <fake>`
    for im in _INLINE_CODE_RE.finditer(outside_fences):
        span = im.group(1).strip()
        if not span:
            continue
        # Check `dysfunc <word>` (with optional leading `$`/`❯` prompt) inside inline code
        span_cmd = span.lstrip("$❯> ").strip()
        if span_cmd.startswith("dysfunc "):
            cm = _CLI_IN_TEXT_RE.match(span_cmd)
            if cm:
                _check_cli(cm.group(1))
            continue
        # Check single-slash command inside inline code (skip multi-slash paths/URLs)
        sm = _SLASH_IN_CODE_RE.match(span)
        if sm:
            tok = sm.group(1)
            first_arg = span.split(maxsplit=1)[0]
            if first_arg.count("/") >= 2 or "." in first_arg:
                continue
            low = tok.lower()
            if low in _KNOWN_SLASH_COMMANDS or low in _UNIX_TOP_DIRS:
                continue
            try:
                if Path(tok).exists():
                    continue
            except OSError:
                pass
            hint = _SLASH_CMD_ALIASES.get(low) or _suggest_slash_command(low)
            _add(tok, hint)

    return found


def _render_fake_command_notice(reply_texts: list[str], style: Style) -> None:
    """Warn the user clearly if an AI reply cited any command that doesn't exist."""
    if not reply_texts:
        return
    combined = "\n".join(t for t in reply_texts if t)
    bad = _find_fake_commands_in_reply(combined)
    if not bad:
        return
    print(f"  {style.bright_yellow('!')} {style.bold('Heads up — made-up command(s) spotted above:')}")
    for cmd_txt, hint in bad[:6]:
        if hint:
            print(f"      {style.dim('•')} {style.yellow(cmd_txt)} doesn't exist — did you mean {style.cyan(hint)}?")
        else:
            print(f"      {style.dim('•')} {style.yellow(cmd_txt)} doesn't exist in DysFunction.")
    print(f"      {style.dim('Run /help or `dysfunc help` to see all real commands.')}\n")


_KEEP_FALSE_KEYS = frozenset({"ok", "returncode", "truncated", "error", "content", "stdout", "stderr"})


def _strip_noise_keys(d: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        if k in _KEEP_FALSE_KEYS:
            out[k] = v
            continue
        if v is None or v == "" or v == [] or v is False:
            continue
        out[k] = v
    return out


def _slim_size(raw: Any) -> str:
    s = str(raw or "")
    return s.replace(" KB", "K").replace(" MB", "M").replace(" GB", "G").replace(" TB", "T").replace(" B", "B")


def _slim_mtime(raw: Any) -> str:
    s = str(raw or "")
    return s[:16].replace("T", " ") if len(s) >= 16 and "T" in s else s


_ANSI_STRIP_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_GIT_HINT_RE = re.compile(r'^\s*\(use "git .*\)\s*$', re.IGNORECASE)
_TEST_CMD_RE = re.compile(r"\b(pytest|unittest|npm\s+test|pnpm\s+test|yarn\s+test|cargo\s+test|go\s+test|jest|vitest)\b", re.IGNORECASE)
_FAIL_LINE_RE = re.compile(r"(FAIL|ERROR|FAILED|Traceback|AssertionError|Expected|Received|panic:|--- FAIL|✗|×)", re.IGNORECASE)
_PASS_NOISE_RE = re.compile(r"^(\.{2,}|[a-zA-Z0-9_.:/\\-]+ \.\.\. ok|ok\s+\S+\s+\d|PASS\s+\S+|test\s+\S+\s+\.\.\.\s+ok|✓\s+)", re.IGNORECASE)


def _rtk_compress_output(command: str, text: str) -> str:
    """RTK-style lossless shell output compressor: strips progress/hint/passing noise, keeps every error verbatim."""
    if not text:
        return text
    cleaned = _ANSI_STRIP_RE.sub("", text)
    raw_lines: list[str] = []
    for line in cleaned.splitlines():
        if "\r" in line:
            segs = [s for s in line.split("\r") if s.strip()]
            line = segs[-1] if segs else ""
        raw_lines.append(line.rstrip())
    cmd_l = (command or "").lower()
    is_git_status = "git status" in cmd_l
    is_test_cmd = bool(_TEST_CMD_RE.search(cmd_l))
    has_failure = any(_FAIL_LINE_RE.search(ln) for ln in raw_lines)

    filtered: list[str] = []
    skipped_pass = 0
    prev_blank = False
    for ln in raw_lines:
        if not ln.strip():
            if prev_blank:
                continue
            prev_blank = True
            filtered.append("")
            continue
        prev_blank = False
        if is_git_status and (_GIT_HINT_RE.match(ln) or "no changes added to commit" in ln.lower()):
            continue
        if is_test_cmd and len(raw_lines) > 15 and _PASS_NOISE_RE.match(ln.strip()) and not _FAIL_LINE_RE.search(ln):
            if has_failure:
                skipped_pass += 1
                continue
            skipped_pass += 1
            continue
        filtered.append(ln)
    if skipped_pass:
        filtered.insert(0, f"[{skipped_pass} passing lines collapsed]")

    # Collapse 3+ identical consecutive lines into one line with repeat count.
    out_lines: list[str] = []
    i = 0
    n = len(filtered)
    while i < n:
        j = i + 1
        while j < n and filtered[j] == filtered[i]:
            j += 1
        run_len = j - i
        if run_len >= 3 and filtered[i]:
            out_lines.append(f"{filtered[i]}  (x{run_len} repeated)")
        else:
            out_lines.extend(filtered[i:j])
        i = j
    return "\n".join(out_lines).strip()


def _toon_esc(val: Any) -> str:
    return str(val).replace("\t", " ").replace("\n", " ").replace("\r", " ")


def _to_toon_wire(tool_name: str, result: dict[str, Any]) -> str | None:
    """Serialize tabular/multiline tool results into compact TOON-TSV / raw text (all providers, zero JSON syntax bloat)."""
    if not isinstance(result, dict) or not result.get("ok"):
        return None
    if result.get("unchanged") or result.get("full_output_saved"):
        return None
    if tool_name == "list_directory" and isinstance(result.get("cols"), list) and isinstance(result.get("rows"), list):
        rows = result["rows"]
        hdr = f"ok path={result.get('path','')} n={result.get('count', len(rows))}"
        if result.get("truncated"):
            hdr += " trunc=1"
        if result.get("tip"):
            hdr += f" tip={result['tip']}"
        cols = ",".join(str(c) for c in result["cols"])
        body = "\n".join("\t".join(_toon_esc(x) for x in r) for r in rows if isinstance(r, list))
        return f"{hdr}\n[{len(rows)}]{{{cols}}}:\n{body}" if body else f"{hdr}\n[0]"
    if tool_name == "find_files" and isinstance(result.get("cols"), list) and isinstance(result.get("rows"), list):
        rows = result["rows"]
        hdr = f"ok n={result.get('count', len(rows))}"
        if result.get("root"):
            hdr += f" root={result['root']}"
        if result.get("truncated"):
            hdr += " trunc=1"
        cols = ",".join(str(c) for c in result["cols"])
        body = "\n".join("\t".join(_toon_esc(x) for x in r) for r in rows if isinstance(r, list))
        return f"{hdr}\n[{len(rows)}]{{{cols}}}:\n{body}" if body else f"{hdr}\n[0]"
    if tool_name == "scan_directory" and isinstance(result.get("categories"), list):
        cats = result["categories"]
        parts = [f"ok path={result.get('path','')} files={result.get('total_files', result.get('file_count',''))} dirs={result.get('total_dirs', result.get('dir_count',''))} size={_slim_size(result.get('total_human',''))}"]
        if cats:
            body = "\n".join("\t".join(_toon_esc(x) for x in c) for c in cats if isinstance(c, list))
            parts.append(f"cats[{len(cats)}]{{cat,n,size}}:\n{body}")
        extra = {k: v for k, v in result.items() if k not in ("ok", "path", "total_files", "file_count", "total_dirs", "dir_count", "total_human", "categories")}
        if extra:
            parts.append(_compact_json(extra))
        return "\n".join(parts)
    if tool_name == "search_tool" and isinstance(result.get("results"), list):
        items = result["results"]
        hdr = f"ok q={result.get('query','')} n={len(items)}"
        if result.get("truncated"):
            hdr += " trunc=1"
        lines = [hdr]
        for idx, r in enumerate(items, 1):
            if isinstance(r, dict):
                lines.append(f"{idx}. {_toon_esc(r.get('title',''))} | {_toon_esc(r.get('url',''))}\n{_toon_esc(r.get('content',''))}")
        return "\n".join(lines)
    if tool_name == "read_file" and isinstance(result.get("content"), str) and not result.get("truncated"):
        hdr = f"ok path={result.get('path','')}"
        if result.get("start_line") is not None:
            hdr += f" start={result['start_line']}"
        if result.get("total_lines") is not None:
            hdr += f" total={result['total_lines']}"
        return f"{hdr}\n{result['content']}"
    if tool_name == "folder_tree" and isinstance(result.get("tree"), str):
        hdr = f"ok path={result.get('path','')}"
        if result.get("truncated"):
            hdr += " trunc=1"
        return f"{hdr}\n{result['tree']}"
    if tool_name == "discover_drives" and isinstance(result.get("locations"), list):
        locs = result["locations"]
        body = "\n".join(
            f"{_toon_esc(l.get('label',''))}\t{_toon_esc(l.get('kind',''))}\t{_toon_esc(l.get('path',''))}\t{_toon_esc(l.get('detail',''))}"
            for l in locs if isinstance(l, dict)
        )
        return f"ok n={len(locs)}\nlocs[{len(locs)}]{{label,kind,path,detail}}:\n{body}" if body else "ok n=0"
    if tool_name == "find_duplicates" and isinstance(result.get("items"), list):
        items = result["items"]
        body = "\n".join(
            f"{_slim_size(it.get('size_human',''))}\t{_toon_esc(it.get('path',''))}\t{_toon_esc(it.get('reason',''))}"
            for it in items if isinstance(it, dict)
        )
        return f"ok n={result.get('count', len(items))} tot={_slim_size(result.get('total_human',''))}\n[{len(items)}]{{size,path,reason}}:\n{body}" if body else "ok n=0"
    return None


def _file_sig_for_read(path_str: str) -> tuple[str, int, int] | None:
    if not path_str:
        return None
    try:
        p = Path(path_str).expanduser().resolve()
        st = p.stat()
        return (str(p), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


def _call_id_is_live_untrimmed(
    call_id: str,
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
) -> bool:
    if not call_id:
        return False
    for mlist in (cohere_messages, openai_messages):
        for m in mlist:
            if m.get("role") == "tool" and str(m.get("tool_call_id", "")) == call_id:
                c = str(m.get("content", ""))
                if "[older output trimmed]" not in c and "...[trimmed]" not in c:
                    return True
    for c in gemini_contents:
        for p in c.get("parts") or []:
            fr = p.get("functionResponse") if isinstance(p, dict) else None
            if isinstance(fr, dict):
                res = fr.get("response", {}).get("result")
                if isinstance(res, dict) and str(res.get("ref_id", "")) == call_id and not res.get("trimmed"):
                    return True
    return False


def _maybe_pointer_stub(
    tool_name: str,
    ai_result: dict[str, Any],
    compact_s: str,
    cwd: Path,
    *,
    threshold: int = 8000,
) -> tuple[dict[str, Any], str]:
    """Save oversized Normal-mode tool outputs to disk and send a compact head/tail preview + pointer (all providers)."""
    if len(compact_s) <= threshold or not isinstance(ai_result, dict) or not ai_result.get("ok"):
        return ai_result, compact_s
    if tool_name in ("read_preferences", "read_memory") or ai_result.get("full_output_saved") or ai_result.get("unchanged"):
        return ai_result, compact_s
    # Save raw readable text when possible so read_file reads it cleanly.
    raw_blob = ai_result.get("content") if isinstance(ai_result.get("content"), str) else compact_s
    if tool_name == "run_shell_command":
        raw_blob = "\n".join(
            part for part in (
                str(ai_result.get("stdout") or ""),
                (f"--- STDERR ---\n{ai_result['stderr']}" if ai_result.get("stderr") else ""),
            ) if part
        ) or compact_s
    digest = hashlib.sha256(raw_blob.encode("utf-8", errors="replace")).hexdigest()[:10]
    save_dir: Path | None = None
    try:
        cand = cwd / "dysfunc-data"
        cand.mkdir(parents=True, exist_ok=True)
        save_dir = cand
    except OSError:
        try:
            cand = Path(tempfile.gettempdir()) / "dysfunc-tool-cache"
            cand.mkdir(parents=True, exist_ok=True)
            os.chmod(cand, 0o700)
            save_dir = cand
        except OSError:
            return ai_result, compact_s
    out_file = save_dir / f"tool_{tool_name}_{digest}.log"
    try:
        out_file.write_text(raw_blob, encoding="utf-8", errors="replace")
    except OSError:
        return ai_result, compact_s
    if tool_name == "run_shell_command":
        preview = raw_blob[:2000] + "\n...[middle saved to file]...\n" + raw_blob[-1000:] if len(raw_blob) > 3000 else raw_blob
    else:
        preview = raw_blob[:3000] + "\n...[rest saved to file]..." if len(raw_blob) > 3000 else raw_blob
    stub: dict[str, Any] = {
        "ok": True,
        "tool": tool_name,
        "total_chars": len(raw_blob),
        "full_output_saved": str(out_file),
        "preview": preview,
        "note": "Full output saved on disk; use read_file(path, start_line, max_lines) for specific sections.",
    }
    if "returncode" in ai_result:
        stub["returncode"] = ai_result["returncode"]
    return stub, _compact_json(stub)


def _compact_tool_result(
    tool_name: str,
    result: dict[str, Any],
    *,
    cost_efficient: bool = False,
) -> dict[str, Any]:
    """Column-pack & strip redundant/empty fields from tool outputs sent to the AI (keeps UI cards untouched)."""
    if not isinstance(result, dict) or not result.get("ok"):
        return result
    if tool_name == "list_directory" and isinstance(result.get("entries"), list):
        entries = result["entries"]
        truncated = bool(result.get("truncated"))
        if cost_efficient and len(entries) > 40:
            entries = entries[:40]
            truncated = True
        rows: list[list[Any]] = []
        for e in entries:
            if not isinstance(e, dict):
                continue
            tp = str(e.get("type", ""))
            tshort = "d" if tp == "dir" else ("l" if tp == "symlink" else ("f" if tp == "file" else tp))
            rows.append([e.get("name", ""), tshort, _slim_size(e.get("size_human", "")), _slim_mtime(e.get("mtime", ""))])
        out: dict[str, Any] = {"ok": True, "path": result.get("path", ""), "count": result.get("count", len(rows)), "cols": ["name", "type", "size", "mtime"], "rows": rows}
        if truncated:
            out["truncated"] = True
        return _strip_noise_keys(out)
    if tool_name == "find_files" and isinstance(result.get("matches"), list):
        matches = result["matches"]
        truncated = bool(result.get("truncated"))
        if cost_efficient and len(matches) > 25:
            matches = matches[:25]
            truncated = True
        paths = [str(m.get("path", "")) for m in matches if isinstance(m, dict) and m.get("path")]
        prefix = ""
        if len(paths) > 1:
            try:
                cp = os.path.commonpath(paths)
                if cp and cp != os.sep:
                    prefix = cp
            except ValueError:
                prefix = ""
        rows = []
        for m in matches:
            if not isinstance(m, dict):
                continue
            p = str(m.get("path", ""))
            rel = os.path.relpath(p, prefix) if prefix and p else p
            rows.append([rel, _slim_size(m.get("size_human", "")), _slim_mtime(m.get("mtime", ""))])
        out = {"ok": True, "count": result.get("count", len(rows)), "cols": ["path", "size", "mtime"], "rows": rows}
        if prefix:
            out["root"] = prefix
        if truncated:
            out["truncated"] = True
        return _strip_noise_keys(out)
    if tool_name == "folder_tree" and cost_efficient:
        out = dict(result)
        if isinstance(out.get("tree"), str) and len(out["tree"]) > 1500:
            out["tree"] = out["tree"][:1500] + "\n...[truncated; Eco]"
            out["truncated"] = True
        if isinstance(out.get("lines"), list) and len(out["lines"]) > 40:
            out["lines"] = out["lines"][:40]
            out["truncated"] = True
        return _strip_noise_keys(out)
    if tool_name == "read_file" and cost_efficient and isinstance(result.get("content"), str) and len(result["content"]) > 2000:
        return _strip_noise_keys({**result, "content": result["content"][:2000] + "\n...[truncated; Eco]", "truncated": True})
    if tool_name == "run_shell_command":
        out = dict(result)
        cmd_s = str(out.get("command", ""))
        if isinstance(out.get("stdout"), str):
            out["stdout"] = _rtk_compress_output(cmd_s, out["stdout"])
            if cost_efficient and len(out["stdout"]) > 1200:
                out["stdout"] = out["stdout"][-1200:]
                out["truncated"] = True
        if isinstance(out.get("stderr"), str):
            out["stderr"] = _rtk_compress_output(cmd_s, out["stderr"])
            if cost_efficient and len(out["stderr"]) > 500:
                out["stderr"] = out["stderr"][-500:]
                out["truncated"] = True
        return _strip_noise_keys(out)
    if tool_name == "search_text" and cost_efficient:
        out = dict(result)
        for key in ("hits", "matches"):
            if isinstance(out.get(key), list) and len(out[key]) > 15:
                out[key] = out[key][:15]
                out["truncated"] = True
        return _strip_noise_keys(out)
    if tool_name == "scan_directory":
        out = {k: v for k, v in result.items() if k not in ("total_bytes", "profile_label")}
        if isinstance(result.get("categories"), list):
            out["categories"] = [
                [c.get("category", ""), c.get("count", 0), _slim_size(c.get("human", ""))] if isinstance(c, dict) else c
                for c in result["categories"]
            ]
        return _strip_noise_keys(out)
    if tool_name == "search_tool" and isinstance(result.get("results"), list):
        raw_res = result["results"]
        truncated = bool(result.get("truncated"))
        if cost_efficient and len(raw_res) > 3:
            raw_res = raw_res[:3]
            truncated = True
        slim_res = []
        for r in raw_res:
            if isinstance(r, dict):
                item = {k: v for k, v in r.items() if k not in ("domain", "score")}
                if cost_efficient:
                    for txt_k in ("content", "snippet"):
                        if isinstance(item.get(txt_k), str) and len(item[txt_k]) > 250:
                            item[txt_k] = item[txt_k][:250] + "…"
                slim_res.append(_strip_noise_keys(item))
            else:
                slim_res.append(r)
        out = {k: (slim_res if k == "results" else v) for k, v in result.items()}
        if truncated:
            out["truncated"] = True
        return _strip_noise_keys(out)
    if tool_name == "inspect_site" and cost_efficient and isinstance(result.get("content"), str) and len(result["content"]) > 1200:
        return _strip_noise_keys({**result, "content": result["content"][:1200] + "\n...[truncated; Eco]", "truncated": True})
    if tool_name in ("read_preferences", "read_memory") and isinstance(result.get("content"), str):
        custom_txt = strip_default_boilerplate(result["content"])
        compact_txt = "\n".join(ln.rstrip() for ln in custom_txt.splitlines() if ln.strip()) or "(defaults)"
        if cost_efficient and len(compact_txt) > 140:
            compact_txt = compact_txt[:139].rstrip() + "…"
        slim_doc = {k: v for k, v in result.items() if k != "path"}
        slim_doc["content"] = compact_txt
        return _strip_noise_keys(slim_doc)
    return _strip_noise_keys(result)


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def _compact_history(
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
    keep_recent: int = 6,
    max_old_chars: int = 260,
) -> None:
    """Silently trim/mask oversized & stale tool payloads from older turns across all providers."""
    def _shrink_str(s: str) -> str:
        if len(s) <= max_old_chars:
            return s
        return s[:max_old_chars] + "...[older output trimmed]"

    seen_snapshot_tools = {"read_preferences", "read_memory", "list_skills", "check_permissions"}
    heavy_stale_tools = {"search_tool", "inspect_site", "folder_tree", "scan_directory", "list_directory", "find_files", "read_file", "run_shell_command", "disk_stats", "music_audit"}
    for msg_list in (cohere_messages, openai_messages):
        if len(msg_list) <= keep_recent + 1:
            continue
        cutoff = len(msg_list) - keep_recent
        tc_names: dict[str, str] = {}
        for i in range(1, cutoff):
            m = msg_list[i]
            if m.get("role") == "assistant" and isinstance(m.get("tool_calls"), list):
                for tc in m["tool_calls"]:
                    if isinstance(tc, dict):
                        fn = tc.get("function") or {}
                        eff = str(fn.get("name") or "")
                        if eff == "run_tool" and isinstance(fn.get("arguments"), str):
                            try:
                                p = json.loads(fn["arguments"])
                                if isinstance(p, dict) and p.get("name"):
                                    eff = str(p["name"])
                            except json.JSONDecodeError:
                                pass
                        if tc.get("id") and eff:
                            tc_names[str(tc["id"])] = eff
            if m.get("role") == "tool" and isinstance(m.get("content"), str):
                tname = tc_names.get(str(m.get("tool_call_id", "")), "")
                if tname in seen_snapshot_tools and len(m["content"]) > 80:
                    m["content"] = '{"ok":1,"note":"[older output trimmed]"}'
                elif tname in heavy_stale_tools and len(m["content"]) > max_old_chars:
                    m["content"] = f"{m['content'][:max(60, max_old_chars // 2)]}...[older output trimmed]"
                else:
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
                        tname = str(fr.get("name", ""))
                        raw = _compact_json(res)
                        if tname in seen_snapshot_tools and len(raw) > 120:
                            fr["response"]["result"] = {"ok": True, "summary": "[older output trimmed]", "trimmed": True}
                        elif tname in heavy_stale_tools and len(raw) > max_old_chars:
                            fr["response"]["result"] = {"summary": _shrink_str(raw), "trimmed": True}
                        elif len(raw) > max_old_chars:
                            fr["response"]["result"] = {"summary": _shrink_str(raw), "trimmed": True}
                    elif isinstance(fr["response"].get("t"), str) and len(fr["response"]["t"]) > max_old_chars:
                        t_raw = fr["response"]["t"]
                        fr["response"]["t"] = t_raw[:max(60, max_old_chars // 2)] + "...[older output trimmed]"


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
        cleaned_key = clean_api_key_token(raw)
        if not cleaned_key:
            alt = _prompt_text("  No hidden input detected — paste visible key (or Enter to cancel): ")
            cleaned_key = clean_api_key_token(alt)
        if cleaned_key:
            cfg.tavily_api_key = cleaned_key
            try:
                saved_to = save_config(cfg)
            except OSError as exc:
                print(f"  {style.bright_red('!')} Could not save Tavily key: {exc}")
                return
            check = load_config()
            if clean_api_key_token(check.tavily_api_key) == cleaned_key:
                print(f"  {style.bright_green('✓')} Saved Tavily API key securely to {saved_to} (chmod 0600).")
            else:
                print(f"  {style.bright_yellow('!')} Wrote Tavily key to {saved_to}, but another config file took priority on reload — check `DYSFUNC_CONFIG_DIR`.")
        else:
            print(f"  {style.dim('Cancelled — Tavily key unchanged.')}")
    elif picked.key == "clear":
        cfg.tavily_api_key = ""
        try:
            saved_to = save_config(cfg)
            print(f"  {style.bright_green('✓')} Removed saved Tavily API key ({saved_to}).")
        except OSError as exc:
            print(f"  {style.bright_red('!')} Could not update config: {exc}")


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
                MenuItem("cost", f"Cost-Efficient Mode ({'ON · coffee breaks + lean caps' if cfg.cost_efficient_mode else 'OFF · full power'})", badge="ECO"),
                MenuItem("thinking", f"Thinking Display ({cfg.thinking_mode})", badge="UX"),
                MenuItem("more", f"Retention ({ret_label}) & Updates ({'auto' if cfg.auto_update else 'manual'})", badge="SYS"),
                MenuItem("done", "Save & Exit Settings", badge="SAVE"),
            ],
            style,
        )
        if choice is None or choice.key == "done":
            try:
                saved_to = save_config(cfg)
                print(f"\n  {style.bright_green('✓')} Settings saved securely to {saved_to} (chmod 0600).")
            except OSError as exc:
                print(f"\n  {style.bright_red('!')} Could not save settings: {exc}")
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
        elif choice.key == "cost":
            cfg.cost_efficient_mode = not cfg.cost_efficient_mode
            save_config(cfg)
            state_lbl = "ON — ~10s coffee breaks on really big rounds & ultra-brief replies" if cfg.cost_efficient_mode else "OFF — full power, zero stripping or waits"
            print(f"\n  {style.bright_green('✓')} Cost-Efficient Mode is now {state_lbl}.")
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
                    cfg.auto_update_opt_in = m["auto"]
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
    user_text: str = "",
    exclude_tools: set[str] | None = None,
) -> AIResponse:
    pid = cfg.provider.lower()
    if exclude_tools is None:
        hist_tools = _collect_history_tool_names(cohere_messages, gemini_contents, openai_messages)
        last_asst = _last_assistant_text(cohere_messages, gemini_contents, openai_messages)
        is_boot = not ({"read_preferences", "read_memory"} <= hist_tools) and (len(hist_tools) == 0)
        exclude: set[str] | None = _excluded_tools_for_cfg(
            cfg, model, user_text=user_text, history_tools=hist_tools, is_boot_turn=is_boot, last_assistant_text=last_asst
        ) or None
    else:
        exclude = exclude_tools or None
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


_KNOWN_SLASH_COMMANDS: frozenset[str] = frozenset({
    "/help",
    "/search",
    "/inspect",
    "/tavily",
    "/cloudflare",
    "/cf",
    "/jobs",
    "/provider",
    "/providers",
    "/keys",
    "/key",
    "/model",
    "/think",
    "/t",
    "/memory",
    "/mem",
    "/prefs",
    "/preferences",
    "/workspace",
    "/ws",
    "/skills",
    "/undo",
    "/redo",
    "/permissions",
    "/settings",
    "/cost",
    "/eco",
    "/history",
    "/hist",
    "/chats",
    "/resume",
    "/clear",
    "/end_convo",
    "/end",
    "/exit",
    "/quit",
    "/q",
})


def _is_real_path_prefix(text: str) -> bool:
    """True only when a '/...' input is actually a filesystem path (e.g. /home/user/Music)."""
    s = (text or "").strip()
    if not s.startswith("/"):
        return False
    first_tok = s.split(maxsplit=1)[0]
    if first_tok.count("/") >= 2:
        return True
    try:
        return len(first_tok) > 1 and Path(os.path.expanduser(first_tok)).exists()
    except OSError:
        return False


def _suggest_slash_command(cmd: str) -> str | None:
    """Return closest known slash command suggestion (e.g. '/models' -> '/model')."""
    matches = difflib.get_close_matches(cmd.lower(), sorted(_KNOWN_SLASH_COMMANDS), n=1, cutoff=0.6)
    return matches[0] if matches else None


def _parse_key_action(seq: str) -> tuple[str, str]:
    """
    Classify a terminal escape/key sequence for multiline chat input.
    Returns (action, payload) where action is one of:
    'submit', 'newline', 'backspace', 'ctrl_c', 'ctrl_d', 'ignore', 'text'.
    """
    if seq in ("\x1b[13;2u", "\x1b[27;2;13~", "\x1b\r", "\x1b\n", "\x0a"):
        return "newline", "\n"
    if seq == "\r":
        return "submit", ""
    if seq in ("\x7f", "\x08"):
        return "backspace", ""
    if seq == "\x03":
        return "ctrl_c", ""
    if seq == "\x04":
        return "ctrl_d", ""
    if seq.startswith("\x1b"):
        return "ignore", ""
    return "text", seq


def _read_chat_input(style: Style) -> str:
    """
    Zero-dependency multiline chat input reader.
    Supports Shift+Enter / Alt+Enter / Ctrl+J for newlines and bracketed paste on TTYs.
    Falls back cleanly to built-in input() for non-TTY stdin (pipes/tests).
    """
    prefix = f"  {style.bright_green('│')}  "
    cont_prefix = f"  {style.dim('│')}  "
    if not sys.stdin.isatty():
        return input(prefix).strip()

    if os.name == "nt":
        try:
            import msvcrt

            sys.stdout.write(prefix)
            sys.stdout.flush()
            buf: list[str] = []
            while True:
                ch = msvcrt.getwch()
                if ch == "\x03":
                    raise KeyboardInterrupt
                if ch == "\x04":
                    if not buf:
                        raise EOFError
                    continue
                if ch in ("\r", "\n"):
                    if ch == "\n":
                        buf.append("\n")
                        sys.stdout.write("\n" + cont_prefix)
                        sys.stdout.flush()
                        continue
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                    return "".join(buf).strip()
                if ch in ("\x08", "\x7f"):
                    if buf:
                        removed = buf.pop()
                        if removed == "\n":
                            sys.stdout.write("\r\n" + cont_prefix + "".join(buf).rsplit("\n", 1)[-1])
                        else:
                            sys.stdout.write("\b \b")
                        sys.stdout.flush()
                    continue
                if ch in ("\x00", "\xe0"):
                    msvcrt.getwch()  # consume extended key code
                    continue
                buf.append(ch)
                sys.stdout.write(ch)
                sys.stdout.flush()
        except ImportError:
            return input(prefix).strip()

    try:
        import termios
        import tty
    except ImportError:
        return input(prefix).strip()

    fd = sys.stdin.fileno()
    old_attrs = termios.tcgetattr(fd)
    buf = []
    pasting = False
    try:
        # Enable bracketed paste + kitty keyboard protocol (silently ignored by terminals that don't support it)
        sys.stdout.write(prefix + "\x1b[?2004h\x1b[>1u")
        sys.stdout.flush()
        tty.setraw(fd)
        while True:
            raw_b = os.read(fd, 1)
            if not raw_b:
                raise EOFError
            ch = raw_b.decode("utf-8", errors="ignore")
            seq = ch
            if ch == "\x1b":
                # Collect full escape sequence quickly if bytes follow
                while True:
                    rlist, _, _ = select.select([fd], [], [], 0.025)
                    if not rlist:
                        break
                    more = os.read(fd, 1).decode("utf-8", errors="ignore")
                    if not more:
                        break
                    seq += more
                    if seq.endswith(("~", "u")) or (len(seq) >= 3 and seq[1] == "[" and more.isalpha()):
                        break
                    if len(seq) == 2 and more in ("\r", "\n"):
                        break
                if seq == "\x1b[200~":
                    pasting = True
                    continue
                if seq == "\x1b[201~":
                    pasting = False
                    continue

            if pasting:
                if seq in ("\r", "\n"):
                    buf.append("\n")
                    sys.stdout.write("\r\n" + cont_prefix)
                elif seq:
                    buf.append(seq)
                    sys.stdout.write(seq)
                sys.stdout.flush()
                continue

            action, payload = _parse_key_action(seq)
            if action == "ctrl_c":
                sys.stdout.write("\r\n")
                sys.stdout.flush()
                raise KeyboardInterrupt
            if action == "ctrl_d":
                if not buf:
                    sys.stdout.write("\r\n")
                    sys.stdout.flush()
                    raise EOFError
                continue
            if action == "submit":
                sys.stdout.write("\r\n")
                sys.stdout.flush()
                return "".join(buf).strip()
            if action == "newline":
                buf.append("\n")
                sys.stdout.write("\r\n" + cont_prefix)
                sys.stdout.flush()
                continue
            if action == "backspace":
                if buf:
                    removed = buf.pop()
                    if removed == "\n":
                        # Redraw previous line cleanly
                        tail = "".join(buf).rsplit("\n", 1)[-1]
                        sys.stdout.write(f"\x1b[1A\r\x1b[2K{cont_prefix if chr(10) in ''.join(buf) else prefix}{tail}")
                    else:
                        sys.stdout.write("\b \b")
                    sys.stdout.flush()
                continue
            if action == "text" and payload:
                buf.append(payload)
                sys.stdout.write(payload)
                sys.stdout.flush()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
        sys.stdout.write("\x1b[<u\x1b[?2004l")
        sys.stdout.flush()


def _coffee_break(
    seconds: int,
    style: Style,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> None:
    """Cute cooldown pause between large tool rounds when Cost-Efficient Mode is ON."""
    if seconds <= 0:
        return
    print(
        f"  {style.dim('☕ Quick coffee break (')}Cost-Efficient Mode is ON"
        f"{style.dim(f') — waiting {seconds}s to keep rate/token spikes low. Press Ctrl+C to skip.')}"
    )
    try:
        for rem in range(seconds, 0, -1):
            if sys.stdout.isatty():
                sys.stdout.write(f"\r  {style.dim(f'☕ Sipping coffee... {rem:>2}s left ')}")
                sys.stdout.flush()
            sleep_fn(1.0)
        if sys.stdout.isatty():
            sys.stdout.write("\r\x1b[2K")
            sys.stdout.flush()
    except KeyboardInterrupt:
        if sys.stdout.isatty():
            sys.stdout.write("\r\x1b[2K")
            sys.stdout.flush()
        print(f"  {style.dim('☕ Break skipped — right back to work!')}")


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
    *,
    summary_state: dict[str, str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    undo_state: dict[str, Any] | None = None,
) -> tuple[str, bool]:
    """
    Execute one full user turn (including multi-step tool calling & automatic API key rotation).
    Returns (final_assistant_text, should_exit_chat).
    """
    cfg.auto_save_active_key()
    api_key = cfg.active_api_key()
    model = cfg.active_model()
    dialect = provider_dialect(cfg.provider)
    oai_msgs = openai_messages if openai_messages is not None else []
    sum_box = summary_state if summary_state is not None else {"summary": ""}
    eco = bool(cfg.cost_efficient_mode)

    if dialect == "cohere":
        is_first_turn = not cohere_messages
    elif dialect == "gemini":
        is_first_turn = not gemini_contents
    else:
        is_first_turn = not oai_msgs

    def _build_turn_state(boot_req: bool) -> tuple[str, set[str]]:
        hist_tools = _collect_history_tool_names(
            cohere_messages,
            gemini_contents,
            oai_msgs,
            limit=3 if eco else None,
        )
        last_asst = _last_assistant_text(cohere_messages, gemini_contents, oai_msgs)
        has_live_both = _has_live_boot_docs(cohere_messages, gemini_contents, oai_msgs)
        doc_fp = _doc_fingerprints(cwd)
        session_key = id(cohere_messages if dialect == "cohere" else (gemini_contents if dialect == "gemini" else oai_msgs))
        if boot_req:
            _SESSION_DOC_FPS.pop(session_key, None)
        elif len(_SESSION_DOC_FPS) > 64:
            _SESSION_DOC_FPS.clear()
        prev_fp = _SESSION_DOC_FPS.get(session_key)
        doc_changed = prev_fp is not None and prev_fp != doc_fp
        # Always inline compact stripped PREFERENCES.md & MEMORY.md cleanly instead of burning 2 wasted boot tool round-trips!
        include_mem = (not has_live_both) or doc_changed
        if include_mem or has_live_both:
            _SESSION_DOC_FPS[session_key] = doc_fp
        # Ultra-tiny casual chat fast path: pure greetings/small-talk skip tool catalog & file essays completely!
        if _is_casual_chat(user_text, last_asst, hist_tools):
            excl = set(_ALL_TOOL_NAMES)
            sp = _build_casual_prompt(cfg, cwd, boot_req=False, include_memory=include_mem)
            return sp, excl
        excl = _excluded_tools_for_cfg(
            cfg,
            model,
            user_text=user_text,
            history_tools=hist_tools,
            is_boot_turn=False,
            last_assistant_text=last_asst,
        )
        active_names = set(_ALL_TOOL_NAMES) - excl
        sp = build_system_prompt(
            cfg,
            cwd,
            include_memory=include_mem,
            active_tool_names=active_names,
            conversation_summary=sum_box.get("summary", ""),
        )
        return sp, excl

    system_prompt, turn_exclude = _build_turn_state(is_first_turn)

    if dialect == "cohere":
        if not cohere_messages:
            cohere_messages.append({"role": "system", "content": system_prompt})
        else:
            cohere_messages[0] = {"role": "system", "content": system_prompt}
        turn_start_idx = len(cohere_messages)
        cohere_messages.append({"role": "user", "content": user_text})
    elif dialect == "gemini":
        turn_start_idx = len(gemini_contents)
        gemini_contents.append({"role": "user", "parts": [{"text": user_text}]})
    else:
        if not oai_msgs:
            oai_msgs.append({"role": "system", "content": system_prompt})
        else:
            oai_msgs[0] = {"role": "system", "content": system_prompt}
        turn_start_idx = len(oai_msgs)
        oai_msgs.append({"role": "user", "content": user_text})

    should_exit = False
    final_text = ""
    # Cost-Efficient Mode disables reasoning tokens to cut costs further; OFF preserves user's thinking setting.
    thinking_enabled = (not eco) and (cfg.thinking_mode not in ("off", "hidden")) and cfg.show_thinking
    exhausted_keys: set[str] = set()
    turn_list_dir_calls = 0
    turn_used_overview = False
    tools_widened = False
    turn_undo_roots: dict[str, int] = {}
    turn_undo_merge: set[Path] = set()
    turn_perm_deleted = 0
    turn_reply_texts: list[str] = []
    seen_call_results: dict[str, tuple[str, bool, dict[str, Any]]] = {}
    consecutive_spam_rounds = 0
    total_spam_hits = 0
    max_rounds = ECO_MAX_TOOL_ROUNDS if eco else MAX_TOOL_ROUNDS
    max_calls_per_round = ECO_MAX_CALLS_PER_ROUND if eco else MAX_CALLS_PER_ROUND
    non_dedup_tools = frozenset({"read_file", "check_command_job", "wait_for_command", "write_file", "edit_file", "patch_file", "create_directory", "batch_create_files", "delete_files", "move_or_copy", "organize_files", "sanitize_names", "prune_empty_dirs", "create_playlist", "archive_files", "extract_archive", "replace_in_files", "restore_undo", "redo_last_undo", "update_memory", "update_preferences", "configure_default_folders", "edit_metadata", "stop_command_job", "end_conversation"})
    mutating_tools = frozenset({"write_file", "edit_file", "patch_file", "create_directory", "batch_create_files", "delete_files", "move_or_copy", "organize_files", "sanitize_names", "prune_empty_dirs", "create_playlist", "archive_files", "extract_archive", "replace_in_files", "restore_undo", "redo_last_undo", "run_shell_command", "edit_metadata", "update_memory", "update_preferences", "configure_default_folders"})
    read_cache_tools = frozenset({"list_directory", "folder_tree", "scan_directory", "find_files", "search_text", "disk_stats", "music_audit", "find_duplicates", "file_info", "check_hashes", "check_integrity", "read_file", "read_preferences", "read_memory", "diff_files", "discover_drives"})
    path_arg_keys = frozenset({"path", "root", "src", "dst", "dest", "directory", "folder", "target", "source"})

    def _canonical_call_sig(t_name: str, t_args: Any) -> str:
        if isinstance(t_args, dict):
            norm: dict[str, Any] = {}
            for ak, av in t_args.items():
                if isinstance(av, str):
                    sv = av.strip()
                    if ak in path_arg_keys and len(sv) > 1 and not (len(sv) == 3 and sv[1:3] in (":\\", ":/")):
                        sv = sv.rstrip("/\\") or "/"
                    elif ak == "command":
                        sv = " ".join(sv.split())
                    norm[ak] = sv
                else:
                    norm[ak] = av
            payload = json.dumps(norm, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
        else:
            payload = json.dumps(t_args, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
        return f"{t_name}:{payload}"

    streamer = ThoughtStreamer(style)
    try:
        for _round in range(max_rounds):
            _compact_history(
                cohere_messages,
                gemini_contents,
                oai_msgs,
                keep_recent=3 if eco else 6,
                max_old_chars=120 if eco else 260,
            )
            new_sum, did_sum = summarize_old_turns(
                cohere_messages,
                gemini_contents,
                oai_msgs,
                max_msgs=6 if eco else 14,
                max_chars=3500 if eco else 10000,
                keep_recent=3 if eco else 6,
                existing_summary=sum_box.get("summary", ""),
                max_summary_chars=420 if eco else 800,
            )
            if did_sum:
                sum_box["summary"] = new_sum
                # Only rebuild prefix if summarization actually folded older turns; otherwise keep
                # system_prompt + tool schemas byte-identical across rounds for maximum KV prefix caching
                # on Groq, OpenRouter, Gemini, Cloudflare Workers AI, Cohere, and Custom providers!
                system_prompt, rebuilt_exclude = _build_turn_state(False)
                if not tools_widened:
                    turn_exclude = rebuilt_exclude
                if dialect == "cohere":
                    cohere_messages[0] = {"role": "system", "content": system_prompt}
                elif dialect != "gemini":
                    oai_msgs[0] = {"role": "system", "content": system_prompt}
            label = f"Thinking ({cfg.provider}/{model})..." if thinking_enabled else f"Working ({cfg.provider}/{model})..."
            t0 = time.monotonic()
            resp: AIResponse | None = None
            widened_tools_retry = False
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
                            user_text=user_text,
                            exclude_tools=turn_exclude,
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
                                user_text=user_text,
                                exclude_tools=turn_exclude,
                            )
                except (RateLimitError, QuotaExhaustedError):
                    if api_key:
                        exhausted_keys.add(api_key)
                    rotated = cfg.rotate_api_key(cfg.provider, exhausted_keys=exhausted_keys)
                    if rotated is None:
                        if _round == 0:
                            target_hist = cohere_messages if dialect == "cohere" else (gemini_contents if dialect == "gemini" else oai_msgs)
                            del target_hist[turn_start_idx:]
                        raise
                    api_key, old_i, new_i = rotated
                    with streamer.pause_for_output():
                        print(
                            f"  {style.bright_yellow('↻')} Key #{old_i} hit rate/token limit — "
                            f"switched to Key #{new_i} automatically."
                        )
                except ProviderError as exc:
                    err_low = (str(exc) + " " + (exc.cause or "")).lower()
                    if (
                        exc.status_code in (400, 422)
                        and not widened_tools_retry
                        and any(
                            k in err_low
                            for k in (
                                "hallucinated",
                                "tool_use_failed",
                                "not found in tools",
                                "not in tools",
                                "not in request.tools",
                                "not present in tools",
                                "tool call validation",
                                "unrecognized tool",
                                "not declared",
                                "unknown tool",
                                "unknown function",
                                "invalid tool",
                            )
                        )
                    ):
                        widened_tools_retry = True
                        tools_widened = True
                        # Auto-heal when Cohere/Groq/Gemini/etc. calls a tool by bare name directly instead of run_tool:
                        # expose all permitted tools for this round (strictly respecting OFF permissions).
                        turn_exclude = set(_ALL_TOOL_NAMES) - set(_active_permitted_tool_names(cfg, model))
                        continue
                    if exc.status_code not in (401, 403):
                        if _round == 0:
                            target_hist = cohere_messages if dialect == "cohere" else (gemini_contents if dialect == "gemini" else oai_msgs)
                            del target_hist[turn_start_idx:]
                        raise
                    if api_key:
                        exhausted_keys.add(api_key)
                    rotated = cfg.rotate_api_key(cfg.provider, exhausted_keys=exhausted_keys)
                    if rotated is None:
                        if _round == 0:
                            target_hist = cohere_messages if dialect == "cohere" else (gemini_contents if dialect == "gemini" else oai_msgs)
                            del target_hist[turn_start_idx:]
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
                turn_reply_texts.append(resp.text)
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
                if not resp.text.strip():
                    streamer.release_and_summarize()
                    print(
                        f"  {style.dim('(The model returned an empty reply — try sending that again, /think off, or switching models via /model.)')}"
                    )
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
            round_output_chars = 0
            round_spam_hits = 0
            round_total_calls = len(resp.tool_calls)
            for tc_idx, tc in enumerate(resp.tool_calls):
                preview = format_tool_call_preview(tc.name, tc.arguments)
                eff_name = str(tc.arguments.get("name", "")) if tc.name == "run_tool" else tc.name
                eff_args = tc.arguments.get("args") if tc.name == "run_tool" and isinstance(tc.arguments.get("args"), dict) else tc.arguments
                call_sig = _canonical_call_sig(eff_name, eff_args)
                end_flag = False
                if tc_idx >= max_calls_per_round:
                    round_spam_hits += 1
                    result = {
                        "ok": False,
                        "rate_guard": True,
                        "error": f"Capped at {max_calls_per_round} calls/round to protect TPM — use results above or batch fewer calls.",
                    }
                elif call_sig in seen_call_results and (eff_name not in non_dedup_tools or not seen_call_results[call_sig][1]):
                    round_spam_hits += 1
                    result = {
                        "ok": False,
                        "deduped": True,
                        "stop_repeating": True,
                        "error": "Already ran this exact call in this turn — stop repeating it and use the earlier result.",
                    }
                else:
                    if streamer.is_active():
                        # Execute the tool RIGHT NOW while thoughts keep streaming live!
                        result, end_flag = execute_tool(tc.name, tc.arguments, cfg, undo_merge_roots=turn_undo_merge)
                    else:
                        with Spinner(f"Running {preview}", style=style):
                            result, end_flag = execute_tool(tc.name, tc.arguments, cfg, undo_merge_roots=turn_undo_merge)
                    ok_val = bool(result.get("ok"))
                    if ok_val and eff_name in mutating_tools:
                        for stale_key in [k for k, (kn, _ko, _kr) in seen_call_results.items() if kn in read_cache_tools]:
                            del seen_call_results[stale_key]
                    seen_call_results[call_sig] = (eff_name, ok_val, result)
                status = style.bright_green("✓") if result.get("ok") else style.red("✗")
                if result.get("ok") and result.get("undo_root"):
                    u_root = str(result["undo_root"])
                    turn_undo_roots[u_root] = int(result.get("undo_count", turn_undo_roots.get(u_root, 0) + 1))
                    if undo_state is not None:
                        undo_state["last_undo_root"] = Path(u_root)
                if eff_name == "delete_files" and result.get("ok") and result.get("mode") == "permanent":
                    turn_perm_deleted += max(0, int(result.get("handled", 0)))
                if eff_name in ("folder_tree", "scan_directory", "discover_drives"):
                    turn_used_overview = True
                elif eff_name == "list_directory":
                    turn_list_dir_calls += 1
                with streamer.pause_for_output():
                    print(f"  {style.yellow('↳')} {style.yellow(preview)}  {status}")
                    if eff_name in ("run_shell_command", "check_command_job", "wait_for_command") and (
                        "returncode" in result or result.get("background") or result.get("job_id")
                    ):
                        _render_terminal_card(result, style)
                    elif eff_name == "search_tool" and result.get("ok"):
                        _render_search_card(result, style)
                    elif eff_name == "inspect_site" and result.get("ok"):
                        _render_site_card(result, style)
                    elif not result.get("ok") and result.get("error"):
                        print(f"      {style.dim(str(result['error'])[:160])}")
                if end_flag:
                    should_exit = True
                    if not resp.text and result.get("farewell"):
                        streamer.release_and_summarize()
                        final_text = str(result["farewell"])
                        _render_ai_card(final_text, style, label="DYSFUNCTION AI · GOODBYE")

                ai_result = _compact_tool_result(eff_name, result, cost_efficient=eco)
                if eff_name == "list_directory" and turn_list_dir_calls >= 3 and not turn_used_overview and isinstance(ai_result, dict):
                    ai_result = {
                        **ai_result,
                        "tip": "Save tokens: use folder_tree or scan_directory once instead of calling list_directory folder-by-folder.",
                    }

                # Repeated read_file deduplication across ALL providers (checks live untrimmed history + mtime/size).
                session_key = id(cohere_messages if dialect == "cohere" else (gemini_contents if dialect == "gemini" else oai_msgs))
                if eff_name == "read_file" and isinstance(result, dict) and result.get("ok"):
                    sig = _file_sig_for_read(str(result.get("path") or eff_args.get("path") or ""))
                    if sig is not None:
                        rkey = (sig[0], eff_args.get("start_line"), eff_args.get("max_lines"))
                        rcache = _SESSION_READ_CACHE.setdefault(session_key, {})
                        if len(_SESSION_READ_CACHE) > 64:
                            _SESSION_READ_CACHE.clear()
                            rcache = _SESSION_READ_CACHE.setdefault(session_key, {})
                        prev = rcache.get(rkey)
                        if prev and prev[0] == sig[1] and prev[1] == sig[2] and _call_id_is_live_untrimmed(prev[2], cohere_messages, gemini_contents, oai_msgs):
                            ai_result = {
                                "ok": True,
                                "unchanged": True,
                                "path": result.get("path", sig[0]),
                                "note": "Unchanged since earlier read in this chat — reuse it.",
                            }
                        else:
                            rcache[rkey] = (sig[1], sig[2], tc.call_id)

                # TOON-TSV / raw text wire format (eliminates per-row JSON syntax & double-escaped newlines on ALL providers).
                toon_s = _to_toon_wire(eff_name, ai_result)
                wire_s = toon_s if toon_s is not None else _compact_json(ai_result)
                ai_result, stub_s = _maybe_pointer_stub(
                    eff_name,
                    ai_result,
                    wire_s,
                    cwd,
                    threshold=3500 if eco else 8000,
                )
                if ai_result.get("full_output_saved"):
                    toon_s = None
                    wire_s = stub_s

                round_output_chars += len(wire_s)
                if dialect == "cohere":
                    cohere_messages.append({
                        "role": "tool",
                        "tool_call_id": tc.call_id,
                        "content": wire_s,
                    })
                elif dialect == "gemini":
                    if toon_s is not None:
                        ge_res: dict[str, Any] = {"t": toon_s}
                    else:
                        ge_res = dict(ai_result) if isinstance(ai_result, dict) else {"result": ai_result}
                    if eff_name == "read_file" and isinstance(ai_result, dict) and ai_result.get("ok") and not ai_result.get("unchanged"):
                        ge_res["ref_id"] = tc.call_id
                    gemini_fn_responses.append({
                        "functionResponse": {
                            "name": tc.name,
                            "response": {"result": ge_res},
                        }
                    })
                else:
                    oai_msgs.append({
                        "role": "tool",
                        "tool_call_id": tc.call_id,
                        "content": wire_s,
                    })

            if dialect == "gemini" and gemini_fn_responses:
                gemini_contents.append({"role": "user", "parts": gemini_fn_responses})

            if should_exit:
                break

            # Anti-spam brake across ALL providers: stop immediately if a model keeps repeating identical calls.
            total_spam_hits += round_spam_hits
            if round_total_calls > 0 and round_spam_hits == round_total_calls:
                consecutive_spam_rounds += 1
                if consecutive_spam_rounds >= 2:
                    with streamer.pause_for_output():
                        print(f"  {style.bright_yellow('!')} Stopped repeated tool spam to protect your tokens-per-minute limit.")
                    break
            else:
                consecutive_spam_rounds = 0
            if total_spam_hits >= 6:
                with streamer.pause_for_output():
                    print(f"  {style.bright_yellow('!')} Stopped repeated tool spam to protect your tokens-per-minute limit.")
                break

            # Cost-Efficient Mode: shorter 10s coffee break, ONLY on really big tool-call rounds
            if eco and (len(resp.tool_calls) >= 4 or round_output_chars >= 4000 or _round >= 4):
                with streamer.pause_for_output():
                    _coffee_break(10, style, sleep_fn=sleep_fn)
    finally:
        streamer.close()
        _render_undo_reminder(turn_undo_roots, turn_perm_deleted, style)
        _render_fake_command_notice(turn_reply_texts, style)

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
    eco_badge = " · ECO ON" if cfg.cost_efficient_mode else ""
    print(render_section_header(style, f"{__app_name__} AI · by SimplStudios", f"{pname}/{cfg.active_model()} · {format_permissions_summary(cfg.permissions)}{eco_badge}"))
    print(f"  {style.dim('Workspace:')} {cwd}  {style.dim('· reports → dysfunc-data/ · cmd: dysfunc')}")
    print(f"  {style.dim('Legend:')}    {style.bright_green('YOU')} · {style.magenta('THOUGHT')} · {style.yellow('TOOL')} · {style.bright_blue('WEB')} · {style.bright_cyan('DYSFUNCTION AI')}")
    print(f"  {style.dim('Thinking:')}  {cfg.thinking_mode}  {style.dim('(/think compact | stream | expanded | off · /cost on|off · Shift+Enter / Ctrl+J = newline)')}")
    print(f"  {style.dim('Commands:  /history · /undo · /cost · /model · /provider · /keys · /permissions · /search · /end_convo · /exit')}\n")

    ensure_default_docs()
    cohere_messages: list[dict[str, Any]] = []
    gemini_contents: list[dict[str, Any]] = []
    openai_messages: list[dict[str, Any]] = []
    thought_history: list[dict[str, Any]] = []
    summary_state: dict[str, str] = {"summary": ""}
    undo_state: dict[str, Any] = {"last_undo_root": None, "last_redo_root": None}
    session_id: str | None = None
    session_created_at: str | None = None

    def _reset_histories() -> None:
        nonlocal session_id, session_created_at
        for lst in (cohere_messages, gemini_contents, openai_messages):
            _SESSION_DOC_FPS.pop(id(lst), None)
            _SESSION_READ_CACHE.pop(id(lst), None)
        cohere_messages.clear()
        gemini_contents.clear()
        openai_messages.clear()
        thought_history.clear()
        summary_state["summary"] = ""
        undo_state["last_undo_root"] = None
        undo_state["last_redo_root"] = None
        session_id = None
        session_created_at = None

    def _persist_session() -> None:
        nonlocal session_id, session_created_at
        dialect = provider_dialect(cfg.provider)
        has_turns = bool(
            (dialect == "gemini" and gemini_contents)
            or (dialect == "cohere" and len(cohere_messages) > 1)
            or (dialect not in ("gemini", "cohere") and len(openai_messages) > 1)
        )
        if not has_turns:
            return
        try:
            saved_id, _p = save_conversation(
                session_id,
                provider=cfg.provider,
                dialect=dialect,
                model=cfg.active_model(),
                cwd=cwd,
                cohere_messages=cohere_messages,
                gemini_contents=gemini_contents,
                openai_messages=openai_messages,
                thought_history=thought_history,
                summary=summary_state.get("summary", ""),
                created_at=session_created_at,
            )
            session_id = saved_id
            if not session_created_at:
                from datetime import datetime as _dt

                session_created_at = _dt.now().isoformat(timespec="seconds")
        except OSError:
            pass

    def _resume_record(rec: dict[str, Any]) -> None:
        nonlocal cwd, session_id, session_created_at
        _reset_histories()
        if isinstance(rec.get("cohere_messages"), list):
            cohere_messages.extend(rec["cohere_messages"])
        if isinstance(rec.get("gemini_contents"), list):
            gemini_contents.extend(rec["gemini_contents"])
        if isinstance(rec.get("openai_messages"), list):
            openai_messages.extend(rec["openai_messages"])
        if isinstance(rec.get("thought_history"), list):
            thought_history.extend(rec["thought_history"])
        summary_state["summary"] = str(rec.get("summary") or "")
        session_id = str(rec.get("id") or "") or None
        session_created_at = str(rec.get("created_at") or "") or None
        rec_cwd = str(rec.get("cwd") or "").strip()
        if rec_cwd and Path(rec_cwd).is_dir():
            cwd = Path(rec_cwd).resolve()
        rec_turns = int(rec.get("turn_count") or 0)
        print(
            f"  {style.bright_green('✓')} Resumed '{rec.get('title', session_id)}' "
            f"{style.dim(f'({rec_turns} turn(s) · cwd={cwd})')}\n"
        )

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
                summary_state=summary_state,
                undo_state=undo_state,
            )
            _persist_session()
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
            user_input = _read_chat_input(style)
            print(_render_bottom_rule(style, style.green))
        except (EOFError, KeyboardInterrupt):
            print(f"\n  {style.dim('Session ended safely.')}")
            break
        if not user_input:
            continue

        if user_input.startswith("/") and not _is_real_path_prefix(user_input):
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
                    f"    /cost [on|off] Toggle Cost-Efficient Mode (coffee breaks + leaner caps; /eco)\n"
                    f"    /history       Browse, view JSON, delete, or resume saved chats (/hist, /resume)\n"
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
                if arg:
                    target_root = Path(arg.strip().strip('"').strip("'")).expanduser().resolve()
                else:
                    last_u = undo_state.get("last_undo_root")
                    if isinstance(last_u, Path) and (last_u / ".dysfunc-undo.json").exists():
                        target_root = last_u
                    elif (cwd / ".dysfunc-undo.json").exists():
                        target_root = cwd
                    else:
                        target_root = last_u if isinstance(last_u, Path) else cwd
                res = rollback_last_run(target_root)
                if not res.manifest_found:
                    print(f"  {style.yellow('!')} No .dysfunc-undo.json found in {target_root}.\n")
                else:
                    print(f"  {style.bright_green('✓')} Undid {res.restored} item(s) in {target_root} ({res.skipped} skipped).")
                    for d in res.details[:10]:
                        print(f"      {style.dim(d)}")
                    for w in res.system_warnings[:3]:
                        print(f"  {style.yellow('!')} {w}")
                    if res.redo_saved:
                        undo_state["last_redo_root"] = target_root
                        redo_msg = f'Saved .dysfunc-redo.json — run /redo or dysfunc redo "{target_root}" to re-apply.'
                        print(f"  {style.dim(redo_msg)}")
                    print("")
                continue
            if cmd == "/redo":
                if arg:
                    target_root = Path(arg.strip().strip('"').strip("'")).expanduser().resolve()
                else:
                    last_r = undo_state.get("last_redo_root")
                    if isinstance(last_r, Path) and (last_r / ".dysfunc-redo.json").exists():
                        target_root = last_r
                    elif (cwd / ".dysfunc-redo.json").exists():
                        target_root = cwd
                    else:
                        target_root = last_r if isinstance(last_r, Path) else cwd
                res = redo_last_undo(target_root)
                if not res.manifest_found:
                    print(f"  {style.yellow('!')} No .dysfunc-redo.json found in {target_root}.\n")
                else:
                    undo_state["last_undo_root"] = target_root
                    print(f"  {style.bright_green('✓')} Redid {res.restored} item(s) in {target_root} ({res.skipped} skipped).")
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
            if cmd in ("/cost", "/eco"):
                low_a = arg.lower()
                if low_a in ("on", "true", "1", "yes"):
                    cfg.cost_efficient_mode = True
                elif low_a in ("off", "false", "0", "no"):
                    cfg.cost_efficient_mode = False
                elif not low_a:
                    cfg.cost_efficient_mode = not cfg.cost_efficient_mode
                else:
                    print(f"  {style.yellow('!')} Usage: /cost [on|off] (current: {'ON' if cfg.cost_efficient_mode else 'OFF'})\n")
                    continue
                save_config(cfg)
                if cfg.cost_efficient_mode:
                    print(f"  {style.bright_green('✓')} Cost-Efficient Mode: ON — ~10s coffee breaks on really big rounds & ultra-brief replies.\n")
                else:
                    print(f"  {style.bright_green('✓')} Cost-Efficient Mode: OFF — full power, zero stripping or waits.\n")
                continue
            if cmd in ("/history", "/hist", "/chats", "/resume"):
                hparts = arg.split(maxsplit=1) if arg else []
                sub = hparts[0].lower() if hparts else ""
                sub_arg = hparts[1].strip() if len(hparts) > 1 else ""
                if sub in ("json", "view", "show"):
                    target = sub_arg
                    if not target:
                        items = list_conversations(limit=1)
                        if not items:
                            print(f"  {style.dim('No saved conversations yet.')}\n")
                            continue
                        target = items[0]["id"]
                    rec, rpath = load_conversation(target)
                    if rec is None or rpath is None:
                        print(f"  {style.red('!')} Conversation not found: {target}\n")
                    else:
                        print(render_section_header(style, "Conversation JSON", str(rpath)))
                        print(rpath.read_text(encoding="utf-8"))
                        print("")
                    continue
                if sub in ("delete", "del", "rm"):
                    if not sub_arg:
                        print(f"  {style.yellow('!')} Usage: /history delete <#|id>\n")
                    else:
                        ok, msg = delete_conversation(sub_arg)
                        print(f"  {style.bright_green('✓') if ok else style.red('!')} {msg}\n")
                    continue
                if sub == "resume" and sub_arg:
                    rec, _p = load_conversation(sub_arg)
                    if rec is None:
                        print(f"  {style.red('!')} Conversation not found: {sub_arg}\n")
                    else:
                        _resume_record(rec)
                    continue
                if cmd == "/resume" and arg:
                    rec, _p = load_conversation(arg)
                    if rec is None:
                        print(f"  {style.red('!')} Conversation not found: {arg}\n")
                    else:
                        _resume_record(rec)
                    continue
                items = list_conversations(limit=20)
                if not items:
                    print(f"  {style.dim(f'No saved conversations yet (stored in {get_history_dir()}).')}\n")
                    continue
                if sub == "list" or not sys.stdin.isatty():
                    print(render_section_header(style, "Saved Conversations", str(get_history_dir())))
                    for idx, it in enumerate(items, 1):
                        ts = (it.get("updated_at") or "").replace("T", " ")[:16]
                        tc = it["turn_count"]
                        sid = it["id"]
                        print(f"  {style.cyan(f'{idx:>2}.')} {it['title']}  {style.dim(f'[{ts} · {tc}t · {sid}]')}")
                    print(f"\n  {style.dim('Tip: /history resume <#|id> · /history json <#|id> · /history delete <#|id>')}\n")
                    continue
                menu_items = [
                    MenuItem(
                        it["id"],
                        it["title"],
                        detail=f"{(it.get('updated_at') or '').replace('T', ' ')[:16]} · {it['turn_count']}t · {it['provider']}/{it['model'] or '?'}",
                        badge=f"#{idx}",
                    )
                    for idx, it in enumerate(items, 1)
                ]
                menu_items.append(MenuItem("__cancel__", "Cancel", badge="BACK"))
                picked = select_menu("Resume a saved conversation:", menu_items, style)
                if picked and picked.key != "__cancel__":
                    rec, _p = load_conversation(picked.key)
                    if rec is not None:
                        _resume_record(rec)
                continue
            if cmd == "/clear":
                _reset_histories()
                print(f"  {style.dim('Conversation context & thought history cleared.')}\n")
                continue
            # Never send unknown /commands to the AI!
            hint = _suggest_slash_command(cmd)
            if hint:
                print(f"  {style.yellow('!')} Unknown command '{cmd}'. Did you mean '{hint}'? {style.dim('(Type /help — not sent to AI.)')}\n")
            else:
                print(f"  {style.yellow('!')} Unknown command '{cmd}'. {style.dim('(Type /help — not sent to AI.)')}\n")
            continue

        if _handle_prompt(user_input):
            return 0

    return 0
