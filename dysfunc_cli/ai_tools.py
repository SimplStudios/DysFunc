"""Permission-gated DysFunc AI tool suite (Open, Read, Write, Admin)."""

from __future__ import annotations

import base64
import difflib
import glob
import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import time
import urllib.parse
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .ai_skills import list_all_skills
from .commands import _parse_ext_list, _quarantine_or_unlink, filter_entries
from .config import AIPermissions, DysFuncConfig, save_config
from .declutter import DeclutterOptions, analyze_declutter, apply_declutter
from .drives import discover_locations
from .memory import ensure_default_docs, get_memory_path, get_preferences_path, read_doc, update_doc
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
from .platform_check import get_real_user_info, is_macos, is_protected_path, is_windows
from .virtual_shell import GLOBAL_JOB_MANAGER, shape_output
from .web_search import inspect_site as web_inspect_site
from .web_search import tavily_search
from .polish import (
    apply_rename_doctor,
    build_storage_snapshot,
    find_empty_folders,
    find_music_folders,
    find_ugly_names,
    generate_m3u_playlists,
    sweep_empty_folders,
)
from .scanner import DATA_DIRNAME, fast_scan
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
    ToolSpec(
        name="folder_tree",
        permission="open",
        description="Render a clean bounded ASCII directory tree (great for exploring projects & folders fast).",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Root directory to map."},
                "max_depth": {"type": "integer", "description": "Max folder depth (default 3, max 6)."},
                "include_hidden": {"type": "boolean", "description": "Include dotfiles (default false)."},
                "max_entries": {"type": "integer", "description": "Max items to render (default 150)."},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="compare_folders",
        permission="open",
        description="Compare two folders side-by-side: items only in A, only in B, or with different file sizes.",
        parameters={
            "type": "object",
            "properties": {
                "path_a": {"type": "string", "description": "First folder path."},
                "path_b": {"type": "string", "description": "Second folder path."},
                "recursive": {"type": "boolean", "description": "Compare subdirectories recursively (default true)."},
            },
            "required": ["path_a", "path_b"],
        },
    ),
    ToolSpec(
        name="symlink_info",
        permission="open",
        description="List symbolic links inside a directory tree and detect broken/dangling symlinks.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "broken_only": {"type": "boolean", "description": "Only return dangling/broken symlinks."},
            },
            "required": ["path"],
        },
    ),
    ToolSpec(
        name="system_snapshot",
        permission="open",
        description="Read-only Linux/host snapshot (OS, kernel, arch, CPU cores, Python version, and disk space for a path).",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Optional path to measure disk free/used space (defaults to home)."},
            },
            "required": [],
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
    ToolSpec(
        name="diff_files",
        permission="read",
        description="Show a unified diff between two text files so changes can be reviewed before editing or replacing.",
        parameters={
            "type": "object",
            "properties": {
                "path_a": {"type": "string"},
                "path_b": {"type": "string"},
                "context_lines": {"type": "integer", "description": "Context lines around changes (default 3)."},
            },
            "required": ["path_a", "path_b"],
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
        name="move_or_copy",
        permission="write",
        description=(
            "Move or copy files, downloads, folders, or glob patterns (e.g. 'Downloads/*.zip', '~/Downloads/file.pdf') "
            "safely with collision handling ('skip', 'rename', or 'overwrite') and Undo/Redo receipt tracking."
        ),
        parameters={
            "type": "object",
            "properties": {
                "src": {"type": "string", "description": "Single source file, folder, or glob pattern (shorthand like 'Downloads' works)."},
                "sources": {"type": "array", "items": {"type": "string"}, "description": "Optional list of source files, folders, or globs for batch move/copy."},
                "dst": {"type": "string", "description": "Destination file or folder path (missing parent folders are created automatically)."},
                "mode": {"type": "string", "enum": ["move", "copy"], "description": "Default 'move'."},
                "conflict": {"type": "string", "enum": ["skip", "rename", "overwrite"], "description": "Collision policy (default 'skip'; 'rename' appends (1), (2), ...)."},
                "overwrite": {"type": "boolean", "description": "Legacy shorthand for conflict='overwrite' (default false)."},
                "receipt_root": {"type": "string"},
            },
            "required": ["dst"],
        },
    ),
    ToolSpec(
        name="archive_files",
        permission="write",
        description="Create a .zip or .tar.gz archive from one or more files/folders cleanly and record Undo receipt.",
        parameters={
            "type": "object",
            "properties": {
                "sources": {"type": "array", "items": {"type": "string"}, "description": "Files or folders to pack."},
                "output_path": {"type": "string", "description": "Destination archive (.zip, .tar.gz, or .tgz)."},
                "overwrite": {"type": "boolean"},
            },
            "required": ["sources", "output_path"],
        },
    ),
    ToolSpec(
        name="extract_archive",
        permission="write",
        description="Safely extract a .zip or .tar.gz archive into a folder with strict zip-slip/path-traversal protection.",
        parameters={
            "type": "object",
            "properties": {
                "archive_path": {"type": "string"},
                "dest_dir": {"type": "string"},
                "dry_run": {"type": "boolean", "description": "List contents without extracting."},
            },
            "required": ["archive_path", "dest_dir"],
        },
    ),
    ToolSpec(
        name="replace_in_files",
        permission="write",
        description="Bulk find-and-replace text across matching files in a folder with dry_run and full Undo/Redo byte snapshots.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Folder to scan."},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
                "pattern": {"type": "string", "description": "Optional glob pattern like '*.py' or '*.md'."},
                "ext": {"type": "string", "description": "Optional comma-separated extensions like '.py,.txt'."},
                "dry_run": {"type": "boolean", "description": "Preview matching files/counts without editing."},
                "max_files": {"type": "integer", "description": "Safety limit (default 50)."},
            },
            "required": ["path", "old_text", "new_text"],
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
    ToolSpec(
        name="check_permissions",
        permission="none",
        description=(
            "Return the AI's exact LIVE permissions right now (Open, Read, Write, Admin). "
            "Always call this when the user asks what permissions you have or says they just toggled them."
        ),
        parameters={"type": "object", "properties": {}, "required": []},
    ),
    ToolSpec(
        name="read_memory",
        permission="none",
        description="Read your project file `MEMORY.md` (global or workspace-local `.dysfunc/MEMORY.md`).",
        parameters={
            "type": "object",
            "properties": {
                "scope": {"type": "string", "enum": ["global", "workspace"]},
                "workspace": {"type": "string"},
            },
            "required": [],
        },
    ),
    ToolSpec(
        name="update_memory",
        permission="none",
        description="Append or replace your project file `MEMORY.md` with important facts (OS, projects, user context) to remember across sessions.",
        parameters={
            "type": "object",
            "properties": {
                "content": {"type": "string"},
                "mode": {"type": "string", "enum": ["append", "replace"]},
                "scope": {"type": "string", "enum": ["global", "workspace"]},
                "workspace": {"type": "string"},
            },
            "required": ["content"],
        },
    ),
    ToolSpec(
        name="read_preferences",
        permission="none",
        description="Read your project file `PREFERENCES.md` (tone, humor, formatting, and workflow style preferences).",
        parameters={"type": "object", "properties": {}, "required": []},
    ),
    ToolSpec(
        name="update_preferences",
        permission="none",
        description="Append or replace your project file `PREFERENCES.md` when the user asks to change your tone, humor, formatting, or default habits.",
        parameters={
            "type": "object",
            "properties": {
                "content": {"type": "string"},
                "mode": {"type": "string", "enum": ["append", "replace"]},
            },
            "required": ["content"],
        },
    ),
    ToolSpec(
        name="read_docs",
        permission="none",
        description=(
            "Read DysFunction's project files & docs (`tutorial`, `changelog`, `readme`, `ai_guide`, or `custom_providers`). "
            "Use this whenever you need exact CLI commands (`dysfunc go`, etc.), release notes, module internals, or setup steps. "
            "Legal/disclaimer documents are intentionally excluded from AI context."
        ),
        parameters={
            "type": "object",
            "properties": {
                "doc": {
                    "type": "string",
                    "enum": ["tutorial", "changelog", "readme", "ai_guide", "custom_providers", "list"],
                    "description": "Which project file to read (default 'tutorial'). Use 'list' to see available docs.",
                },
                "query": {"type": "string", "description": "Optional keyword to search matching sections/lines."},
                "start_line": {"type": "integer", "description": "1-indexed start line (default 1)."},
                "max_lines": {"type": "integer", "description": "Max lines to return (default 160, max 400)."},
            },
            "required": [],
        },
    ),
    # ── Web search & site inspection (Tavily default) ─────────────────────────
    ToolSpec(
        name="search_tool",
        permission="none",
        description=(
            "Default web search tool (powered by Tavily API; requires user's Tavily key). "
            "Returns a direct answer summary plus cleanly organized ranked results (title, domain, URL, snippet)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query."},
                "search_depth": {"type": "string", "enum": ["basic", "advanced"], "description": "Default 'basic'."},
                "max_results": {"type": "integer", "description": "1-12 results (default 6)."},
                "topic": {"type": "string", "enum": ["general", "news"], "description": "Default 'general'."},
                "include_answer": {"type": "boolean", "description": "Include concise answer summary (default true)."},
                "include_domains": {"type": "array", "items": {"type": "string"}},
                "exclude_domains": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["query"],
        },
    ),
    ToolSpec(
        name="inspect_site",
        permission="none",
        description=(
            "Fetch and read clean readable text from a specific URL/webpage. "
            "Uses Tavily extract when configured and falls back smoothly to direct HTML text extraction."
        ),
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Website URL to inspect."},
                "extract_depth": {"type": "string", "enum": ["basic", "advanced"], "description": "Default 'basic'."},
                "max_chars": {"type": "integer", "description": "Max characters to return (default 8000, max 24000)."},
            },
            "required": ["url"],
        },
    ),
    # ── ADMIN tools (OFF by default — DANGEROUS) ──────────────────────────────
    ToolSpec(
        name="run_shell_command",
        permission="admin",
        description=(
            "ADMIN: run any terminal command like a virtual computer (supports Linux, macOS, Windows). "
            "Long commands (downloads/installs/builds) automatically stay running in the background and return a job_id "
            "instead of timing out — watch them with check_command_job/wait_for_command. "
            "On Linux/macOS TTYs, `sudo` password prompts are typed directly by the user without stopping or restarting the AI."
        ),
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Shell command to execute."},
                "cwd": {"type": "string", "description": "Working directory."},
                "watch_timeout": {"type": "number", "description": "Seconds to wait before returning live background job_id (default 15)."},
                "background": {"type": "boolean", "description": "Return immediately as a background job (default false)."},
                "timeout": {"type": "integer", "description": "Optional alias for watch_timeout (or hard kill limit when hard_timeout=true)."},
                "hard_timeout": {"type": "boolean", "description": "Kill command instead of keeping it in background if timeout elapses (default false)."},
                "env": {"type": "object", "description": "Extra environment variables."},
                "stdin_text": {"type": "string", "description": "Optional text piped to stdin."},
                "max_output_chars": {"type": "integer", "description": "Max characters per stream (default 12000)."},
                "head_lines": {"type": "integer"},
                "tail_lines": {"type": "integer"},
                "grep": {"type": "string", "description": "Case-insensitive regex/substring filter."},
                "strip_ansi": {"type": "boolean", "description": "Default true."},
                "merge_stderr": {"type": "boolean", "description": "Default false."},
                "save_output_to": {"type": "string", "description": "Optional filename saved inside dysfunc-data/."},
            },
            "required": ["command"],
        },
    ),
    ToolSpec(
        name="check_command_job",
        permission="admin",
        description="ADMIN: inspect status, exit code, elapsed time, and live output/errors of a background command job (omit job_id to list all jobs).",
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job ID returned by run_shell_command (optional)."},
                "tail_lines": {"type": "integer", "description": "Default 40."},
                "grep": {"type": "string"},
                "max_output_chars": {"type": "integer"},
            },
            "required": [],
        },
    ),
    ToolSpec(
        name="wait_for_command",
        permission="admin",
        description="ADMIN: wait up to wait_seconds for a background command job to finish so you can keep going or celebrate completion.",
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "wait_seconds": {"type": "number", "description": "Default 25, max 120."},
                "tail_lines": {"type": "integer", "description": "Default 40."},
                "grep": {"type": "string"},
            },
            "required": ["job_id"],
        },
    ),
    ToolSpec(
        name="stop_command_job",
        permission="admin",
        description="ADMIN: stop a stuck background command job cleanly.",
        parameters={
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    ),
    ToolSpec(
        name="view_recycle_bin",
        permission="admin",
        description=(
            "ADMIN: inspect the OS Recycle Bin / Trash (Linux ~/.local/share/Trash + .trashinfo, macOS ~/.Trash, Windows $Recycle.Bin) "
            "plus workspace .dysfunc_trash."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional filter matching name or original path."},
                "sort_by": {"type": "string", "enum": ["date_desc", "date_asc", "size_desc", "name"]},
                "limit": {"type": "integer", "description": "Default 60, max 250."},
                "extra_path": {"type": "string", "description": "Optional Trash folder or drive root."},
            },
            "required": [],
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


_USER_FOLDER_SHORTHANDS = {
    "downloads": "Downloads",
    "desktop": "Desktop",
    "documents": "Documents",
    "music": "Music",
    "pictures": "Pictures",
    "videos": "Videos",
}


# Human-only legal/disclaimer documents kept OUT of AI context so models stay warm & focused.
_AI_BLOCKED_DOC_NAMES = frozenset({
    "privacy_and_disclaimer.md",
    "disclaimer.md",
    "disclaimers.md",
    "privacy.md",
    "privacy_policy.md",
    "tos.md",
    "terms.md",
    "terms_of_service.md",
    "legal.md",
})


def _is_ai_blocked_doc(path: Path) -> bool:
    low = path.name.lower()
    if low in _AI_BLOCKED_DOC_NAMES:
        return True
    if ("disclaimer" in low or "privacy_policy" in low) and path.suffix.lower() in (".md", ".txt", ".rst"):
        return True
    return False


def _strip_disclaimer_footer(markdown_text: str) -> str:
    """Remove human-only trust/disclaimer footer sections before returning README to the AI."""
    kept: list[str] = []
    for line in markdown_text.splitlines():
        low = line.strip().lower()
        if low.startswith("## ") and any(k in low for k in ("trust, safety", "disclaimer", "privacy policy")):
            break
        if "privacy_and_disclaimer.md" in low:
            continue
        kept.append(line)
    return "\n".join(kept).rstrip() + "\n"


def _resolve_user_path(raw: str) -> Path:
    s = str(raw).strip()
    _, real_home, _ = get_real_user_info()
    if s == "~":
        return real_home
    if s.startswith("~/"):
        return real_home / s[2:]
    expanded = Path(os.path.expanduser(s))
    if expanded.is_absolute():
        return expanded
    # Map friendly bare folder names like "Downloads" or "downloads/song.mp3" to the real home folder
    # unless a matching relative path already exists right here.
    parts = s.replace("\\", "/").split("/", 1)
    first_low = parts[0].lower()
    if first_low in _USER_FOLDER_SHORTHANDS and not expanded.exists():
        candidate = real_home / _USER_FOLDER_SHORTHANDS[first_low]
        if len(parts) > 1 and parts[1]:
            candidate = candidate / parts[1]
        return candidate
    return expanded


def _unique_dest_path(dst: Path) -> Path:
    if not dst.exists():
        return dst
    stem = dst.stem
    suffix = dst.suffix
    parent = dst.parent
    counter = 1
    while True:
        cand = parent / f"{stem} ({counter}){suffix}"
        if not cand.exists():
            return cand
        counter += 1


def _dir_size_bytes(path: Path, cap_entries: int = 2000) -> int:
    total = 0
    seen = 0
    try:
        for root, _, files in os.walk(path):
            for fn in files:
                fp = Path(root) / fn
                try:
                    total += fp.stat().st_size
                except OSError:
                    pass
                seen += 1
                if seen >= cap_entries:
                    return total
    except OSError:
        pass
    return total


def _parse_trashinfo(info_path: Path) -> tuple[str, str]:
    orig_path = ""
    deleted_at = ""
    try:
        text = info_path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if line.startswith("Path=") and not orig_path:
                orig_path = urllib.parse.unquote(line[5:].strip())
            elif line.startswith("DeletionDate=") and not deleted_at:
                deleted_at = line[13:].strip()
    except OSError:
        pass
    return orig_path, deleted_at


def _scan_freedesktop_trash(trash_root: Path) -> list[dict[str, Any]]:
    files_dir = trash_root / "files"
    info_dir = trash_root / "info"
    if not files_dir.exists() or not files_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    try:
        for child in files_dir.iterdir():
            info_p = info_dir / f"{child.name}.trashinfo"
            orig_path, deleted_at = _parse_trashinfo(info_p) if info_p.exists() else ("", "")
            is_dir = child.is_dir() and not child.is_symlink()
            try:
                sz = _dir_size_bytes(child) if is_dir else child.lstat().st_size
                if not deleted_at:
                    deleted_at = datetime.fromtimestamp(child.lstat().st_mtime).isoformat(timespec="seconds")
            except OSError:
                sz = 0
            entries.append({
                "name": child.name,
                "path": str(child),
                "original_path": orig_path or "(unknown)",
                "deleted_at": deleted_at,
                "kind": "dir" if is_dir else ("symlink" if child.is_symlink() else "file"),
                "size_bytes": sz,
                "size_human": format_bytes(sz),
                "source": str(trash_root),
            })
    except OSError:
        pass
    return entries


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
            if _is_ai_blocked_doc(p):
                return {
                    "ok": False,
                    "error": "Skipped: legal/disclaimer files are human-only and excluded from AI context.",
                }, False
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
                if _is_ai_blocked_doc(f.path):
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

        if name == "check_permissions":
            return {
                "ok": True,
                "open": perms.open,
                "read": perms.read,
                "write": perms.write,
                "admin": perms.admin,
                "summary": format_permissions_summary(perms),
                "note": "Users can toggle any of these live mid-chat with `/permissions` or `dysfunc settings`.",
            }, False

        if name == "read_memory":
            ensure_default_docs()
            scope = "workspace" if args.get("scope") == "workspace" else "global"
            ws_p = _resolve_user_path(str(args["workspace"])).resolve() if args.get("workspace") else (
                Path(cfg.default_workspace) if cfg.default_workspace else Path.cwd()
            )
            mp = get_memory_path(ws_p, scope=scope)
            return {"ok": True, "scope": scope, "path": str(mp), "content": read_doc(mp)}, False

        if name == "update_memory":
            ensure_default_docs()
            scope = "workspace" if args.get("scope") == "workspace" else "global"
            ws_p = _resolve_user_path(str(args["workspace"])).resolve() if args.get("workspace") else (
                Path(cfg.default_workspace) if cfg.default_workspace else Path.cwd()
            )
            mp = get_memory_path(ws_p, scope=scope)
            mode = "replace" if args.get("mode") == "replace" else "append"
            prev_sz, new_sz = update_doc(mp, str(args["content"]), mode=mode)
            return {
                "ok": True,
                "scope": scope,
                "path": str(mp),
                "mode": mode,
                "prev_size": prev_sz,
                "new_size": new_sz,
                "size_summary": format_size_delta(prev_sz, new_sz),
            }, False

        if name == "read_preferences":
            ensure_default_docs()
            pp = get_preferences_path()
            return {"ok": True, "path": str(pp), "content": read_doc(pp)}, False

        if name == "update_preferences":
            ensure_default_docs()
            pp = get_preferences_path()
            mode = "replace" if args.get("mode") == "replace" else "append"
            prev_sz, new_sz = update_doc(pp, str(args["content"]), mode=mode)
            return {
                "ok": True,
                "path": str(pp),
                "mode": mode,
                "prev_size": prev_sz,
                "new_size": new_sz,
                "size_summary": format_size_delta(prev_sz, new_sz),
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

        if name == "folder_tree":
            p = _resolve_user_path(args["path"])
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            root = p.resolve()
            max_depth = min(6, max(1, int(args.get("max_depth", 3))))
            include_hidden = bool(args.get("include_hidden", False))
            max_entries = min(400, max(10, int(args.get("max_entries", 150))))
            tree_lines: list[str] = [f"{root.name}/"]
            count = 0
            truncated = False

            def _walk_tree(cur: Path, prefix: str, depth: int) -> None:
                nonlocal count, truncated
                if depth > max_depth or truncated:
                    return
                try:
                    entries = sorted(os.scandir(cur), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.casefold()))
                except OSError:
                    tree_lines.append(f"{prefix}└── [permission denied]")
                    return
                if not include_hidden:
                    entries = [e for e in entries if not e.name.startswith(".")]
                for idx_e, entry in enumerate(entries):
                    if count >= max_entries:
                        truncated = True
                        return
                    is_last = idx_e == len(entries) - 1
                    branch = "└── " if is_last else "├── "
                    ext_prefix = "    " if is_last else "│   "
                    count += 1
                    if entry.is_symlink():
                        tree_lines.append(f"{prefix}{branch}{entry.name} -> {os.readlink(entry.path)}")
                    elif entry.is_dir(follow_symlinks=False):
                        tree_lines.append(f"{prefix}{branch}{entry.name}/")
                        if depth < max_depth:
                            _walk_tree(Path(entry.path), prefix + ext_prefix, depth + 1)
                    else:
                        try:
                            sz = format_bytes(entry.stat(follow_symlinks=False).st_size)
                        except OSError:
                            sz = "?"
                        tree_lines.append(f"{prefix}{branch}{entry.name} ({sz})")

            _walk_tree(root, "", 1)
            return {
                "ok": True,
                "path": str(root),
                "entries_shown": count,
                "truncated": truncated,
                "tree": "\n".join(tree_lines),
            }, False

        if name == "compare_folders":
            pa = _resolve_user_path(args["path_a"])
            pb = _resolve_user_path(args["path_b"])
            for pp in (pa, pb):
                if not pp.exists() or not pp.is_dir():
                    return {"ok": False, "error": f"Directory not found: {pp}"}, False
            ra, rb = pa.resolve(), pb.resolve()
            recursive = bool(args.get("recursive", True))

            def _map_dir(root_d: Path) -> dict[str, int]:
                mapping: dict[str, int] = {}
                if recursive:
                    for dirpath, dirnames, filenames in os.walk(root_d):
                        dirnames[:] = [d for d in sorted(dirnames) if d not in (".dysfunc_trash", ".dysfunc-history")]
                        for fn in filenames:
                            fp = Path(dirpath) / fn
                            rel = fp.relative_to(root_d).as_posix()
                            try:
                                mapping[rel] = fp.stat(follow_symlinks=False).st_size
                            except OSError:
                                mapping[rel] = -1
                else:
                    for entry in os.scandir(root_d):
                        if entry.is_file(follow_symlinks=False):
                            try:
                                mapping[entry.name] = entry.stat(follow_symlinks=False).st_size
                            except OSError:
                                mapping[entry.name] = -1
                return mapping

            map_a = _map_dir(ra)
            map_b = _map_dir(rb)
            only_a = sorted(k for k in map_a if k not in map_b)
            only_b = sorted(k for k in map_b if k not in map_a)
            size_diff = [
                {"rel": k, "size_a": map_a[k], "size_b": map_b[k], "summary": format_size_delta(map_a[k], map_b[k])}
                for k in sorted(map_a)
                if k in map_b and map_a[k] != map_b[k]
            ]
            return {
                "ok": True,
                "path_a": str(ra),
                "path_b": str(rb),
                "only_in_a_count": len(only_a),
                "only_in_b_count": len(only_b),
                "different_size_count": len(size_diff),
                "identical_size_count": sum(1 for k in map_a if k in map_b and map_a[k] == map_b[k]),
                "only_in_a": only_a[:50],
                "only_in_b": only_b[:50],
                "different_sizes": size_diff[:50],
            }, False

        if name == "symlink_info":
            p = _resolve_user_path(args["path"])
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            broken_only = bool(args.get("broken_only", False))
            links: list[dict[str, Any]] = []
            for dirpath, dirnames, filenames in os.walk(p.resolve()):
                for item_name in dirnames + filenames:
                    fp = Path(dirpath) / item_name
                    if fp.is_symlink():
                        target = os.readlink(fp)
                        broken = not fp.exists()
                        if broken_only and not broken:
                            continue
                        links.append({"path": str(fp), "target": target, "broken": broken})
                        if len(links) >= 100:
                            break
                if len(links) >= 100:
                    break
            return {
                "ok": True,
                "count": len(links),
                "broken_count": sum(1 for lk in links if lk["broken"]),
                "links": links,
            }, False

        if name == "system_snapshot":
            target_p = _resolve_user_path(str(args["path"])) if args.get("path") else Path.home()
            if not target_p.exists():
                target_p = Path.cwd()
            du = shutil.disk_usage(target_p)
            return {
                "ok": True,
                "os": platform.platform(),
                "machine": platform.machine(),
                "cpu_count": os.cpu_count() or 1,
                "python": platform.python_version(),
                "disk_path": str(target_p.resolve()),
                "disk_total": format_bytes(du.total),
                "disk_used": format_bytes(du.used),
                "disk_free": format_bytes(du.free),
                "disk_used_pct": round((du.used / du.total) * 100, 1) if du.total else 0.0,
            }, False

        if name == "diff_files":
            pa = _resolve_user_path(args["path_a"])
            pb = _resolve_user_path(args["path_b"])
            for pp in (pa, pb):
                blocked = _check_path_access(pp, perms, for_write=False)
                if blocked:
                    return blocked, False
                if not pp.exists() or not pp.is_file():
                    return {"ok": False, "error": f"File not found: {pp}"}, False
            ctx = min(10, max(0, int(args.get("context_lines", 3))))
            lines_a = pa.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            lines_b = pb.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            diff_text = "".join(
                difflib.unified_diff(lines_a, lines_b, fromfile=str(pa), tofile=str(pb), n=ctx)
            )
            if len(diff_text) > 20000:
                diff_text = diff_text[:20000] + "\n...[truncated]"
            return {
                "ok": True,
                "identical": (not diff_text),
                "size_summary": format_size_delta(pa.stat().st_size, pb.stat().st_size),
                "diff": diff_text or "(files are identical)",
            }, False

        if name == "move_or_copy":
            raw_list: list[str] = []
            if args.get("sources"):
                if isinstance(args["sources"], list):
                    raw_list.extend(str(x) for x in args["sources"] if str(x).strip())
                else:
                    return {"ok": False, "error": "'sources' must be a list of file/folder paths or globs."}, False
            if args.get("src"):
                raw_list.append(str(args["src"]))
            if not raw_list:
                return {"ok": False, "error": "Provide 'src' or a non-empty 'sources' list."}, False

            dst_raw = str(args.get("dst", "")).strip()
            if not dst_raw:
                return {"ok": False, "error": "Provide destination 'dst'."}, False
            dst_base = _resolve_user_path(dst_raw)
            if not dst_base.is_absolute() and cfg.default_workspace:
                dst_base = Path(cfg.default_workspace) / dst_base

            mode = "copy" if str(args.get("mode", "move")).lower() == "copy" else "move"
            conflict = str(args.get("conflict", "")).lower().strip()
            if conflict not in ("skip", "rename", "overwrite"):
                conflict = "overwrite" if bool(args.get("overwrite", False)) else "skip"

            # Expand globs & shorthand folders like "Downloads/*.pdf"
            resolved_sources: list[Path] = []
            for rs in raw_list:
                cand = _resolve_user_path(rs)
                if not cand.is_absolute() and cfg.default_workspace and not cand.exists():
                    ws_cand = Path(cfg.default_workspace) / cand
                    if ws_cand.exists() or any(ch in str(ws_cand) for ch in "*?["):
                        cand = ws_cand
                cand_str = str(cand)
                if any(ch in cand_str for ch in "*?["):
                    matches = sorted(Path(m) for m in glob.glob(cand_str))
                    if not matches:
                        return {"ok": False, "error": f"No files matched pattern: {rs}"}, False
                    resolved_sources.extend(matches)
                else:
                    resolved_sources.append(cand)

            # Deduplicate while preserving order
            unique_sources: list[Path] = []
            seen_s: set[str] = set()
            for sp in resolved_sources:
                key = str(sp)
                if key not in seen_s:
                    seen_s.add(key)
                    unique_sources.append(sp)

            blocked_d = _check_path_access(dst_base, perms, for_write=True)
            if blocked_d:
                return blocked_d, False

            is_batch = len(unique_sources) > 1 or bool(args.get("sources"))
            # Check all sources exist & pass permissions
            for sp in unique_sources:
                blocked_s = _check_path_access(sp, perms, for_write=(mode != "copy"))
                if blocked_s:
                    return blocked_s, False
                if not sp.exists():
                    return {"ok": False, "error": f"Source not found: {sp}"}, False

            treat_dst_as_dir = is_batch or (dst_base.exists() and dst_base.is_dir()) or dst_raw.endswith(("/", "\\"))
            if treat_dst_as_dir:
                dst_base.mkdir(parents=True, exist_ok=True)
                r_root = _resolve_user_path(args["receipt_root"]).resolve() if args.get("receipt_root") else dst_base.resolve()
            else:
                dst_base.parent.mkdir(parents=True, exist_ok=True)
                r_root = _resolve_user_path(args["receipt_root"]).resolve() if args.get("receipt_root") else dst_base.parent.resolve()

            undo_log = UndoLog(root=r_root)
            moved_or_copied: list[dict[str, Any]] = []
            skipped: list[dict[str, str]] = []
            total_prev = 0
            total_new = 0

            for sp in unique_sources:
                target = (dst_base / sp.name) if treat_dst_as_dir else dst_base
                src_res = sp.resolve()
                tgt_parent_res = target.parent.resolve()
                if sp.is_dir() and (tgt_parent_res == src_res or src_res in tgt_parent_res.parents):
                    skipped.append({"src": str(sp), "reason": "cannot move/copy a folder into itself"})
                    continue
                if src_res == target.resolve() and mode == "move":
                    skipped.append({"src": str(sp), "reason": "source and destination are identical"})
                    continue

                if target.exists():
                    if conflict == "skip":
                        if not is_batch:
                            return {"ok": False, "error": f"Destination already exists and conflict='skip': {target}"}, False
                        skipped.append({"src": str(sp), "reason": f"already exists: {target.name}"})
                        continue
                    if conflict == "rename":
                        target = _unique_dest_path(target)

                prev_sz = sp.stat().st_size if sp.is_file() else 0
                total_prev += prev_sz
                target.parent.mkdir(parents=True, exist_ok=True)
                if mode == "move":
                    if target.exists() and conflict == "overwrite":
                        if target.is_dir() and not target.is_symlink():
                            shutil.rmtree(target)
                        else:
                            target.unlink()
                    shutil.move(str(sp), str(target))
                    new_sz = target.stat().st_size if target.is_file() else 0
                    undo_log.record("move", src_res, target.resolve(), prev_size=prev_sz, new_size=new_sz, note="AI move_or_copy (move)")
                else:
                    if sp.is_dir():
                        if target.exists() and conflict == "overwrite":
                            shutil.rmtree(target)
                        shutil.copytree(sp, target)
                        new_sz = 0
                        undo_log.record_mkdir(target.resolve(), note="AI move_or_copy (copy dir)")
                    else:
                        existed_dst = target.exists() and target.is_file()
                        old_dst_bytes = target.read_bytes() if existed_dst else None
                        shutil.copy2(sp, target)
                        new_bytes = target.read_bytes()
                        new_sz = len(new_bytes)
                        if existed_dst and old_dst_bytes is not None:
                            undo_log.record_edit(target.resolve(), old_dst_bytes, new_bytes, note="AI move_or_copy (copy overwrite)")
                        else:
                            undo_log.record_create(target.resolve(), new_sz, note="AI move_or_copy (copy)")
                total_new += new_sz
                moved_or_copied.append({
                    "src": str(sp),
                    "dst": str(target.resolve()),
                    "size_summary": format_size_delta(prev_sz, new_sz),
                })

            if moved_or_copied:
                undo_log.save(retention_days=cfg.retention_days)

            if not is_batch and moved_or_copied:
                one = moved_or_copied[0]
                return {
                    "ok": True,
                    "mode": mode,
                    "conflict": conflict,
                    "src": one["src"],
                    "dst": one["dst"],
                    "size_summary": one["size_summary"],
                    "count": 1,
                }, False

            return {
                "ok": bool(moved_or_copied) or bool(skipped),
                "mode": mode,
                "conflict": conflict,
                "count": len(moved_or_copied),
                "skipped_count": len(skipped),
                "dst": str(dst_base.resolve()),
                "size_summary": format_size_delta(total_prev, total_new),
                "items": moved_or_copied[:50],
                "skipped": skipped[:25],
            }, False

        if name == "archive_files":
            raw_sources = args.get("sources") or []
            if not isinstance(raw_sources, list) or not raw_sources:
                return {"ok": False, "error": "Provide a non-empty list of sources."}, False
            out_p = _resolve_user_path(args["output_path"])
            if not out_p.is_absolute() and cfg.default_workspace:
                out_p = Path(cfg.default_workspace) / out_p
            blocked_o = _check_path_access(out_p, perms, for_write=True)
            if blocked_o:
                return blocked_o, False
            if out_p.exists() and not bool(args.get("overwrite", False)):
                return {"ok": False, "error": f"Archive already exists and overwrite=False: {out_p}"}, False
            resolved_sources: list[Path] = []
            for rs in raw_sources:
                sp = _resolve_user_path(str(rs))
                if not sp.is_absolute() and cfg.default_workspace:
                    sp = Path(cfg.default_workspace) / sp
                b_s = _check_path_access(sp, perms, for_write=False)
                if b_s:
                    return b_s, False
                if not sp.exists():
                    return {"ok": False, "error": f"Source not found: {sp}"}, False
                resolved_sources.append(sp.resolve())
            out_p.parent.mkdir(parents=True, exist_ok=True)
            low_name = out_p.name.lower()
            packed_count = 0
            if low_name.endswith((".tar.gz", ".tgz")):
                with tarfile.open(out_p, "w:gz") as tf:
                    for sp in resolved_sources:
                        tf.add(sp, arcname=sp.name)
                        packed_count += 1
            elif low_name.endswith(".zip"):
                with zipfile.ZipFile(out_p, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for sp in resolved_sources:
                        if sp.is_dir():
                            for dp, _dns, fns in os.walk(sp):
                                for fn in fns:
                                    fp = Path(dp) / fn
                                    arc = (Path(sp.name) / fp.relative_to(sp)).as_posix()
                                    zf.write(fp, arcname=arc)
                                    packed_count += 1
                        else:
                            zf.write(sp, arcname=sp.name)
                            packed_count += 1
            else:
                return {"ok": False, "error": "Unsupported archive extension. Use .zip, .tar.gz, or .tgz."}, False
            sz = out_p.stat().st_size
            undo_log = UndoLog(root=out_p.parent.resolve())
            undo_log.record_create(out_p.resolve(), sz, note="AI archive_files")
            undo_log.save(retention_days=cfg.retention_days)
            return {
                "ok": True,
                "archive_path": str(out_p.resolve()),
                "items_packed": packed_count,
                "size_human": format_bytes(sz),
            }, False

        if name == "extract_archive":
            arc_p = _resolve_user_path(args["archive_path"])
            dest_p = _resolve_user_path(args["dest_dir"])
            if not arc_p.is_absolute() and cfg.default_workspace:
                arc_p = Path(cfg.default_workspace) / arc_p
            if not dest_p.is_absolute() and cfg.default_workspace:
                dest_p = Path(cfg.default_workspace) / dest_p
            b_a = _check_path_access(arc_p, perms, for_write=False)
            b_d = _check_path_access(dest_p, perms, for_write=True)
            if b_a or b_d:
                return b_a or b_d, False
            if not arc_p.exists() or not arc_p.is_file():
                return {"ok": False, "error": f"Archive not found: {arc_p}"}, False
            dest_root = dest_p.resolve()
            dry_run = bool(args.get("dry_run", False))
            low_name = arc_p.name.lower()

            def _is_safe_member(member_name: str) -> bool:
                if member_name.startswith(("/", "\\")):
                    return False
                target = (dest_root / member_name).resolve()
                try:
                    target.relative_to(dest_root)
                    return True
                except ValueError:
                    return False

            if low_name.endswith(".zip"):
                with zipfile.ZipFile(arc_p, "r") as zf:
                    members = zf.namelist()
                    unsafe = [m for m in members if not _is_safe_member(m)]
                    if unsafe:
                        return {"ok": False, "error": f"Blocked unsafe archive path traversal (zip-slip): {unsafe[0]}"}, False
                    if dry_run:
                        return {"ok": True, "dry_run": True, "count": len(members), "members": members[:60]}, False
                    dest_root.mkdir(parents=True, exist_ok=True)
                    zf.extractall(dest_root)
                    return {"ok": True, "dest_dir": str(dest_root), "extracted_count": len(members)}, False

            if low_name.endswith((".tar.gz", ".tgz", ".tar")):
                with tarfile.open(arc_p, "r:*") as tf:
                    tmembers = tf.getmembers()
                    unsafe = [
                        m.name for m in tmembers
                        if (not _is_safe_member(m.name)) or m.isdev() or (m.issym() and not _is_safe_member(m.linkname))
                    ]
                    if unsafe:
                        return {"ok": False, "error": f"Blocked unsafe tar member (path traversal/device): {unsafe[0]}"}, False
                    if dry_run:
                        return {"ok": True, "dry_run": True, "count": len(tmembers), "members": [m.name for m in tmembers[:60]]}, False
                    dest_root.mkdir(parents=True, exist_ok=True)
                    tf.extractall(dest_root, members=tmembers)
                    return {"ok": True, "dest_dir": str(dest_root), "extracted_count": len(tmembers)}, False

            return {"ok": False, "error": "Unsupported archive format. Use .zip, .tar.gz, .tgz, or .tar."}, False

        if name == "replace_in_files":
            p = _resolve_user_path(args["path"])
            if not p.is_absolute() and cfg.default_workspace:
                p = Path(cfg.default_workspace) / p
            blocked = _check_path_access(p, perms, for_write=True)
            if blocked:
                return blocked, False
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": f"Directory not found: {p}"}, False
            old_t = str(args["old_text"])
            new_t = str(args["new_text"])
            if not old_t:
                return {"ok": False, "error": "old_text must not be empty."}, False
            dry_run = bool(args.get("dry_run", False))
            max_files = min(200, max(1, int(args.get("max_files", 50))))
            root = p.resolve()
            idx = fast_scan(root)
            candidates = filter_entries(
                idx.files,
                pattern=args.get("pattern"),
                exts=_parse_ext_list(args.get("ext")),
            )
            undo_log = UndoLog(root=root)
            changes: list[dict[str, Any]] = []
            total_replacements = 0
            for f in candidates:
                if f.size > 2 * 1024 * 1024:
                    continue
                if _check_path_access(f.path, perms, for_write=True):
                    continue
                try:
                    raw = f.path.read_bytes()
                    if b"\x00" in raw[:1024]:
                        continue
                    text = raw.decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                occ = text.count(old_t)
                if occ == 0:
                    continue
                updated = text.replace(old_t, new_t)
                new_bytes = updated.encode("utf-8")
                total_replacements += occ
                changes.append({
                    "path": str(f.path.resolve()),
                    "occurrences": occ,
                    "size_summary": format_size_delta(len(raw), len(new_bytes)),
                })
                if not dry_run:
                    f.path.write_bytes(new_bytes)
                    undo_log.record_edit(f.path.resolve(), raw, new_bytes, note=f"AI replace_in_files ({occ}x)")
                if len(changes) >= max_files:
                    break
            if not dry_run and undo_log.has_actions:
                undo_log.save(retention_days=cfg.retention_days)
            return {
                "ok": True,
                "dry_run": dry_run,
                "files_changed": len(changes),
                "total_replacements": total_replacements,
                "changes": changes,
            }, False

        if name == "read_docs":
            pkg_root = Path(__file__).resolve().parent.parent
            docs_dir = pkg_root / "docs"
            doc_map: dict[str, Path] = {
                "tutorial": docs_dir / "TUTORIAL.md",
                "changelog": pkg_root / "CHANGELOG.md",
                "readme": pkg_root / "README.md",
                "ai_guide": docs_dir / "AI_GUIDE.md",
                "custom_providers": docs_dir / "CUSTOM_PROVIDERS.md",
            }
            choice = str(args.get("doc", "tutorial")).strip().lower()
            if choice in ("privacy", "disclaimer", "privacy_and_disclaimer", "tos", "terms", "legal"):
                return {
                    "ok": False,
                    "error": "Skipped: legal/disclaimer files are human-only and excluded from AI context.",
                }, False
            if choice == "list":
                available = [
                    {"id": k, "file": p.name, "exists": p.exists()}
                    for k, p in doc_map.items()
                ]
                return {"ok": True, "label": "project files", "docs": available}, False
            target = doc_map.get(choice, doc_map["tutorial"])
            fname = target.name
            if not target.exists():
                return {"ok": False, "error": f"Project file not found: {target}"}, False
            text = target.read_text(encoding="utf-8", errors="replace")
            if choice == "readme":
                text = _strip_disclaimer_footer(text)
            all_lines = text.splitlines()
            query = str(args.get("query", "")).strip()
            if query:
                ql = query.casefold()
                hits = []
                for idx_l, line in enumerate(all_lines, start=1):
                    if ql in line.casefold():
                        start_ctx = max(0, idx_l - 2)
                        end_ctx = min(len(all_lines), idx_l + 3)
                        hits.append({
                            "line": idx_l,
                            "snippet": "\n".join(all_lines[start_ctx:end_ctx]),
                        })
                        if len(hits) >= 20:
                            break
                return {
                    "ok": True,
                    "doc": fname,
                    "query": query,
                    "matches": len(hits),
                    "results": hits,
                }, False
            start = max(1, int(args.get("start_line", 1)))
            max_lines = min(400, max(1, int(args.get("max_lines", 160))))
            chunk = "\n".join(all_lines[start - 1 : start - 1 + max_lines])
            if len(chunk) > 24000:
                chunk = chunk[:24000] + "\n...[truncated]"
            return {
                "ok": True,
                "doc": fname,
                "total_lines": len(all_lines),
                "start_line": start,
                "end_line": min(len(all_lines), start - 1 + max_lines),
                "content": chunk,
            }, False

        if name == "search_tool":
            res = tavily_search(
                api_key=cfg.active_tavily_key(),
                query=str(args.get("query", "")),
                search_depth=str(args.get("search_depth", "basic")),
                max_results=int(args.get("max_results", 6) or 6),
                topic=str(args.get("topic", "general")),
                include_answer=bool(args.get("include_answer", True)),
                include_domains=args.get("include_domains") if isinstance(args.get("include_domains"), list) else None,
                exclude_domains=args.get("exclude_domains") if isinstance(args.get("exclude_domains"), list) else None,
            )
            return res, False

        if name == "inspect_site":
            res = web_inspect_site(
                url=str(args.get("url", "")),
                tavily_api_key=cfg.active_tavily_key(),
                extract_depth=str(args.get("extract_depth", "basic")),
                max_chars=int(args.get("max_chars", 8000) or 8000),
            )
            return res, False

        if name == "run_shell_command":
            command = str(args.get("command", "")).strip()
            if not command:
                return {"ok": False, "error": "Empty command."}, False
            cwd_path = (
                _resolve_user_path(str(args["cwd"])).resolve()
                if args.get("cwd")
                else (Path(cfg.default_workspace).resolve() if cfg.default_workspace and Path(cfg.default_workspace).exists() else Path.cwd().resolve())
            )
            max_chars = min(50000, max(200, int(args.get("max_output_chars", 12000))))
            strip_ansi = bool(args.get("strip_ansi", True))
            merge_stderr = bool(args.get("merge_stderr", False))
            grep_pat = str(args.get("grep", "")).strip()
            head_n = int(args["head_lines"]) if args.get("head_lines") is not None else None
            tail_n = int(args["tail_lines"]) if args.get("tail_lines") is not None else None
            stdin_text = str(args["stdin_text"]) if args.get("stdin_text") is not None else None
            hard_timeout = bool(args.get("hard_timeout", False))
            watch_s = float(args.get("watch_timeout") if args.get("watch_timeout") is not None else args.get("timeout", 15))
            background = bool(args.get("background", False))

            run_env = os.environ.copy()
            extra_env = args.get("env")
            if isinstance(extra_env, dict):
                for ek, ev in extra_env.items():
                    run_env[str(ek)] = str(ev)

            save_file: Path | None = None
            save_name = str(args.get("save_output_to", "")).strip()
            if save_name:
                save_file = cwd_path / DATA_DIRNAME / Path(save_name).name

            if hard_timeout and not background:
                t0 = time.monotonic()
                timeout_s = min(300, max(1, int(watch_s)))
                try:
                    proc = subprocess.run(
                        command,
                        shell=True,
                        cwd=str(cwd_path),
                        env=run_env,
                        input=stdin_text,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT if merge_stderr else subprocess.PIPE,
                        text=True,
                        timeout=timeout_s,
                        check=False,
                    )
                    timed_out = False
                    rc = proc.returncode
                    raw_out = proc.stdout or ""
                    raw_err = "" if merge_stderr else (proc.stderr or "")
                except subprocess.TimeoutExpired as exc:
                    timed_out = True
                    rc = -1
                    raw_out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout.decode("utf-8", errors="replace") if exc.stdout else "")
                    raw_err = "" if merge_stderr else (
                        exc.stderr if isinstance(exc.stderr, str) else (exc.stderr.decode("utf-8", errors="replace") if exc.stderr else "")
                    )
                elapsed = round(time.monotonic() - t0, 2)
                saved_path = ""
                if save_file is not None:
                    save_file.parent.mkdir(parents=True, exist_ok=True)
                    content_to_save = raw_out + (f"\n--- STDERR ---\n{raw_err}" if raw_err else "")
                    ansi_re = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
                    save_file.write_text(ansi_re.sub("", content_to_save) if strip_ansi else content_to_save, encoding="utf-8")
                    saved_path = str(save_file)
                out_txt, out_lines, out_trunc = shape_output(
                    raw_out, strip_ansi=strip_ansi, grep_pat=grep_pat,
                    head_lines=head_n, tail_lines=tail_n, max_output_chars=max_chars,
                )
                err_txt, err_lines, err_trunc = shape_output(
                    raw_err, strip_ansi=strip_ansi, grep_pat=grep_pat,
                    head_lines=head_n, tail_lines=tail_n, max_output_chars=max_chars,
                )
                return {
                    "ok": (rc == 0) and (not timed_out),
                    "command": command,
                    "cwd": str(cwd_path),
                    "returncode": rc,
                    "timed_out": timed_out,
                    "background": False,
                    "elapsed_sec": elapsed,
                    "stdout": out_txt,
                    "stderr": err_txt,
                    "total_stdout_lines": out_lines,
                    "total_stderr_lines": err_lines,
                    "stdout_truncated": out_trunc,
                    "stderr_truncated": err_trunc,
                    "saved_path": saved_path,
                }, False

            res = GLOBAL_JOB_MANAGER.start_command(
                command,
                cwd_path,
                run_env,
                stdin_text=stdin_text,
                watch_timeout=watch_s,
                background=background,
                strip_ansi=strip_ansi,
                grep_pat=grep_pat,
                head_lines=head_n,
                tail_lines=tail_n,
                max_output_chars=max_chars,
                merge_stderr=merge_stderr,
                save_to_file=save_file,
                allow_interactive_sudo=True,
            )
            return res, False

        if name == "check_command_job":
            jid = str(args.get("job_id", "")).strip()
            if not jid:
                jobs = GLOBAL_JOB_MANAGER.list_jobs()
                return {"ok": True, "count": len(jobs), "jobs": jobs}, False
            job = GLOBAL_JOB_MANAGER.get(jid)
            if not job:
                return {"ok": False, "error": f"No background job found with id '{jid}'."}, False
            return job.snapshot(
                tail_lines=int(args.get("tail_lines", 40)),
                grep_pat=str(args.get("grep", "")).strip(),
                max_output_chars=min(50000, max(200, int(args.get("max_output_chars", 12000)))),
            ), False

        if name == "wait_for_command":
            jid = str(args.get("job_id", "")).strip()
            job = GLOBAL_JOB_MANAGER.get(jid)
            if not job:
                return {"ok": False, "error": f"No background job found with id '{jid}'."}, False
            wait_s = min(120.0, max(0.2, float(args.get("wait_seconds", 25.0))))
            job._done_event.wait(timeout=wait_s)
            snap = job.snapshot(
                tail_lines=int(args.get("tail_lines", 40)),
                grep_pat=str(args.get("grep", "")).strip(),
            )
            if job.status == "running":
                snap["note"] = f"{jid} is still running ({snap['elapsed_sec']}s) — call wait_for_command or check_command_job again."
            return snap, False

        if name == "stop_command_job":
            return GLOBAL_JOB_MANAGER.stop(str(args.get("job_id", "")).strip()), False

        if name == "view_recycle_bin":
            _, real_home, uid = get_real_user_info()
            items: list[dict[str, Any]] = []
            checked: list[str] = []
            candidate_trashes: list[Path] = []
            extra_raw = str(args.get("extra_path", "")).strip()

            if is_macos():
                mac_trash = real_home / ".Trash"
                checked.append(str(mac_trash))
                if mac_trash.is_dir():
                    try:
                        for child in mac_trash.iterdir():
                            is_dir = child.is_dir() and not child.is_symlink()
                            try:
                                sz = _dir_size_bytes(child) if is_dir else child.lstat().st_size
                                dt = datetime.fromtimestamp(child.lstat().st_mtime).isoformat(timespec="seconds")
                            except OSError:
                                sz, dt = 0, ""
                            items.append({
                                "name": child.name,
                                "path": str(child),
                                "original_path": "(macOS Trash)",
                                "deleted_at": dt,
                                "kind": "dir" if is_dir else "file",
                                "size_bytes": sz,
                                "size_human": format_bytes(sz),
                                "source": str(mac_trash),
                            })
                    except OSError:
                        pass
            elif is_windows():
                sys_drive = os.environ.get("SystemDrive", "C:")
                win_bin = Path(f"{sys_drive}\\$Recycle.Bin")
                checked.append(str(win_bin))
                if win_bin.exists():
                    try:
                        for sid_dir in win_bin.iterdir():
                            if not sid_dir.is_dir():
                                continue
                            for child in sid_dir.iterdir():
                                if child.name.startswith("$I"):
                                    continue
                                is_dir = child.is_dir()
                                try:
                                    sz = _dir_size_bytes(child) if is_dir else child.stat().st_size
                                    dt = datetime.fromtimestamp(child.stat().st_mtime).isoformat(timespec="seconds")
                                except OSError:
                                    sz, dt = 0, ""
                                items.append({
                                    "name": child.name,
                                    "path": str(child),
                                    "original_path": "(Windows Recycle Bin)",
                                    "deleted_at": dt,
                                    "kind": "dir" if is_dir else "file",
                                    "size_bytes": sz,
                                    "size_human": format_bytes(sz),
                                    "source": str(win_bin),
                                })
                    except OSError:
                        pass
            else:
                xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
                if xdg_data:
                    candidate_trashes.append(Path(xdg_data) / "Trash")
                default_trash = real_home / ".local" / "share" / "Trash"
                if default_trash not in candidate_trashes:
                    candidate_trashes.append(default_trash)

            if extra_raw:
                ep = _resolve_user_path(extra_raw)
                if (ep / "files").is_dir():
                    candidate_trashes.insert(0, ep)
                elif uid is not None and (ep / f".Trash-{uid}" / "files").is_dir():
                    candidate_trashes.insert(0, ep / f".Trash-{uid}")

            seen_roots: set[str] = set()
            for tr in candidate_trashes:
                key = str(tr)
                if key in seen_roots:
                    continue
                seen_roots.add(key)
                checked.append(key)
                items.extend(_scan_freedesktop_trash(tr))

            # Also include DysFunc's own quarantine folders when present on extra_path / workspace
            dysfunc_trash_items: list[dict[str, Any]] = []
            q_roots: list[Path] = []
            if extra_raw:
                q_roots.append(_resolve_user_path(extra_raw))
            if cfg.default_workspace and Path(cfg.default_workspace).is_dir():
                q_roots.append(Path(cfg.default_workspace))
            seen_q: set[str] = set()
            for qr in q_roots:
                try:
                    q_key = str(qr.resolve())
                except OSError:
                    q_key = str(qr)
                if q_key in seen_q:
                    continue
                seen_q.add(q_key)
                if (qr / ".dysfunc_trash").is_dir():
                    checked.append(str(qr / ".dysfunc_trash"))
                    for fp, sz in list_quarantine(qr.resolve()):
                        dysfunc_trash_items.append({
                            "name": fp.name,
                            "path": str(fp),
                            "original_path": str(qr.resolve()),
                            "deleted_at": "",
                            "kind": "file",
                            "size_bytes": sz,
                            "size_human": format_bytes(sz),
                            "source": str(qr / ".dysfunc_trash"),
                        })

            all_items = items + dysfunc_trash_items
            q_pat = str(args.get("query", "")).strip()
            if q_pat:
                try:
                    rx = re.compile(q_pat, re.IGNORECASE)
                    all_items = [it for it in all_items if rx.search(it["name"]) or rx.search(it["original_path"])]
                except re.error:
                    ql = q_pat.casefold()
                    all_items = [it for it in all_items if ql in it["name"].casefold() or ql in it["original_path"].casefold()]

            sort_by = str(args.get("sort_by", "date_desc")).lower()
            if sort_by == "date_asc":
                all_items.sort(key=lambda x: x.get("deleted_at", ""))
            elif sort_by == "size_desc":
                all_items.sort(key=lambda x: int(x.get("size_bytes", 0)), reverse=True)
            elif sort_by == "name":
                all_items.sort(key=lambda x: x.get("name", "").casefold())
            else:
                all_items.sort(key=lambda x: x.get("deleted_at", ""), reverse=True)

            limit = min(250, max(1, int(args.get("limit", 60))))
            total_bytes = sum(int(x.get("size_bytes", 0)) for x in all_items)
            return {
                "ok": True,
                "trash_dir": str(candidate_trashes[0]) if candidate_trashes else "",
                "checked_locations": checked,
                "count": len(all_items),
                "desktop_trash_count": len(items),
                "dysfunc_trash_count": len(dysfunc_trash_items),
                "total_bytes": total_bytes,
                "total_human": format_bytes(total_bytes),
                "items": all_items[:limit],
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
