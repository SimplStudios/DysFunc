"""Permission-gated DysFunc AI tool suite (Open, Read, Write, Admin)."""

from __future__ import annotations

import base64
import json
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .ai_skills import list_all_skills
from .commands import _parse_ext_list, _quarantine_or_unlink, filter_entries
from .config import AIPermissions, DysFuncConfig, save_config
from .declutter import DeclutterOptions, analyze_declutter, apply_declutter
from .drives import discover_locations
from .metadata import apply_file_metadata
from .organizer import (
    analyze_sequence,
    apply_organize,
    plan_music_order,
    plan_smart_sequence,
    plan_sort_alphabetical,
    plan_sort_by_date,
    plan_sort_by_type,
)
from .platform_check import is_protected_path
from .polish import (
    apply_rename_doctor,
    build_storage_snapshot,
    find_empty_folders,
    find_music_folders,
    find_ugly_names,
    generate_m3u_playlists,
    sweep_empty_folders,
)
from .scanner import fast_scan
from .undo import (
    TIMESHIFT_NOTE,
    UndoLog,
    format_size_delta,
    list_quarantine,
    load_receipt,
    redo_last_undo,
    rollback_last_run,
)
from .utils import (
    AUDIO_EXTENSIONS,
    categorize_extension,
    detect_format_label,
    format_bytes,
    parse_duration_seconds,
    parse_size,
    read_audio_tag,
    sha256_file,
)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    permission: str  # "open" | "read" | "write" | "admin" | "none"
    description: str
    parameters: dict[str, Any]


TOOL_SPECS: list[ToolSpec] = [
    # ── OPEN tools ────────────────────────────────────────────────────────────
    ToolSpec(
        name="discover_drives",
        permission="open",
        description="List mounted removable drives (USB, SD, MP3 players, MTP phones) and common user directories.",
        parameters={"type": "object", "properties": {}, "required": []},
    ),
    ToolSpec(
        name="list_directory",
        permission="open",
        description="List immediate files and subdirectories inside a directory with sizes and modified dates.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory path to open."},
                "include_hidden": {"type": "boolean", "description": "Include dotfiles."},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="scan_directory",
        permission="open",
        description="Fast metadata index of a directory tree (profile, counts, total bytes, category summary).",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Directory path to index."}},
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="find_files",
        permission="open",
        description="Search files by glob pattern, extension, size threshold, age, empty flag, or category.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "pattern": {"type": "string", "description": "Glob pattern like '*.mp3' or 'IMG_*'."},
                "ext": {"type": "string", "description": "Comma-separated extensions like '.log,.tmp'."},
                "larger": {"type": "string", "description": "Min size like '10M', '500K'."},
                "smaller": {"type": "string", "description": "Max size like '1M', '0B'."},
                "older": {"type": "string", "description": "Min age like '30d', '12h'."},
                "empty_only": {"type": "boolean"},
                "category": {"type": "string"},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="disk_stats",
        permission="open",
        description="Return disk usage category breakdown and top largest files in a directory.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "top": {"type": "integer", "description": "Number of largest files to list (default 8)."},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="music_audit",
        permission="open",
        description="Inspect numeric sequence prefixes (like '001 - Mood fr.mp3'), pad widths, gaps, collisions, and mixed numbered/unnumbered files.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "recursive": {"type": "boolean"},
            },
            "required": ["path"],
        },
    ),
    # ── READ tools ────────────────────────────────────────────────────────────
    ToolSpec(
        name="read_file",
        permission="read",
        description="Read text content from a file (with optional start_line/max_lines). Blocks critical system paths unless Admin is enabled.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_line": {"type": "integer"},
                "max_lines": {"type": "integer"},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="search_text",
        permission="read",
        description="Search for a substring inside text files within a directory.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "query": {"type": "string"},
                "max_results": {"type": "integer"},
            },
            "required": ["path", "query"],
        },
    ),
    ToolSpec(
        name="file_info",
        permission="read",
        description="Inspect inode, mode/permissions, size, mtime, magic-byte signature, SHA-256 digest, and ID3 tags.",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="find_duplicates",
        permission="read",
        description="Detect duplicate files (same-folder by default, optional cross_folder or SHA-256 content hash).",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "cross_folder": {"type": "boolean"},
                "content_hash": {"type": "boolean"},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="check_integrity",
        permission="read",
        description="Check files for 0-byte empties, dangling symlinks, and corrupted magic headers.",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="inspect_trash",
        permission="read",
        description="List files currently stored inside .dysfunc_trash quarantine for a directory.",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    ),
    # ── WRITE tools ───────────────────────────────────────────────────────────
    ToolSpec(
        name="write_file",
        permission="write",
        description=(
            "Create or overwrite ANY file type directly in a folder (code, config, HTML, SVG, JSON, shell scripts, "
            "or binary files via content_base64). Records Undo/Redo receipt with previous & current file size."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Target file path (relative to default workspace if not absolute)."},
                "content": {"type": "string", "description": "UTF-8 text content."},
                "content_base64": {"type": "string", "description": "Base64-encoded bytes for binary file creation."},
                "executable": {"type": "boolean", "description": "If true, chmod +x after writing (great for scripts)."},
                "overwrite": {"type": "boolean", "description": "Allow overwriting an existing file (default true)."},
                "receipt_root": {"type": "string", "description": "Optional directory where .dysfunc-undo.json is stored."},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="create_directory",
        permission="write",
        description="Create a folder (including nested parent directories) and record it in the Undo/Redo receipt.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "receipt_root": {"type": "string"},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="batch_create_files",
        permission="write",
        description="Create multiple files of any type inside a base folder in one single Undo/Redo receipt.",
        parameters={
            "type": "object",
            "properties": {
                "root": {"type": "string", "description": "Base folder to create files inside."},
                "files": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "Relative path inside root (or absolute)."},
                            "content": {"type": "string"},
                            "content_base64": {"type": "string"},
                            "executable": {"type": "boolean"},
                        },
                        "required": ["path"],
                    },
                },
            },
            "required": ["root", "files"],
        },
    ),
    ToolSpec(
        name="edit_file",
        permission="write",
        description="Replace an exact substring inside a text file and save an Undo/Redo snapshot with before/after file sizes.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
                "receipt_root": {"type": "string"},
            },
            "required": ["path", "old_text", "new_text"],
        },
    ),
    ToolSpec(
        name="patch_file",
        permission="write",
        description="Append text, replace multiple text chunks, or replace a 1-indexed line range with full Undo/Redo receipt.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "append": {"type": "string", "description": "Text to append to the end of the file."},
                "replacements": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "old_text": {"type": "string"},
                            "new_text": {"type": "string"},
                        },
                        "required": ["old_text", "new_text"],
                    },
                },
                "start_line": {"type": "integer", "description": "1-indexed start line for range replacement."},
                "end_line": {"type": "integer", "description": "1-indexed inclusive end line for range replacement."},
                "replacement_text": {"type": "string", "description": "Text to put in place of start_line..end_line."},
                "receipt_root": {"type": "string"},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="edit_metadata",
        permission="write",
        description=(
            "Edit file metadata: modified/accessed timestamps (ISO date or epoch), POSIX octal mode (e.g. '0755'), "
            "and MP3 ID3v2.3 tags (title, artist, album, track, year, genre). Records Undo/Redo receipt & sizes."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "mtime": {"type": "string", "description": "ISO timestamp like '2025-06-01T14:30:00' or epoch seconds."},
                "atime": {"type": "string", "description": "ISO timestamp or epoch seconds."},
                "mode": {"type": "string", "description": "Octal POSIX permissions like '0644' or '755'."},
                "id3": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "artist": {"type": "string"},
                        "album": {"type": "string"},
                        "track": {"type": "string"},
                        "year": {"type": "string"},
                        "genre": {"type": "string"},
                    },
                },
                "receipt_root": {"type": "string"},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="delete_files",
        permission="write",
        description="Quarantine (default) or permanently delete one or more files. Saves an undo manifest when quarantined.",
        parameters={
            "type": "object",
            "properties": {
                "paths": {"type": "array", "items": {"type": "string"}, "description": "File paths to remove."},
                "root": {"type": "string", "description": "Base directory for .dysfunc_trash & undo manifest."},
                "permanent": {"type": "boolean", "description": "If true, permanently unlink instead of quarantining."},
            },
            "required": ["paths"],
        },
    ),
    ToolSpec(
        name="organize_files",
        permission="write",
        description="Organize files/dirs using DysFunc strategies: smart sequence (preserves '001' width!), id3 music order, type, date, or alpha.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "strategy": {"type": "string", "enum": ["number", "music", "type", "date", "alpha"]},
                "mode": {"type": "string", "enum": ["append", "pad", "gaps", "reindex"]},
                "sort_by": {"type": "string", "enum": ["mtime_asc", "mtime_desc", "name", "id3", "size_desc"]},
                "recursive": {"type": "boolean"},
                "include_artist": {"type": "boolean"},
                "dry_run": {"type": "boolean"},
            },
            "required": ["path", "strategy"],
        },
    ),
    ToolSpec(
        name="sanitize_names",
        permission="write",
        description="Run FAT32 / MP3-player Rename Doctor to fix %20, illegal characters, and double extensions.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "dry_run": {"type": "boolean"},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="prune_empty_dirs",
        permission="write",
        description="Remove empty subdirectories bottom-up (never removes the root directory).",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "dry_run": {"type": "boolean"},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="create_playlist",
        permission="write",
        description="Generate ordered relative playlist.m3u files for audio directories with 2+ songs.",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="restore_undo",
        permission="write",
        description=(
            "LIFO rollback of the last DysFunc run using .dysfunc-undo.json (and writes .dysfunc-redo.json). "
            "Reports previous & current file sizes. Cannot roll back Linux system files (use Timeshift)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "dry_run": {"type": "boolean"},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="redo_last_undo",
        permission="write",
        description="Re-apply actions from .dysfunc-redo.json after an undo (restores .dysfunc-undo.json).",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "dry_run": {"type": "boolean"},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="inspect_receipt",
        permission="read",
        description="Inspect .dysfunc-undo.json or .dysfunc-redo.json receipt showing actions and previous/current file sizes.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "which": {"type": "string", "enum": ["undo", "redo"]},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="configure_default_folders",
        permission="none",
        description="View, set the default coding workspace, or add/remove saved default folders in DysFunc config.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "set_workspace", "add", "remove"]},
                "path": {"type": "string"},
            },
            "required": ["action"],
        },
    ),
    ToolSpec(
        name="list_skills",
        permission="none",
        description="List built-in and custom DysFunc AI agent skills available in this session.",
        parameters={"type": "object", "properties": {}, "required": []},
    ),
    # ── ADMIN tool (OFF by default — DANGEROUS) ───────────────────────────────
    ToolSpec(
        name="run_shell_command",
        permission="admin",
        description="DANGEROUS (requires Admin=ON): execute a Linux shell command and return stdout/stderr/exit code.",
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Shell command to execute."},
                "cwd": {"type": "string", "description": "Optional working directory."},
            },
            "required": ["command"],
        },
    ),
    # ── Conversation lifecycle helper ─────────────────────────────────────────
    ToolSpec(
        name="end_conversation",
        permission="none",
        description="Call ONLY after asking the user to confirm they want to end the chat and receiving their confirmation.",
        parameters={
            "type": "object",
            "properties": {"farewell": {"type": "string"}},
            "required": [],
        },
    ),
]

TOOL_SPEC_BY_NAME: dict[str, ToolSpec] = {t.name: t for t in TOOL_SPECS}


def format_permissions_summary(perms: AIPermissions) -> str:
    return (
        f"Open={'ON' if perms.open else 'OFF'}, "
        f"Read={'ON' if perms.read else 'OFF'}, "
        f"Write={'ON' if perms.write else 'OFF'}, "
        f"Admin={'ON (DANGEROUS)' if perms.admin else 'OFF'}"
    )


def _perm_denied(perm: str, tool_name: str) -> dict[str, Any]:
    label = perm.upper()
    return {
        "ok": False,
        "error": (
            f"Permission denied: '{tool_name}' requires [{label}] permission, which is currently OFF "
            f"in DysFunc settings. Politely tell the user they can enable it with `dysfunc settings` or `/permissions`."
        ),
    }


def _check_path_access(path: Path, perms: AIPermissions, for_write: bool = False) -> dict[str, Any] | None:
    if is_protected_path(path) and not perms.admin:
        kind = "modify" if for_write else "access"
        return {
            "ok": False,
            "error": (
                f"Blocked: cannot {kind} protected Linux system path '{path}' while [ADMIN] permission is OFF. "
                "Explain this clearly to the user."
            ),
        }
    return None


def _resolve_user_path(raw: str) -> Path:
    return Path(os.path.expanduser(raw))


def execute_tool(name: str, args: dict[str, Any], cfg: DysFuncConfig) -> tuple[dict[str, Any], bool]:
    """
    Execute a tool strictly enforcing Open/Read/Write/Admin permissions.
    Returns (result_dict, should_end_chat).
    """
    spec = TOOL_SPEC_BY_NAME.get(name)
    if spec is None:
        return {"ok": False, "error": f"Unknown tool: {name}"}, False

    perms = cfg.permissions
    if spec.permission == "open" and not perms.open:
        return _perm_denied("open", name), False
    if spec.permission == "read" and not perms.read:
        return _perm_denied("read", name), False
    if spec.permission == "write" and not perms.write:
        return _perm_denied("write", name), False
    if spec.permission == "admin" and not perms.admin:
        return _perm_denied("admin", name), False

    try:
        if name == "end_conversation":
            return {"ok": True, "farewell": str(args.get("farewell") or "Have a wonderful day!")}, True

        if name == "discover_drives":
            locs = discover_locations()
            return {
                "ok": True,
                "count": len(locs),
                "locations": [
                    {"label": l.label, "path": str(l.path), "kind": l.kind, "detail": l.detail}
                    for l in locs[:40]
                ],
            }, False

        if name == "list_directory":
            p = _resolve_user_path(args["path"])
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            include_hidden = bool(args.get("include_hidden", False))
            items = []
            with os.scandir(p) as it:
                for entry in sorted(it, key=lambda e: e.name.casefold()):
                    if not include_hidden and entry.name.startswith("."):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                        items.append({
                            "name": entry.name,
                            "type": "symlink" if entry.is_symlink() else ("dir" if entry.is_dir(follow_symlinks=False) else "file"),
                            "size": st.st_size,
                            "size_human": format_bytes(st.st_size),
                            "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                        })
                    except OSError:
                        items.append({"name": entry.name, "type": "unreadable"})
                    if len(items) >= 200:
                        break
            return {"ok": True, "path": str(p.resolve()), "count": len(items), "entries": items}, False

        if name == "scan_directory":
            p = _resolve_user_path(args["path"])
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            idx = fast_scan(p.resolve())
            pk, pl = idx.detect_profile()
            return {
                "ok": True,
                "path": str(idx.root),
                "profile": pk,
                "profile_label": pl,
                "dirs": len(idx.folders),
                "files": len(idx.files),
                "total_bytes": idx.total_size,
                "total_human": format_bytes(idx.total_size),
                "categories": [
                    {"category": c, "count": cnt, "bytes": sz, "human": format_bytes(sz)}
                    for c, cnt, sz in idx.category_summary()
                ],
                "top_dirs": [f.name for f in idx.folders if f.depth == 1][:30],
            }, False

        if name == "find_files":
            p = _resolve_user_path(args["path"])
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            idx = fast_scan(p.resolve())
            larger_b = parse_size(args["larger"]) if args.get("larger") else None
            smaller_b = parse_size(args["smaller"]) if args.get("smaller") else None
            older_s = parse_duration_seconds(args["older"]) if args.get("older") else None
            matches = filter_entries(
                idx.files,
                pattern=args.get("pattern"),
                exts=_parse_ext_list(args.get("ext")),
                larger_bytes=larger_b,
                smaller_bytes=smaller_b,
                older_seconds=older_s,
                empty_only=bool(args.get("empty_only", False)),
                category=args.get("category"),
            )
            return {
                "ok": True,
                "count": len(matches),
                "matches": [
                    {
                        "path": str(f.path),
                        "size_human": format_bytes(f.size),
                        "mtime": datetime.fromtimestamp(f.mtime).strftime("%Y-%m-%d") if f.mtime > 0 else "",
                    }
                    for f in matches[:80]
                ],
            }, False

        if name == "disk_stats":
            p = _resolve_user_path(args["path"])
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            idx = fast_scan(p.resolve())
            cats, big = build_storage_snapshot(idx, top_n=int(args.get("top", 8)))
            return {
                "ok": True,
                "total_human": format_bytes(idx.total_size),
                "files": len(idx.files),
                "categories": [{"category": c, "count": cnt, "human": format_bytes(sz)} for c, cnt, sz in cats],
                "largest": [{"path": r, "human": format_bytes(sz)} for r, sz in big],
            }, False

        if name == "music_audit":
            p = _resolve_user_path(args["path"])
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            root = p.resolve()
            dirs = [root]
            if args.get("recursive", True):
                dirs.extend(f.path for f in fast_scan(root).folders)
            audits = []
            for d in dirs[:50]:
                rep = analyze_sequence(d, is_dir_group=False)
                if rep.total_items == 0:
                    continue
                audits.append({
                    "dir": str(d),
                    "is_audio_folder": rep.is_audio_folder,
                    "numbered_count": len(rep.numbered),
                    "unnumbered_count": len(rep.unnumbered),
                    "detected_pad_width": rep.detected_width,
                    "gaps": rep.gaps[:12],
                    "duplicate_numbers": rep.duplicate_numbers[:12],
                    "is_mixed": rep.is_mixed,
                    "is_clean": rep.is_clean,
                    "summary": rep.status_summary(),
                })
            return {"ok": True, "audits": audits}, False

        if name == "read_file":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=False)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_file():
                return {"ok": False, "error": f"File not found: {p}"}, False
            start = max(1, int(args.get("start_line", 1)))
            max_lines = min(400, max(1, int(args.get("max_lines", 200))))
            with p.open("r", encoding="utf-8", errors="replace") as fh:
                all_lines = fh.readlines()
            slice_lines = all_lines[start - 1 : start - 1 + max_lines]
            content = "".join(slice_lines)
            if len(content) > 24000:
                content = content[:24000] + "\n...[truncated]"
            return {
                "ok": True,
                "path": str(p),
                "total_lines": len(all_lines),
                "start_line": start,
                "content": content,
            }, False

        if name == "search_text":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=False)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            query = str(args["query"]).casefold()
            max_res = min(50, max(1, int(args.get("max_results", 25))))
            hits = []
            idx = fast_scan(p.resolve())
            for f in idx.files:
                if f.size > 2 * 1024 * 1024:
                    continue
                if _check_path_access(f.path, perms, for_write=False):
                    continue
                try:
                    text = f.path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                for line_no, line in enumerate(text.splitlines(), start=1):
                    if query in line.casefold():
                        hits.append({"path": str(f.path), "line": line_no, "snippet": line.strip()[:160]})
                        if len(hits) >= max_res:
                            return {"ok": True, "hits": hits, "truncated": True}, False
            return {"ok": True, "hits": hits, "truncated": False}, False

        if name == "file_info":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=False)
            if blocked:
                return blocked, False
            if not (p.exists() or p.is_symlink()):
                return {"ok": False, "error": f"Not found: {p}"}, False
            st = os.lstat(p)
            info: dict[str, Any] = {
                "ok": True,
                "path": str(p),
                "inode": st.st_ino,
                "mode": oct(st.st_mode & 0o7777),
                "size": st.st_size,
                "size_human": format_bytes(st.st_size),
                "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                "category": categorize_extension(p.name),
            }
            if p.is_file() and not p.is_symlink():
                info["signature"] = detect_format_label(p)
                if st.st_size <= 64 * 1024 * 1024:
                    info["sha256"] = sha256_file(p)
                if p.suffix.lower() in AUDIO_EXTENSIONS:
                    t = read_audio_tag(p)
                    info["id3"] = {"track": t.track, "title": t.title, "artist": t.artist, "album": t.album}
            return info, False

        if name == "find_duplicates":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=False)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            idx = fast_scan(p.resolve())
            plan = analyze_declutter(
                idx,
                DeclutterOptions(
                    same_folder_duplicates=True,
                    cross_folder_duplicates=bool(args.get("cross_folder", False)),
                    content_hash_duplicates=bool(args.get("content_hash", False)),
                    detect_corrupted=False,
                    include_junk=False,
                ),
            )
            return {
                "ok": True,
                "count": len(plan.items),
                "total_human": format_bytes(plan.total_bytes),
                "items": [
                    {"path": str(i.entry.path), "size_human": format_bytes(i.entry.size), "reason": i.reason}
                    for i in plan.items[:60]
                ],
            }, False

        if name == "check_integrity":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=False)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            idx = fast_scan(p.resolve())
            plan = analyze_declutter(
                idx,
                DeclutterOptions(
                    same_folder_duplicates=False,
                    cross_folder_duplicates=False,
                    content_hash_duplicates=False,
                    detect_corrupted=True,
                    include_junk=False,
                ),
            )
            return {
                "ok": True,
                "scanned": len(idx.files),
                "issues_count": len(plan.items),
                "issues": [
                    {"path": str(i.entry.path), "size_human": format_bytes(i.entry.size), "reason": i.reason}
                    for i in plan.items[:60]
                ],
            }, False

        if name == "inspect_trash":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=False)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            items = list_quarantine(p.resolve())
            return {
                "ok": True,
                "count": len(items),
                "total_human": format_bytes(sum(sz for _, sz in items)),
                "items": [{"path": str(fp), "size_human": format_bytes(sz)} for fp, sz in items[:60]],
            }, False

        if name == "list_skills":
            skills = list_all_skills()
            return {
                "ok": True,
                "count": len(skills),
                "skills": [
                    {"name": s.name, "summary": s.summary, "guidance": s.guidance, "source": s.source}
                    for s in skills
                ],
            }, False

        if name == "configure_default_folders":
            action = str(args.get("action", "list"))
            if action == "list":
                return {
                    "ok": True,
                    "default_workspace": cfg.default_workspace,
                    "default_folders": list(cfg.default_folders),
                }, False
            raw_path = str(args.get("path", "")).strip()
            if not raw_path:
                return {"ok": False, "error": "Provide a folder path."}, False
            resolved = str(_resolve_user_path(raw_path).resolve())
            if action == "set_workspace":
                wp = Path(resolved)
                if not wp.exists():
                    if not perms.write:
                        return _perm_denied("write", name), False
                    wp.mkdir(parents=True, exist_ok=True)
                cfg.default_workspace = resolved
                if resolved not in cfg.default_folders:
                    cfg.default_folders.append(resolved)
                save_config(cfg)
                return {
                    "ok": True,
                    "default_workspace": cfg.default_workspace,
                    "default_folders": list(cfg.default_folders),
                }, False
            if action == "add":
                if resolved not in cfg.default_folders:
                    cfg.default_folders.append(resolved)
                if not cfg.default_workspace:
                    cfg.default_workspace = resolved
                save_config(cfg)
                return {"ok": True, "default_workspace": cfg.default_workspace, "default_folders": list(cfg.default_folders)}, False
            if action == "remove":
                cfg.default_folders = [f for f in cfg.default_folders if f != resolved]
                if cfg.default_workspace == resolved:
                    cfg.default_workspace = cfg.default_folders[0] if cfg.default_folders else ""
                save_config(cfg)
                return {"ok": True, "default_workspace": cfg.default_workspace, "default_folders": list(cfg.default_folders)}, False
            return {"ok": False, "error": f"Unknown action: {action}"}, False

        if name == "write_file":
            p = _resolve_user_path(args["path"])
            if not p.is_absolute() and cfg.default_workspace:
                p = Path(cfg.default_workspace) / p
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            overwrite = bool(args.get("overwrite", True))
            if p.exists() and not overwrite:
                return {"ok": False, "error": f"File already exists and overwrite=False: {p}"}, False
            if args.get("content_base64") is not None:
                raw_bytes = base64.b64decode(str(args["content_base64"]))
            elif args.get("content") is not None:
                raw_bytes = str(args["content"]).encode("utf-8")
            else:
                raw_bytes = b""
            existed = p.exists() and p.is_file()
            prev_bytes = p.read_bytes() if existed else None
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw_bytes)
            if args.get("executable"):
                try:
                    os.chmod(p, (p.stat().st_mode & 0o7777) | 0o111)
                except OSError:
                    pass
            r_root = _resolve_user_path(args["receipt_root"]).resolve() if args.get("receipt_root") else p.parent.resolve()
            undo_log = UndoLog(root=r_root)
            if existed and prev_bytes is not None:
                undo_log.record_edit(p.resolve(), prev_bytes, raw_bytes, note="AI write_file overwrite")
            else:
                undo_log.record_create(p.resolve(), len(raw_bytes), note="AI write_file create")
            undo_log.save(retention_days=cfg.retention_days)
            resp: dict[str, Any] = {
                "ok": True,
                "path": str(p.resolve()),
                "action": "overwritten" if existed else "created",
                "prev_size": len(prev_bytes) if prev_bytes is not None else None,
                "new_size": len(raw_bytes),
                "size_summary": format_size_delta(len(prev_bytes) if prev_bytes is not None else None, len(raw_bytes)),
            }
            if undo_log.system_warnings:
                resp["timeshift_note"] = TIMESHIFT_NOTE
                resp["system_warnings"] = undo_log.system_warnings
            return resp, False

        if name == "create_directory":
            p = _resolve_user_path(args["path"])
            if not p.is_absolute() and cfg.default_workspace:
                p = Path(cfg.default_workspace) / p
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            already = p.exists()
            p.mkdir(parents=True, exist_ok=True)
            r_root = _resolve_user_path(args["receipt_root"]).resolve() if args.get("receipt_root") else p.parent.resolve()
            undo_log = UndoLog(root=r_root)
            if not already:
                undo_log.record_mkdir(p.resolve(), note="AI create_directory")
                undo_log.save(retention_days=cfg.retention_days)
            return {"ok": True, "path": str(p.resolve()), "created": not already}, False

        if name == "batch_create_files":
            root = _resolve_user_path(args["root"]).resolve()
            blocked = _check_path_access(root, perms, for_write=True)
            if blocked:
                return blocked, False
            file_specs = args.get("files", [])
            if not isinstance(file_specs, list) or not file_specs:
                return {"ok": False, "error": "Provide a non-empty list of files."}, False
            root.mkdir(parents=True, exist_ok=True)
            undo_log = UndoLog(root=root)
            created_info = []
            for spec_item in file_specs:
                if not isinstance(spec_item, dict) or not spec_item.get("path"):
                    continue
                rel = Path(str(spec_item["path"]))
                target = rel if rel.is_absolute() else (root / rel)
                t_blocked = _check_path_access(target, perms, for_write=True)
                if t_blocked:
                    return t_blocked, False
                if spec_item.get("content_base64") is not None:
                    raw_bytes = base64.b64decode(str(spec_item["content_base64"]))
                else:
                    raw_bytes = str(spec_item.get("content", "")).encode("utf-8")
                existed = target.exists() and target.is_file()
                prev_bytes = target.read_bytes() if existed else None
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw_bytes)
                if spec_item.get("executable"):
                    try:
                        os.chmod(target, (target.stat().st_mode & 0o7777) | 0o111)
                    except OSError:
                        pass
                if existed and prev_bytes is not None:
                    undo_log.record_edit(target.resolve(), prev_bytes, raw_bytes, note="AI batch_create overwrite")
                else:
                    undo_log.record_create(target.resolve(), len(raw_bytes), note="AI batch_create")
                created_info.append({
                    "path": str(target.resolve()),
                    "prev_size": len(prev_bytes) if prev_bytes is not None else None,
                    "new_size": len(raw_bytes),
                    "size_summary": format_size_delta(len(prev_bytes) if prev_bytes is not None else None, len(raw_bytes)),
                })
            undo_log.save(retention_days=cfg.retention_days)
            resp = {"ok": True, "root": str(root), "count": len(created_info), "files": created_info}
            if undo_log.system_warnings:
                resp["timeshift_note"] = TIMESHIFT_NOTE
            return resp, False

        if name == "edit_file":
            p = _resolve_user_path(args["path"])
            if not p.is_absolute() and cfg.default_workspace:
                p = Path(cfg.default_workspace) / p
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_file():
                return {"ok": False, "error": f"File not found: {p}"}, False
            prev_bytes = p.read_bytes()
            text = prev_bytes.decode("utf-8")
            old = str(args["old_text"])
            if old not in text:
                return {"ok": False, "error": "old_text not found verbatim in file."}, False
            new_text = text.replace(old, str(args["new_text"]), 1)
            new_bytes = new_text.encode("utf-8")
            p.write_bytes(new_bytes)
            r_root = _resolve_user_path(args["receipt_root"]).resolve() if args.get("receipt_root") else p.parent.resolve()
            undo_log = UndoLog(root=r_root)
            undo_log.record_edit(p.resolve(), prev_bytes, new_bytes, note="AI edit_file")
            undo_log.save(retention_days=cfg.retention_days)
            resp = {
                "ok": True,
                "path": str(p.resolve()),
                "prev_size": len(prev_bytes),
                "new_size": len(new_bytes),
                "size_summary": format_size_delta(len(prev_bytes), len(new_bytes)),
            }
            if undo_log.system_warnings:
                resp["timeshift_note"] = TIMESHIFT_NOTE
            return resp, False

        if name == "patch_file":
            p = _resolve_user_path(args["path"])
            if not p.is_absolute() and cfg.default_workspace:
                p = Path(cfg.default_workspace) / p
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_file():
                return {"ok": False, "error": f"File not found: {p}"}, False
            prev_bytes = p.read_bytes()
            text = prev_bytes.decode("utf-8")
            applied_ops = 0

            if args.get("start_line") is not None and args.get("end_line") is not None:
                lines = text.splitlines(keepends=True)
                s_idx = max(0, int(args["start_line"]) - 1)
                e_idx = min(len(lines), int(args["end_line"]))
                rep = str(args.get("replacement_text", ""))
                if rep and not rep.endswith("\n") and e_idx < len(lines):
                    rep += "\n"
                lines[s_idx:e_idx] = [rep] if rep else []
                text = "".join(lines)
                applied_ops += 1

            reps = args.get("replacements") or []
            for ch in reps:
                if not isinstance(ch, dict):
                    continue
                old_t = str(ch.get("old_text", ""))
                new_t = str(ch.get("new_text", ""))
                if old_t not in text:
                    return {"ok": False, "error": f"Chunk not found verbatim: {old_t[:60]}"}, False
                text = text.replace(old_t, new_t, 1)
                applied_ops += 1

            if args.get("append") is not None:
                text += str(args["append"])
                applied_ops += 1

            if applied_ops == 0:
                return {"ok": False, "error": "No patch operation provided (append, replacements, or start_line/end_line)."}, False
            new_bytes = text.encode("utf-8")
            p.write_bytes(new_bytes)
            r_root = _resolve_user_path(args["receipt_root"]).resolve() if args.get("receipt_root") else p.parent.resolve()
            undo_log = UndoLog(root=r_root)
            undo_log.record_edit(p.resolve(), prev_bytes, new_bytes, note=f"AI patch_file ({applied_ops} op)")
            undo_log.save(retention_days=cfg.retention_days)
            resp = {
                "ok": True,
                "path": str(p.resolve()),
                "ops_applied": applied_ops,
                "prev_size": len(prev_bytes),
                "new_size": len(new_bytes),
                "size_summary": format_size_delta(len(prev_bytes), len(new_bytes)),
            }
            if undo_log.system_warnings:
                resp["timeshift_note"] = TIMESHIFT_NOTE
            return resp, False

        if name == "edit_metadata":
            p = _resolve_user_path(args["path"])
            if not p.is_absolute() and cfg.default_workspace:
                p = Path(cfg.default_workspace) / p
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            if not p.exists():
                return {"ok": False, "error": f"Not found: {p}"}, False
            res_meta = apply_file_metadata(
                p.resolve(),
                mtime=args.get("mtime"),
                atime=args.get("atime"),
                mode=args.get("mode"),
                id3=args.get("id3") if isinstance(args.get("id3"), dict) else None,
            )
            r_root = _resolve_user_path(args["receipt_root"]).resolve() if args.get("receipt_root") else p.parent.resolve()
            undo_log = UndoLog(root=r_root)
            undo_log.record_metadata(
                p.resolve(),
                meta_before=res_meta["before"],
                meta_after=res_meta["after"],
                prev_bytes=res_meta["prev_bytes"],
                new_bytes=res_meta["new_bytes"],
                prev_size=res_meta["prev_size"],
                new_size=res_meta["new_size"],
                note=f"AI edit_metadata ({', '.join(res_meta['changed']) or 'no-op'})",
            )
            undo_log.save(retention_days=cfg.retention_days)
            resp = {
                "ok": True,
                "path": str(p.resolve()),
                "changed": res_meta["changed"],
                "prev_size": res_meta["prev_size"],
                "new_size": res_meta["new_size"],
                "size_summary": format_size_delta(res_meta["prev_size"], res_meta["new_size"]),
                "before": res_meta["before"],
                "after": res_meta["after"],
            }
            if undo_log.system_warnings:
                resp["timeshift_note"] = TIMESHIFT_NOTE
            return resp, False

        if name == "delete_files":
            raw_paths = args.get("paths", [])
            if not isinstance(raw_paths, list) or not raw_paths:
                return {"ok": False, "error": "Provide a non-empty list of paths."}, False
            targets: list[Path] = []
            for rp in raw_paths:
                p = _resolve_user_path(str(rp))
                blocked = _check_path_access(p, perms, for_write=True)
                if blocked:
                    return blocked, False
                targets.append(p)
            root = _resolve_user_path(args["root"]).resolve() if args.get("root") else targets[0].parent.resolve()
            permanent = bool(args.get("permanent", False))
            undo_log = UndoLog(root=root)
            handled, freed, errs = _quarantine_or_unlink(root, targets, permanent=permanent, dry_run=False, undo_log=undo_log)
            if not permanent and undo_log.has_actions:
                undo_log.save(retention_days=cfg.retention_days)
            return {
                "ok": True,
                "handled": handled,
                "mode": "permanent" if permanent else "quarantine",
                "reclaimed_human": format_bytes(freed),
                "errors": errs,
            }, False

        if name == "organize_files":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            root = p.resolve()
            strategy = str(args.get("strategy", "number"))
            mode_map = {"append": "append", "pad": "pad_only", "gaps": "gaps_only", "reindex": "reindex"}
            recursive = bool(args.get("recursive", True))
            if strategy == "number":
                plan = plan_smart_sequence(
                    root,
                    mode=mode_map.get(str(args.get("mode", "append")), "append"),
                    sort_by=str(args.get("sort_by", "mtime_asc")),
                    recursive=recursive,
                    include_folders=True,
                    include_files=True,
                )
            elif strategy == "music":
                plan = plan_music_order(root, recursive=recursive, include_artist=bool(args.get("include_artist", False)))
            elif strategy == "type":
                plan = plan_sort_by_type(root, recursive=recursive)
            elif strategy == "date":
                plan = plan_sort_by_date(root, recursive=recursive)
            else:
                plan = plan_sort_alphabetical(root)

            dry_run = bool(args.get("dry_run", False))
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "planned": len(plan.ops),
                    "preview": [f"{op.src.name} -> {op.dst.name}" for op in plan.ops[:30]],
                }, False
            undo_log = UndoLog(root=root)
            res = apply_organize(plan, undo_log=undo_log)
            if undo_log.has_actions:
                undo_log.save(retention_days=cfg.retention_days)
            return {
                "ok": True,
                "applied": res.applied,
                "notes": plan.notes,
                "errors": res.errors[:10],
            }, False

        if name == "sanitize_names":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            root = p.resolve()
            ops = find_ugly_names(root)
            if args.get("dry_run", False):
                return {"ok": True, "dry_run": True, "planned": len(ops), "preview": [f"{o.src.name} -> {o.dst.name}" for o in ops[:30]]}, False
            undo_log = UndoLog(root=root)
            cnt, errs = apply_rename_doctor(ops, undo_log=undo_log)
            if undo_log.has_actions:
                undo_log.save(retention_days=cfg.retention_days)
            return {"ok": True, "sanitized": cnt, "errors": errs}, False

        if name == "prune_empty_dirs":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            empties = find_empty_folders(p.resolve())
            if args.get("dry_run", False):
                return {"ok": True, "dry_run": True, "planned": len(empties), "dirs": [str(d) for d in empties[:30]]}, False
            cnt, errs = sweep_empty_folders(empties)
            return {"ok": True, "removed": cnt, "errors": errs}, False

        if name == "create_playlist":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            mfolders = find_music_folders(p.resolve())
            cnt, errs = generate_m3u_playlists(mfolders)
            return {"ok": True, "created": cnt, "errors": errs}, False

        if name == "inspect_receipt":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=False)
            if blocked:
                return blocked, False
            which = "redo" if args.get("which") == "redo" else "undo"
            data = load_receipt(p.resolve(), which=which)
            if data is None:
                return {"ok": False, "error": f"No .dysfunc-{which}.json found in {p}"}, False
            actions = data.get("actions", [])
            return {
                "ok": True,
                "which": which,
                "count": len(actions),
                "created_at": data.get("created_at"),
                "expires_at": data.get("expires_at"),
                "system_warnings": data.get("system_warnings", []),
                "actions": [
                    {
                        "kind": a.get("kind"),
                        "src": a.get("src"),
                        "dst": a.get("dst"),
                        "size_summary": a.get("size_summary") or format_size_delta(a.get("prev_size"), a.get("new_size")),
                    }
                    for a in actions[:40]
                ],
            }, False

        if name == "restore_undo":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            res = rollback_last_run(p.resolve(), dry_run=bool(args.get("dry_run", False)))
            out_r: dict[str, Any] = {
                "ok": res.manifest_found,
                "restored": res.restored,
                "skipped": res.skipped,
                "redo_saved": res.redo_saved,
                "details": res.details[:30],
                "errors": res.errors,
            }
            if res.system_warnings:
                out_r["timeshift_note"] = TIMESHIFT_NOTE
                out_r["system_warnings"] = res.system_warnings
            return out_r, False

        if name == "redo_last_undo":
            p = _resolve_user_path(args["path"])
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            res = redo_last_undo(p.resolve(), dry_run=bool(args.get("dry_run", False)))
            out_rd: dict[str, Any] = {
                "ok": res.manifest_found,
                "restored": res.restored,
                "skipped": res.skipped,
                "details": res.details[:30],
                "errors": res.errors,
            }
            if res.system_warnings:
                out_rd["timeshift_note"] = TIMESHIFT_NOTE
                out_rd["system_warnings"] = res.system_warnings
            return out_rd, False

        if name == "run_shell_command":
            command = str(args.get("command", "")).strip()
            if not command:
                return {"ok": False, "error": "Empty command."}, False
            cwd = str(_resolve_user_path(args["cwd"])) if args.get("cwd") else None
            proc = subprocess.run(
                command,
                shell=True,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": proc.stdout[:12000],
                "stderr": proc.stderr[:6000],
            }, False

    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}, False

    return {"ok": False, "error": "Unhandled tool call"}, False


def format_tool_call_preview(name: str, args: dict[str, Any]) -> str:
    """Compact one-line human-readable badge for live tool calls."""
    if not args:
        return f"{name}()"
    parts = []
    for k, v in list(args.items())[:3]:
        s = json.dumps(v)
        if len(s) > 40:
            s = s[:37] + "..."
        parts.append(f"{k}={s}")
    return f"{name}({', '.join(parts)})"
