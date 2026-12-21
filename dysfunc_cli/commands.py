"""Standalone DysFunction subcommands (CLI: dysfunc): help, rm, dupes, check, music, sort, rename, prune, stats, find, info, trash, undo, ai, settings, update, jobs."""

from __future__ import annotations

import argparse
import fnmatch
import os
import shutil
import stat
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __tagline__, __version__
from .ascii_art import Style, render_section_header
from .declutter import DeclutterOptions, analyze_declutter, apply_declutter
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
from .scanner import FileEntry, fast_scan
from .ui import ToggleItem, confirm, pager_view, toggle_menu
from .undo import TRASH_DIRNAME, UndoLog, list_quarantine, purge_quarantine, redo_last_undo, rollback_last_run
from .utils import (
    AUDIO_EXTENSIONS,
    categorize_extension,
    detect_format_label,
    format_bytes,
    is_junk_file,
    make_unique_path,
    parse_duration_seconds,
    parse_size,
    read_audio_tag,
    sha256_file,
)


COMMAND_HELP_TOPICS: dict[str, tuple[str, list[str], list[str]]] = {
    "rm": (
        "Remove single, bulk, filtered, or all files safely (quarantine by default).",
        [
            "dysfunc rm <file...>                    Delete one or more specific files",
            "dysfunc rm -p <dir> --pattern '*.tmp'   Bulk remove by glob pattern",
            "dysfunc rm -p <dir> --ext .log,.bak     Bulk remove by extension(s)",
            "dysfunc rm -p <dir> --larger 100M       Remove files larger than threshold",
            "dysfunc rm -p <dir> --older 30d         Remove files unmodified for 30+ days",
            "dysfunc rm -p <dir> --empty             Remove 0-byte empty files",
            "dysfunc rm -p <dir> --junk              Remove OS junk (.DS_Store, Thumbs.db, ._*)",
            "dysfunc rm -p <dir> --all               Remove ALL files in directory",
            "dysfunc rm -p <dir> -i                  Interactive multi-select delete checklist",
        ],
        [
            "Flags: -r/--recursive, --include-dirs, --permanent (skip .dysfunc_trash),",
            "       --dry-run, -y/--yes, --no-color",
        ],
    ),
    "music": (
        "Audit & repair MP3/audio sequence numbering (respects '001 - Mood fr.mp3').",
        [
            "dysfunc music [path]                    Diagnose numbering, gaps, collisions & mixed sets",
            "dysfunc music [path] --mode append      Keep existing 001..N, append unnumbered files",
            "dysfunc music [path] --mode pad         Normalize zero-pad width only (1 → 001)",
            "dysfunc music [path] --mode gaps        Close gaps & resolve duplicate prefixes",
            "dysfunc music [path] --mode reindex     Re-index every file cleanly (preserves pad width)",
            "dysfunc music [path] --mode id3         Order tracks via embedded ID3v1/ID3v2 tags",
            "dysfunc music [path] --sort mtime       Order unnumbered/reindexed by oldest mtime",
            "dysfunc music [path] --m3u              Generate ordered playlist.m3u",
        ],
        [
            "Sort keys: mtime (oldest first), mtime-desc (newest first), name, id3, size",
            "Flags: --artist (01 - Artist - Title.mp3), --top-only, --dry-run, -y/--yes",
        ],
    ),
    "dupes": (
        "Detect duplicate files (same folder by default, or cross-folder / SHA-256).",
        [
            "dysfunc dupes [path]                    Scan same-folder name/copy duplicates",
            "dysfunc dupes [path] --global           Scan duplicates across all subdirectories",
            "dysfunc dupes [path] --hash             Verify exact byte identity via SHA-256 digest",
            "dysfunc dupes [path] --quarantine       Move duplicates to .dysfunc_trash",
            "dysfunc dupes [path] --permanent        Permanently unlink duplicates",
        ],
        ["Flags: --dry-run, -y/--yes, --no-color"],
    ),
    "check": (
        "Verify file integrity via 0-byte, dangling symlink, and magic-byte header checks.",
        [
            "dysfunc check [path]                    Inspect files without modifying anything",
            "dysfunc check [path] --quarantine       Isolate corrupt/broken files in .dysfunc_trash",
            "dysfunc check [path] --permanent        Permanently unlink corrupt/broken files",
        ],
        ["Validates: MP3, FLAC, OGG, WAV, JPG, PNG, GIF, BMP, WebP, PDF, ZIP/OOXML, MP4, JSON"],
    ),
    "sort": (
        "Batch organize files/dirs without launching the full interactive wizard.",
        [
            "dysfunc sort [path] --by number         Smart sequence fix (preserves '001' width)",
            "dysfunc sort [path] --by music          Audio track ordering (ID3 / leading number)",
            "dysfunc sort [path] --by type           Group into Music/Photos/Videos/Docs/Archives/Code",
            "dysfunc sort [path] --by date           Group into YYYY/MM - Month directories",
            "dysfunc sort [path] --by alpha          Bucket top-level files into A–Z / #",
        ],
        ["Flags: --mode append|pad|gaps|reindex, --sort mtime|mtime-desc|name|size, -r, --dry-run, -y"],
    ),
    "rename": (
        "FAT32 / MP3-player Rename Doctor (fixes %20, illegal chars, double extensions).",
        ["dysfunc rename [path] [--dry-run] [-y]"],
        ["Sanitizes: <>:\"/\\|?*, %20 URL tokens, repeated spaces, .mp3.mp3, trailing dots"],
    ),
    "prune": (
        "Remove hollow/empty subdirectories bottom-up (never removes the target root).",
        ["dysfunc prune [path] [--dry-run] [-y]"],
        ["Flags: --dry-run, -y/--yes"],
    ),
    "stats": (
        "Analyze disk usage profile, MIME category bars, largest & oldest files.",
        ["dysfunc stats [path] [--top 10]"],
        ["Read-only diagnostic; fast os.scandir metadata index"],
    ),
    "find": (
        "Fast metadata search without reading file contents.",
        [
            "dysfunc find [path] --pattern '*.mp3'   Match glob against filename",
            "dysfunc find [path] --ext .flac,.wav    Filter by extension(s)",
            "dysfunc find [path] --larger 50M        Files >= 50 MB",
            "dysfunc find [path] --older 90d         Files unmodified for 90+ days",
            "dysfunc find [path] --empty             Locate 0-byte files",
        ],
        ["Flags: --type Music|Photos|Videos|Documents|Archives|Code|Other, --top-only"],
    ),
    "info": (
        "Inspect low-level filesystem metadata, magic header, SHA-256 digest & ID3 tags.",
        ["dysfunc info <file_or_dir>"],
        ["Shows: inode, octal mode, size, mtime, format signature, SHA-256 (<=256MB), ID3 tags"],
    ),
    "trash": (
        "Inspect, restore, or purge DysFunction's safe quarantine (.dysfunc_trash).",
        [
            "dysfunc trash [path]                    List quarantined items & total size",
            "dysfunc trash [path] --restore          Roll back via .dysfunc-undo.json",
            "dysfunc trash [path] --empty            Permanently purge .dysfunc_trash/",
        ],
        ["Flags: -y/--yes, --dry-run"],
    ),
    "undo": (
        "Undo the last run (creates, edits, metadata, renames, moves & quarantines).",
        ["dysfunc undo [path] [--dry-run] [-y]"],
        [
            "Reads `.dysfunc-undo.json` and writes `.dysfunc-redo.json` with prev/new sizes.",
            "Note: OS system files cannot be undone by DysFunction — use system backups/Timeshift.",
        ],
    ),
    "redo": (
        "Re-apply actions from `.dysfunc-redo.json` after an undo.",
        ["dysfunc redo [path] [--dry-run] [-y]"],
        ["Shows previous → current file sizes and restores `.dysfunc-undo.json`"],
    ),
    "ai": (
        "Launch DysFunction AI Agent — files, code, Tavily web search, virtual shell jobs & drives.",
        [
            "dysfunc ai                              Start AI Agent in default workspace (or cwd)",
            "dysfunc ai -p /path/to/project          Start session pointed at a folder/drive",
            "dysfunc ai \"scaffold a python cli\"      Start with an immediate prompt",
        ],
        [
            "Providers: Cohere, Gemini, Groq, OpenRouter & custom (~/.config/dysfunc/PROVIDERS.md)",
            "Live models (newest first) + API key rotation + Tavily web search & site inspection",
            "Virtual shell keeps long commands alive + seamless sudo password passthrough",
            "Slash cmds: /search, /inspect, /tavily, /jobs, /provider, /keys, /model, /think, /undo",
            "Permissions: Open (ON), Read (ON), Write (ON), Admin (OFF by default)",
        ],
    ),
    "settings": (
        "Configure AI provider, key ring, live models, Tavily search, folders, perms & updates.",
        ["dysfunc settings", "dysfunc config"],
        ["Stored securely with chmod 0600 · custom providers in PROVIDERS.md"],
    ),
    "update": (
        "Check GitHub (SimplStudios/DysFunc) for a newer release and auto-update.",
        ["dysfunc update", "dysfunc update --check-only"],
        ["Also runs automatically on launch (configurable in `dysfunc settings`)"],
    ),
    "jobs": (
        "List recent DysFunction undo/redo receipts & remaining retention window (1–5+ days).",
        ["dysfunc jobs", "dysfunc jobs --prune"],
        ["Default retention: 3 days (configurable 1–5 days, custom, or keep forever)"],
    ),
    "go": (
        "Run customizable, chained one-sweep commands (with user-saved shortcuts!).",
        [
            "dysfunc go delete d-files x             Quarantine duplicate files immediately",
            "dysfunc go delete file.txt d-files x    Delete specific file + dupes in one go",
            "dysfunc go in ~/Downloads delete j-files d-files hash sort type clean x",
            "dysfunc go delete *.tmp old:30d big:50M e-dirs x",
            "dysfunc go tidy x                       Run built-in 'tidy' shortcut",
            "dysfunc go save myrun \"delete j-files d-files sort type clean\"",
            "dysfunc go aliases                      Show built-in + your custom shortcuts",
            "dysfunc go drop myrun                   Remove a custom shortcut",
        ],
        [
            "Shorthands: d-files (dupes), c-files (corrupt), j-files (junk), e-files (0-byte),",
            "            e-dirs (empty folders), x (run now), p/preview (dry-run), perm (no trash),",
            "            h/hash (SHA-256), g/global (cross-folder), r/deep (recursive)",
        ],
    ),
}


def render_help(style: Style, topic: str | None = None) -> str:
    """Render concise, scannable `dysfunc help` or detailed per-command help."""
    if topic:
        key = {
            "delete": "rm", "del": "rm", "duplicates": "dupes", "verify": "check",
            "du": "stats", "search": "find", "config": "settings", "agent": "ai",
        }.get(topic.lower(), topic.lower())
        if key not in COMMAND_HELP_TOPICS:
            return f"\n  {style.yellow('!')} Unknown command '{topic}'. Run {style.cyan('dysfunc help')} to see all commands.\n"
        desc, examples, notes = COMMAND_HELP_TOPICS[key]
        lines = [
            render_section_header(style, f"dysfunc {key}", "command reference"),
            f"  {desc}",
            "",
            f"  {style.bold('Usage:')}",
        ]
        lines.extend(f"    {style.cyan(ex)}" for ex in examples)
        if notes:
            lines.append("")
            lines.extend(f"  {style.dim(n)}" for n in notes)
        lines.append("")
        return "\n".join(lines)

    lines = [
        "",
        f"  {style.bright_cyan(style.bold('DysFunction'))} {style.dim(f'v{__version__} · Organize your digital life · by SimplStudios')}",
        f"  {style.dim('Free & open-source · Linux / macOS / Windows')}",
        f"  {style.dim('─' * 68)}",
        "",
        f"  {style.bold('Modes & Setup')}",
        f"    {style.cyan('dysfunc')}                Choose Manual wizard or Automatic (AI) mode",
        f"    {style.cyan('dysfunc ai')}             Launch AI Agent (live models, key rotation, custom .md)",
        f"    {style.cyan('dysfunc manual')}         Jump straight to the 3-phase manual wizard",
        f"    {style.cyan('dysfunc settings')}       Providers, key ring, live models, folders, perms, updates",
        f"    {style.cyan('dysfunc update')}         Check & auto-update from GitHub",
        f"    {style.cyan('dysfunc go <chain...>')}  Customizable one-sweep (e.g. go delete d-files x)",
        f"    {style.cyan('sudo dysfunc')}           Elevated access (or Run as Admin on Windows)",
        "",
        f"  {style.bold('Deletion & Cleanup')}",
        f"    {style.cyan('dysfunc rm')}             Delete single, bulk, filtered, or all files safely",
        f"    {style.cyan('dysfunc dupes')}          Find/handle duplicates (folder-scoped, global, SHA-256)",
        f"    {style.cyan('dysfunc check')}          Detect 0-byte, broken symlinks & corrupt headers",
        f"    {style.cyan('dysfunc prune')}          Sweep empty directories bottom-up",
        f"    {style.cyan('dysfunc trash')}          List, restore, or empty .dysfunc_trash quarantine",
        "",
        f"  {style.bold('Ordering & Audio / MP3 Tools')}",
        f"    {style.cyan('dysfunc music')}          Audit/fix '001 - Mood fr.mp3', mixed sets & ID3 tracks",
        f"    {style.cyan('dysfunc sort')}           Sort by number, music, type, date, or A–Z",
        f"    {style.cyan('dysfunc rename')}         FAT32 / MP3-player filename sanitizer",
        "",
        f"  {style.bold('Inspection & Recovery')}",
        f"    {style.cyan('dysfunc stats')}          Disk usage breakdown, MIME bars & largest files",
        f"    {style.cyan('dysfunc find')}           Fast metadata search (glob, ext, size, age, type)",
        f"    {style.cyan('dysfunc info <path>')}    Inode, permissions, magic header, SHA-256 & ID3 tags",
        f"    {style.cyan('dysfunc jobs')}           View recent undo/redo receipts & retention timers",
        f"    {style.cyan('dysfunc history')}        List, inspect JSON, or delete saved AI chats",
        f"    {style.cyan('dysfunc undo [path]')}    Undo the last run (.dysfunc-undo.json → writes redo)",
        f"    {style.cyan('dysfunc redo [path]')}    Re-apply undone run (.dysfunc-redo.json)",
        f"    {style.cyan('dysfunc help <cmd>')}     Detailed examples for any command",
        "",
        f"  {style.dim('Global flags: --dry-run · --no-color · -v/--version · -h/--help')}",
        f"  {style.dim('Docs: docs/TUTORIAL.md · docs/AI_GUIDE.md · docs/CUSTOM_PROVIDERS.md')}",
        "",
    ]
    return "\n".join(lines)


def _resolve_safe_dir(raw_path: str | None, style: Style) -> Path | None:
    target = Path(os.path.expanduser(raw_path)) if raw_path else Path.cwd()
    if not target.exists():
        print(f"\n  {style.red('!')} Path not found: {target}")
        return None
    if not target.is_dir():
        print(f"\n  {style.red('!')} Expected a directory, got a file: {target}")
        return None
    if is_protected_path(target):
        print(f"\n  {style.bright_red('!')} Refusing to operate on protected Linux system path: {target}")
        return None
    return target.resolve()


def _parse_ext_list(raw: str | None) -> set[str]:
    if not raw:
        return set()
    exts: set[str] = set()
    for token in raw.split(","):
        tok = token.strip().lower()
        if not tok:
            continue
        if not tok.startswith("."):
            tok = "." + tok
        exts.add(tok)
    return exts


def filter_entries(
    entries: list[FileEntry],
    pattern: str | None = None,
    exts: set[str] | None = None,
    larger_bytes: int | None = None,
    smaller_bytes: int | None = None,
    older_seconds: float | None = None,
    empty_only: bool = False,
    junk_only: bool = False,
    category: str | None = None,
    now_ts: float | None = None,
) -> list[FileEntry]:
    """Pure filter engine shared by `dysfunc rm` and `dysfunc find`."""
    now = now_ts if now_ts is not None else time.time()
    matched: list[FileEntry] = []
    cat_norm = category.casefold() if category else None

    for f in entries:
        if pattern and not fnmatch.fnmatch(f.name.casefold(), pattern.casefold()):
            continue
        if exts and Path(f.name).suffix.lower() not in exts:
            continue
        if larger_bytes is not None and f.size < larger_bytes:
            continue
        if smaller_bytes is not None and f.size > smaller_bytes:
            continue
        if older_seconds is not None:
            age = max(0.0, now - f.mtime) if f.mtime > 0 else 0.0
            if age < older_seconds:
                continue
        if empty_only and f.size != 0:
            continue
        if junk_only and not is_junk_file(f.name):
            continue
        if cat_norm and categorize_extension(f.name).casefold() != cat_norm:
            continue
        matched.append(f)
    return matched


def _quarantine_or_unlink(
    root: Path,
    targets: list[Path],
    permanent: bool,
    dry_run: bool,
    undo_log: UndoLog | None = None,
) -> tuple[int, int, list[str]]:
    """Safely quarantine (default) or permanently remove a list of files/dirs."""
    handled = 0
    reclaimed = 0
    errors: list[str] = []
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    trash_batch = root / TRASH_DIRNAME / stamp
    if not permanent and not dry_run and targets:
        trash_batch.mkdir(parents=True, exist_ok=True)

    for src in targets:
        if not (src.exists() or src.is_symlink()):
            continue
        try:
            size = 0 if (src.is_symlink() or src.is_dir()) else src.stat().st_size
        except OSError:
            size = 0
        if dry_run:
            handled += 1
            reclaimed += size
            continue
        try:
            if permanent:
                if src.is_dir() and not src.is_symlink():
                    shutil.rmtree(src)
                else:
                    src.unlink()
            else:
                try:
                    rel = src.relative_to(root)
                except ValueError:
                    rel = Path(src.name)
                dest = make_unique_path(trash_batch / rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dest))
                if undo_log is not None:
                    undo_log.record("quarantine", src, dest)
            handled += 1
            reclaimed += size
        except OSError as exc:
            errors.append(f"{src.name}: {exc.strerror or exc}")

    if not permanent and not dry_run and handled == 0 and trash_batch.exists():
        try:
            trash_batch.rmdir()
            (root / TRASH_DIRNAME).rmdir()
        except OSError:
            pass
    return handled, reclaimed, errors


def cmd_help(argv: list[str], style: Style) -> int:
    topic = argv[0] if argv else None
    print(render_help(style, topic))
    return 0


def cmd_rm(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc rm", add_help=True)
    parser.add_argument("targets", nargs="*", help="Single or multiple file/folder paths to delete.")
    parser.add_argument("-p", "--path", help="Base directory for bulk/filter/all deletion.")
    parser.add_argument("--pattern", help="Glob match (e.g. '*.tmp', 'IMG_*').")
    parser.add_argument("--ext", help="Comma-separated extensions (e.g. .log,.bak,.tmp).")
    parser.add_argument("--larger", help="Files >= size (e.g. 50M, 1G).")
    parser.add_argument("--smaller", help="Files <= size (e.g. 10K, 0B).")
    parser.add_argument("--older", help="Files unmodified for duration (e.g. 30d, 12h, 2w).")
    parser.add_argument("--empty", action="store_true", help="Match 0-byte files.")
    parser.add_argument("--junk", action="store_true", help="Match OS junk files (.DS_Store, Thumbs.db, ._*).")
    parser.add_argument("--type", dest="category", help="Filter by category (Music, Photos, Videos, Documents, Archives, Code, Other).")
    parser.add_argument("--all", dest="delete_all", action="store_true", help="Target ALL files inside --path (or cwd).")
    parser.add_argument("-r", "--recursive", action="store_true", help="Include subdirectories.")
    parser.add_argument("--include-dirs", action="store_true", help="Allow deleting empty/targeted directories when using --all.")
    parser.add_argument("-i", "--interactive", action="store_true", help="Pick files to delete via arrow-key checklist.")
    parser.add_argument("--permanent", action="store_true", help="Permanently unlink instead of moving to .dysfunc_trash.")
    parser.add_argument("--dry-run", action="store_true", help="Preview targets without deleting.")
    parser.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt.")
    args = parser.parse_args(argv)

    has_filter = any([
        args.pattern, args.ext, args.larger, args.smaller, args.older,
        args.empty, args.junk, args.category, args.delete_all, args.interactive,
    ])
    if not args.targets and not has_filter:
        print(render_help(style, "rm"))
        return 1

    try:
        larger_b = parse_size(args.larger) if args.larger else None
        smaller_b = parse_size(args.smaller) if args.smaller else None
        older_s = parse_duration_seconds(args.older) if args.older else None
    except ValueError as exc:
        print(f"\n  {style.red('!')} {exc}")
        return 1

    targets: list[Path] = []
    if args.targets and not has_filter:
        root = Path(os.path.expanduser(args.path)).resolve() if args.path else Path.cwd().resolve()
        for raw in args.targets:
            p = Path(os.path.expanduser(raw))
            if not (p.exists() or p.is_symlink()):
                print(f"  {style.yellow('!')} Missing: {raw}")
                continue
            if is_protected_path(p):
                print(f"  {style.bright_red('!')} Refusing protected path: {p}")
                return 1
            if p.is_dir() and not p.is_symlink() and not args.recursive:
                print(f"  {style.yellow('!')} Skipping directory '{p.name}' (pass -r/--recursive to delete directories).")
                continue
            targets.append(p.resolve() if not p.is_symlink() else p)
        if not targets:
            print(f"\n  {style.yellow('!')} No valid targets matched.")
            return 1
        # Quarantine root defaults to common parent
        if len(targets) == 1:
            root = targets[0].parent
    else:
        base_dir = args.path or (args.targets[0] if len(args.targets) == 1 and Path(args.targets[0]).is_dir() else None)
        root = _resolve_safe_dir(base_dir, style)
        if root is None:
            return 1
        idx = fast_scan(root, include_hidden=args.junk)
        entries = idx.files if args.recursive else [f for f in idx.files if f.parent == root]
        if args.delete_all:
            selected_entries = list(entries)
        else:
            selected_entries = filter_entries(
                entries,
                pattern=args.pattern,
                exts=_parse_ext_list(args.ext),
                larger_bytes=larger_b,
                smaller_bytes=smaller_b,
                older_seconds=older_s,
                empty_only=args.empty,
                junk_only=args.junk,
                category=args.category,
            )
        if args.interactive:
            if not selected_entries:
                print(f"\n  {style.bright_green('✓')} No matching files found.")
                return 0
            opts = [
                ToggleItem(
                    str(i),
                    f"{f.path.relative_to(root)}  ({format_bytes(f.size)})",
                    checked=False,
                )
                for i, f in enumerate(selected_entries[:100])
            ]
            picked = toggle_menu("Select files to remove (Space to mark):", opts, style, "Proceed with marked files")
            if picked is None:
                print(f"  {style.dim('Cancelled.')}")
                return 0
            targets = [selected_entries[int(t.key)].path for t in picked if t.checked]
        else:
            targets = [f.path for f in selected_entries]
            if args.delete_all and args.include_dirs:
                sub_dirs = [d.path for d in idx.folders if (args.recursive or d.depth == 1)]
                sub_dirs.sort(key=lambda p: len(p.parts), reverse=True)
                targets.extend(sub_dirs)

    if not targets:
        print(f"\n  {style.bright_green('✓')} No matching files to remove.")
        return 0

    total_bytes = 0
    rows: list[str] = []
    for p in targets:
        try:
            sz = 0 if (p.is_symlink() or p.is_dir()) else p.stat().st_size
        except OSError:
            sz = 0
        total_bytes += sz
        kind = "[DIR]" if (p.is_dir() and not p.is_symlink()) else "[FILE]"
        try:
            label = str(p.relative_to(root))
        except ValueError:
            label = str(p)
        rows.append(f"{style.red(kind)} {label}  {style.dim(format_bytes(sz))}")

    mode_str = "PERMANENT unlink" if args.permanent else "quarantine → .dysfunc_trash"
    print(render_section_header(style, "Delete Plan", f"{len(targets)} target(s) · {format_bytes(total_bytes)} · {mode_str}"))
    pager_view("Matched targets", rows, style, page_size=8)

    if args.dry_run:
        print(f"\n  {style.bright_yellow('[DRY-RUN]')} Zero files touched.")
        return 0

    if not args.yes:
        verb = "PERMANENTLY DELETE" if args.permanent else "move to .dysfunc_trash"
        if not confirm(f"Confirm: {verb} {len(targets)} item(s) ({format_bytes(total_bytes)})?", style, default=False):
            print(f"  {style.dim('Aborted — nothing deleted.')}")
            return 0

    undo_log = UndoLog(root=root)
    handled, freed, errs = _quarantine_or_unlink(root, targets, permanent=args.permanent, dry_run=False, undo_log=undo_log)
    if not args.permanent and undo_log.has_actions:
        undo_log.save()

    verb_done = "Deleted" if args.permanent else "Quarantined"
    print(f"\n  {style.bright_green('✓')} {verb_done} {handled} item(s) ({format_bytes(freed)}).")
    if not args.permanent and handled:
        print(f"  {style.dim('Rollback:')} dysfunc undo \"{root}\"")
    for e in errs[:5]:
        print(f"  {style.yellow('!')} {e}")
    return 0


def cmd_dupes(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc dupes")
    parser.add_argument("path", nargs="?")
    parser.add_argument("--global", dest="cross_folder", action="store_true", help="Check duplicates across all folders.")
    parser.add_argument("--hash", action="store_true", help="Verify byte-identical content via SHA-256 digest.")
    parser.add_argument("--quarantine", action="store_true", help="Move duplicates to .dysfunc_trash.")
    parser.add_argument("--permanent", action="store_true", help="Permanently unlink duplicates.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    args = parser.parse_args(argv)

    root = _resolve_safe_dir(args.path, style)
    if root is None:
        return 1
    idx = fast_scan(root)
    opts = DeclutterOptions(
        same_folder_duplicates=True,
        cross_folder_duplicates=args.cross_folder,
        content_hash_duplicates=args.hash,
        detect_corrupted=False,
        include_junk=False,
        safe_quarantine=not args.permanent,
    )
    plan = analyze_declutter(idx, opts)
    print(render_section_header(style, "Duplicate Scan", f"{len(plan.items)} duplicate(s) · {format_bytes(plan.total_bytes)}"))
    if not plan.items:
        print(f"  {style.bright_green('✓')} Zero duplicates detected.")
        return 0
    rows = [
        f"{style.yellow('[DUP]')} {i.entry.path.relative_to(root)}  {style.dim(f'({format_bytes(i.entry.size)} · {i.reason})')}"
        for i in plan.items
    ]
    pager_view("Duplicates found", rows, style, page_size=8)

    if args.dry_run or not (args.quarantine or args.permanent):
        if not args.dry_run:
            print(f"\n  {style.dim('Report-only mode. Re-run with --quarantine or --permanent to clean.')}")
        return 0

    if not args.yes and not confirm(
        f"{'Permanently delete' if args.permanent else 'Quarantine'} {len(plan.items)} duplicate(s)?",
        style,
        default=False,
    ):
        print(f"  {style.dim('Cancelled.')}")
        return 0
    undo_log = UndoLog(root=root)
    res = apply_declutter(root, plan, safe_quarantine=not args.permanent, undo_log=undo_log)
    if not args.permanent and undo_log.has_actions:
        undo_log.save()
    print(f"\n  {style.bright_green('✓')} Handled {res.quarantined or res.removed} duplicate(s) ({format_bytes(res.bytes_freed)}).")
    return 0


def cmd_check(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc check")
    parser.add_argument("path", nargs="?")
    parser.add_argument("--quarantine", action="store_true")
    parser.add_argument("--permanent", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    args = parser.parse_args(argv)

    root = _resolve_safe_dir(args.path, style)
    if root is None:
        return 1
    idx = fast_scan(root)
    plan = analyze_declutter(
        idx,
        DeclutterOptions(
            same_folder_duplicates=False,
            cross_folder_duplicates=False,
            content_hash_duplicates=False,
            detect_corrupted=True,
            include_junk=False,
            safe_quarantine=not args.permanent,
        ),
    )
    print(render_section_header(style, "Integrity Check", f"{len(idx.files)} files scanned · {len(plan.items)} issue(s)"))
    if not plan.items:
        print(f"  {style.bright_green('✓')} All checked files passed signature/integrity checks.")
        return 0
    rows = [
        f"{style.red('[BAD]')} {i.entry.path.relative_to(root)}  {style.dim(f'({format_bytes(i.entry.size)} · {i.reason})')}"
        for i in plan.items
    ]
    pager_view("Corrupt / broken entries", rows, style, page_size=8)

    if args.dry_run or not (args.quarantine or args.permanent):
        if not args.dry_run:
            print(f"\n  {style.dim('Report-only mode. Re-run with --quarantine or --permanent to clean.')}")
        return 0

    if not args.yes and not confirm(
        f"{'Permanently delete' if args.permanent else 'Quarantine'} {len(plan.items)} corrupt/broken file(s)?",
        style,
        default=False,
    ):
        print(f"  {style.dim('Cancelled.')}")
        return 0
    undo_log = UndoLog(root=root)
    res = apply_declutter(root, plan, safe_quarantine=not args.permanent, undo_log=undo_log)
    if not args.permanent and undo_log.has_actions:
        undo_log.save()
    print(f"\n  {style.bright_green('✓')} Handled {res.quarantined or res.removed} corrupt/broken file(s).")
    return 0


def cmd_music(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc music")
    parser.add_argument("path", nargs="?")
    parser.add_argument("--mode", choices=["inspect", "append", "pad", "gaps", "reindex", "id3"], default="inspect")
    parser.add_argument("--sort", choices=["mtime", "mtime-desc", "name", "id3", "size"], default="mtime")
    parser.add_argument("--artist", action="store_true", help="Include artist tag in --mode id3 filenames.")
    parser.add_argument("--m3u", action="store_true", help="Also generate ordered playlist.m3u files.")
    parser.add_argument("--top-only", action="store_true", help="Inspect/fix only the root directory.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    args = parser.parse_args(argv)

    root = _resolve_safe_dir(args.path, style)
    if root is None:
        return 1

    # Always show intelligent sequence diagnostics first!
    dirs = [root] if args.top_only else [root] + [f.path for f in fast_scan(root).folders]
    diag_rows: list[str] = []
    for d in dirs:
        rep = analyze_sequence(d, is_dir_group=False)
        if rep.total_items == 0:
            continue
        rel = "." if d == root else str(d.relative_to(root))
        badge = style.bright_green("[OK]") if rep.is_clean else style.yellow("[CHECK]")
        tag = " (audio)" if rep.is_audio_folder else ""
        diag_rows.append(f"{badge} {rel}{tag}: {rep.status_summary()}")

    print(render_section_header(style, "Sequence & MP3 Track Audit", f"{len(diag_rows)} non-empty dir(s)"))
    pager_view("Directory sequence diagnostics", diag_rows, style, page_size=8)

    if args.mode == "inspect":
        if args.m3u and not args.dry_run:
            mfolders = find_music_folders(root)
            if mfolders:
                cnt, _ = generate_m3u_playlists(mfolders)
                print(f"\n  {style.bright_green('✓')} Generated {cnt} playlist.m3u file(s).")
        else:
            print(f"\n  {style.dim('Fix options: --mode append | pad | gaps | reindex | id3  (plus --sort mtime|name|id3)')}")
        return 0

    sort_map = {"mtime": "mtime_asc", "mtime-desc": "mtime_desc", "name": "name", "id3": "id3", "size": "size_desc"}
    mode_map = {"append": "append", "pad": "pad_only", "gaps": "gaps_only", "reindex": "reindex"}

    if args.mode == "id3":
        plan = plan_music_order(root, recursive=not args.top_only, include_artist=args.artist)
    else:
        plan = plan_smart_sequence(
            root,
            mode=mode_map[args.mode],
            sort_by=sort_map[args.sort],
            recursive=not args.top_only,
            include_folders=False,
            include_files=True,
        )

    if not plan.ops:
        print(f"\n  {style.bright_green('✓')} Sequence is already valid — zero renames required.")
        for n in plan.notes:
            print(f"    {style.dim(n)}")
    else:
        rows = [
            f"{op.src.name}  {style.bright_green('→')}  {op.dst.name}  {style.dim(f'({op.reason})')}"
            for op in plan.ops
        ]
        pager_view(plan.mode_label, rows, style, page_size=8)
        if args.dry_run:
            print(f"\n  {style.bright_yellow('[DRY-RUN]')} Zero files renamed.")
            return 0
        if args.yes or confirm(f"Apply {len(plan.ops)} rename(s)?", style, default=True):
            undo_log = UndoLog(root=root)
            res = apply_organize(plan, undo_log=undo_log)
            if undo_log.has_actions:
                undo_log.save()
            print(f"\n  {style.bright_green('✓')} Applied {res.applied} rename(s).")
            for e in res.errors[:5]:
                print(f"  {style.yellow('!')} {e}")
        else:
            print(f"  {style.dim('Cancelled.')}")
            return 0

    if args.m3u and not args.dry_run:
        mfolders = find_music_folders(root)
        if mfolders:
            cnt, _ = generate_m3u_playlists(mfolders)
            print(f"  {style.bright_green('✓')} Generated {cnt} playlist.m3u file(s).")
    return 0


def cmd_sort(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc sort")
    parser.add_argument("path", nargs="?")
    parser.add_argument("--by", choices=["number", "music", "type", "date", "alpha", "mtime"], required=True)
    parser.add_argument("--mode", choices=["append", "pad", "gaps", "reindex"], default="append")
    parser.add_argument("--sort", choices=["mtime", "mtime-desc", "name", "id3", "size"], default="mtime")
    parser.add_argument("-r", "--recursive", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    args = parser.parse_args(argv)

    root = _resolve_safe_dir(args.path, style)
    if root is None:
        return 1

    sort_map = {"mtime": "mtime_asc", "mtime-desc": "mtime_desc", "name": "name", "id3": "id3", "size": "size_desc"}
    mode_map = {"append": "append", "pad": "pad_only", "gaps": "gaps_only", "reindex": "reindex"}

    if args.by == "number":
        plan = plan_smart_sequence(
            root, mode=mode_map[args.mode], sort_by=sort_map[args.sort],
            recursive=args.recursive, include_folders=True, include_files=True,
        )
    elif args.by == "mtime":
        plan = plan_smart_sequence(
            root, mode="reindex", sort_by="mtime_asc",
            recursive=args.recursive, include_folders=False, include_files=True,
        )
    elif args.by == "music":
        plan = plan_music_order(root, recursive=args.recursive)
    elif args.by == "type":
        plan = plan_sort_by_type(root, recursive=args.recursive)
    elif args.by == "date":
        plan = plan_sort_by_date(root, recursive=args.recursive)
    else:
        plan = plan_sort_alphabetical(root)

    if not plan.ops:
        print(f"\n  {style.bright_green('✓')} Already organized — zero changes needed.")
        return 0
    rows = [f"{op.src.name}  {style.bright_green('→')}  {op.dst.relative_to(root) if op.dst.is_relative_to(root) else op.dst.name}" for op in plan.ops]
    pager_view(plan.mode_label, rows, style, page_size=8)
    if args.dry_run:
        print(f"\n  {style.bright_yellow('[DRY-RUN]')} Zero changes made.")
        return 0
    if not args.yes and not confirm(f"Apply {len(plan.ops)} change(s)?", style, default=True):
        print(f"  {style.dim('Cancelled.')}")
        return 0
    undo_log = UndoLog(root=root)
    res = apply_organize(plan, undo_log=undo_log)
    if undo_log.has_actions:
        undo_log.save()
    print(f"\n  {style.bright_green('✓')} Organized {res.applied} item(s).")
    return 0


def cmd_rename(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc rename")
    parser.add_argument("path", nargs="?")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    args = parser.parse_args(argv)

    root = _resolve_safe_dir(args.path, style)
    if root is None:
        return 1
    ops = find_ugly_names(root)
    if not ops:
        print(f"\n  {style.bright_green('✓')} All names are FAT32 / MP3-player safe.")
        return 0
    rows = [f"{op.src.name}  {style.bright_green('→')}  {op.dst.name}" for op in ops]
    pager_view("Rename Doctor preview", rows, style, page_size=8)
    if args.dry_run:
        return 0
    if not args.yes and not confirm(f"Sanitize {len(ops)} filename(s)?", style, default=True):
        return 0
    undo_log = UndoLog(root=root)
    cnt, _ = apply_rename_doctor(ops, undo_log=undo_log)
    if undo_log.has_actions:
        undo_log.save()
    print(f"\n  {style.bright_green('✓')} Sanitized {cnt} filename(s).")
    return 0


def cmd_prune(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc prune")
    parser.add_argument("path", nargs="?")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    args = parser.parse_args(argv)

    root = _resolve_safe_dir(args.path, style)
    if root is None:
        return 1
    empties = find_empty_folders(root)
    if not empties:
        print(f"\n  {style.bright_green('✓')} No empty directories found.")
        return 0
    rows = [f"{style.dim('[EMPTY]')} {d.relative_to(root)}" for d in empties]
    pager_view("Empty directories", rows, style, page_size=8)
    if args.dry_run:
        return 0
    if not args.yes and not confirm(f"Remove {len(empties)} empty directory(ies)?", style, default=True):
        return 0
    cnt, _ = sweep_empty_folders(empties)
    print(f"\n  {style.bright_green('✓')} Removed {cnt} empty directory(ies).")
    return 0


def cmd_stats(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc stats")
    parser.add_argument("path", nargs="?")
    parser.add_argument("--top", type=int, default=8)
    args = parser.parse_args(argv)

    root = _resolve_safe_dir(args.path, style)
    if root is None:
        return 1
    idx = fast_scan(root)
    _pkey, plabel = idx.detect_profile()
    cats, biggest = build_storage_snapshot(idx, top_n=args.top)
    print(render_section_header(style, f"Storage Stats · {root.name}", f"{plabel}"))
    print(f"  {idx.summary_line()}")
    total = max(1, idx.total_size)
    print("")
    for cat, count, size in cats:
        pct = (size / total) * 100.0
        bar_len = int(round((size / total) * 20))
        bar = style.cyan("█" * bar_len) + style.dim("░" * (20 - bar_len))
        print(f"    {cat:<10} {bar} {format_bytes(size):>9}  {style.dim(f'({count} files, {pct:.0f}%)')}")
    if biggest:
        rows = [f"{style.yellow(format_bytes(sz).rjust(9))}  {rel}" for rel, sz in biggest]
        pager_view(f"Top {len(biggest)} largest files", rows, style, page_size=8)
    return 0


def cmd_find(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc find")
    parser.add_argument("path", nargs="?")
    parser.add_argument("--pattern")
    parser.add_argument("--ext")
    parser.add_argument("--larger")
    parser.add_argument("--smaller")
    parser.add_argument("--older")
    parser.add_argument("--empty", action="store_true")
    parser.add_argument("--type", dest="category")
    parser.add_argument("--top-only", action="store_true")
    args = parser.parse_args(argv)

    root = _resolve_safe_dir(args.path, style)
    if root is None:
        return 1
    try:
        larger_b = parse_size(args.larger) if args.larger else None
        smaller_b = parse_size(args.smaller) if args.smaller else None
        older_s = parse_duration_seconds(args.older) if args.older else None
    except ValueError as exc:
        print(f"\n  {style.red('!')} {exc}")
        return 1

    idx = fast_scan(root)
    entries = [f for f in idx.files if f.parent == root] if args.top_only else idx.files
    found = filter_entries(
        entries,
        pattern=args.pattern,
        exts=_parse_ext_list(args.ext),
        larger_bytes=larger_b,
        smaller_bytes=smaller_b,
        older_seconds=older_s,
        empty_only=args.empty,
        category=args.category,
    )
    print(render_section_header(style, "Search Results", f"{len(found)} match(es)"))
    if not found:
        print(f"  {style.dim('No matching files.')}")
        return 0
    rows = []
    for f in found:
        dt = datetime.fromtimestamp(f.mtime).strftime("%Y-%m-%d") if f.mtime > 0 else "—"
        rows.append(f"{style.yellow(format_bytes(f.size).rjust(9))}  {style.dim(dt)}  {f.path.relative_to(root)}")
    pager_view("Matches", rows, style, page_size=8)
    return 0


def cmd_info(argv: list[str], style: Style) -> int:
    if not argv:
        print(render_help(style, "info"))
        return 1
    target = Path(os.path.expanduser(argv[0]))
    if not (target.exists() or target.is_symlink()):
        print(f"\n  {style.red('!')} Not found: {target}")
        return 1
    st = os.lstat(target)
    mode_oct = oct(stat.S_IMODE(st.st_mode))
    mtime_s = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    print(render_section_header(style, f"File Info · {target.name}", str(target.resolve() if not target.is_symlink() else target)))
    print(f"    Inode:       {st.st_ino}")
    print(f"    Mode:        {stat.filemode(st.st_mode)} ({mode_oct})")
    print(f"    UID / GID:   {st.st_uid}:{st.st_gid}")
    print(f"    Size:        {format_bytes(st.st_size)} ({st.st_size:,} bytes)")
    print(f"    Modified:    {mtime_s}")
    if target.is_symlink():
        print(f"    Target:      {os.readlink(target)} ({'OK' if target.exists() else 'DANGLING'})")
    elif target.is_file():
        print(f"    Signature:   {detect_format_label(target)}")
        print(f"    Category:    {categorize_extension(target.name)}")
        if st.st_size <= 256 * 1024 * 1024:
            try:
                print(f"    SHA-256:     {sha256_file(target)}")
            except OSError:
                print(f"    SHA-256:     {style.dim('unreadable')}")
        if target.suffix.lower() in AUDIO_EXTENSIONS:
            tag = read_audio_tag(target)
            if any([tag.track, tag.title, tag.artist, tag.album]):
                print(f"    ID3 Tag:     track={tag.track or '-'} · artist={tag.artist or '-'} · title={tag.title or '-'}")
    print("")
    return 0


def cmd_trash(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc trash")
    parser.add_argument("path", nargs="?")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--restore", action="store_true")
    parser.add_argument("--empty", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    args = parser.parse_args(argv)

    root = _resolve_safe_dir(args.path, style)
    if root is None:
        return 1

    if args.restore:
        if not args.yes and not args.dry_run and not confirm("Restore quarantined & renamed items from last run?", style, default=False):
            return 0
        res = rollback_last_run(root, dry_run=args.dry_run)
        if not res.manifest_found:
            print(f"  {style.yellow('!')} No .dysfunc-undo.json found in {root}")
            return 1
        print(f"  {style.bright_green('✓')} {'Would restore' if args.dry_run else 'Restored'} {res.restored} item(s).")
        return 0

    items = list_quarantine(root)
    total = sum(sz for _, sz in items)
    print(render_section_header(style, "Quarantine (.dysfunc_trash)", f"{len(items)} item(s) · {format_bytes(total)}"))
    if not items:
        print(f"  {style.bright_green('✓')} Quarantine is empty.")
        return 0

    if args.empty:
        if args.dry_run:
            print(f"  {style.bright_yellow('[DRY-RUN]')} Would permanently purge {len(items)} item(s) ({format_bytes(total)}).")
            return 0
        if not args.yes and not confirm(f"Permanently purge {len(items)} quarantined item(s) ({format_bytes(total)})?", style, default=False):
            print(f"  {style.dim('Cancelled.')}")
            return 0
        cnt, freed = purge_quarantine(root)
        print(f"  {style.bright_green('✓')} Purged {cnt} item(s), reclaimed {format_bytes(freed)}.")
        return 0

    rows = [f"{style.yellow(format_bytes(sz).rjust(9))}  {p.relative_to(root)}" for p, sz in items]
    pager_view("Quarantined items", rows, style, page_size=8)
    print(f"\n  {style.dim('Actions: dysfunc trash --restore  |  dysfunc trash --empty')}")
    return 0


def cmd_undo(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc undo")
    parser.add_argument("path", nargs="?")
    parser.add_argument("-p", "--path-opt", dest="path_opt")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    args = parser.parse_args(argv)

    raw = args.path_opt or args.path
    root = _resolve_safe_dir(raw, style)
    if root is None:
        return 1
    if not args.yes and not args.dry_run and not confirm(f"Rollback last DysFunc run in {root}?", style, default=False):
        print(f"  {style.dim('Cancelled.')}")
        return 0
    res = rollback_last_run(root, dry_run=args.dry_run)
    if not res.manifest_found:
        print(f"  {style.yellow('!')} No .dysfunc-undo.json found in {root}.")
        return 1
    verb = "Would restore" if args.dry_run else "Restored"
    print(f"  {style.bright_green('✓')} {verb} {res.restored} item(s) ({res.skipped} skipped).")
    for d in res.details[:12]:
        print(f"      {style.dim(d)}")
    if len(res.details) > 12:
        print(f"      {style.dim(f'…and {len(res.details) - 12} more item(s).')}")
    for w in res.system_warnings[:3]:
        print(f"  {style.yellow('!')} {w}")
    for e in res.errors[:5]:
        print(f"  {style.yellow('!')} {e}")
    if res.redo_saved:
        print(f"  {style.dim('Saved .dysfunc-redo.json — run `dysfunc redo` to re-apply.')}")
    return 0


def cmd_redo(argv: list[str], style: Style) -> int:
    parser = argparse.ArgumentParser(prog="dysfunc redo")
    parser.add_argument("path", nargs="?", default=".")
    parser.add_argument("-p", "--path", dest="path_opt")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-y", "--yes", action="store_true")
    args = parser.parse_args(argv)

    raw = args.path_opt or args.path
    root = _resolve_safe_dir(raw, style)
    if root is None:
        return 1
    if not args.yes and not args.dry_run and not confirm(f"Re-apply last undone DysFunc run in {root}?", style, default=False):
        print(f"  {style.dim('Cancelled.')}")
        return 0
    res = redo_last_undo(root, dry_run=args.dry_run)
    if not res.manifest_found:
        print(f"  {style.yellow('!')} No .dysfunc-redo.json found in {root}.")
        return 1
    verb = "Would re-apply" if args.dry_run else "Re-applied"
    print(f"  {style.bright_green('✓')} {verb} {res.restored} item(s) ({res.skipped} skipped).")
    for d in res.details[:12]:
        print(f"      {style.dim(d)}")
    if len(res.details) > 12:
        print(f"      {style.dim(f'…and {len(res.details) - 12} more item(s).')}")
    for w in res.system_warnings[:3]:
        print(f"  {style.yellow('!')} {w}")
    for e in res.errors[:5]:
        print(f"  {style.yellow('!')} {e}")
    return 0


def cmd_ai(argv: list[str], style: Style) -> int:
    from .ai_agent import run_ai_session
    parser = argparse.ArgumentParser(prog="dysfunc ai")
    parser.add_argument("prompt", nargs="*", help="Optional starting prompt or question.")
    parser.add_argument("-p", "--path", help="Optional working directory / drive path.")
    args = parser.parse_args(argv)
    target: Path | None = None
    if args.path:
        target = Path(os.path.expanduser(args.path))
        if not target.exists() or not target.is_dir():
            print(f"\n  {style.red('!')} Directory not found: {target}")
            return 1
    initial = " ".join(args.prompt).strip() or None
    return run_ai_session(style, initial_prompt=initial, target_path=target)


def cmd_settings(argv: list[str], style: Style) -> int:
    _ = argv
    from .ai_agent import configure_ai_interactive
    from .config import load_config
    cfg = load_config()
    cfg.auto_save_active_key()
    configure_ai_interactive(cfg, style)
    return 0


def cmd_update(argv: list[str], style: Style) -> int:
    from .config import load_config
    from .spinner import Spinner
    from .updater import check_for_update, perform_update

    parser = argparse.ArgumentParser(prog="dysfunc update")
    parser.add_argument("--check-only", action="store_true", help="Check without installing.")
    args = parser.parse_args(argv)
    cfg = load_config()
    with Spinner("Checking GitHub (SimplStudios/DysFunc) for updates...", style=style):
        res = check_for_update(cfg, force=True, timeout=6.0)
    if res.error:
        print(f"\n  {style.yellow('!')} Update check failed: {res.error}")
        return 1
    if not res.update_available:
        print(f"\n  {style.bright_green('✓')} DysFunction v{res.current_version} is already up to date (latest: v{res.latest_version}).")
        return 0
    print(f"\n  {style.bright_yellow('↑')} Update available: v{res.current_version} → {style.bright_green(f'v{res.latest_version}')}")
    if args.check_only:
        return 0
    ok, msg = perform_update(style)
    if ok:
        print(f"  {style.bright_green('✓')} {msg}")
        return 0
    print(f"  {style.red('!')} {msg}")
    return 1


def cmd_jobs(argv: list[str], style: Style) -> int:
    from .config import load_config, load_jobs, prune_expired_jobs
    parser = argparse.ArgumentParser(prog="dysfunc jobs")
    parser.add_argument("--prune", action="store_true", help="Remove expired undo manifests now.")
    args = parser.parse_args(argv)
    if args.prune:
        removed = prune_expired_jobs()
        print(f"\n  {style.bright_green('✓')} Pruned {removed} expired undo manifest(s).")
        return 0
    cfg = load_config()
    jobs = load_jobs()
    ret_lbl = "forever" if cfg.retention_days == 0 else f"{cfg.retention_days} day(s)"
    print(render_section_header(style, "Recent DysFunction Jobs", f"retention policy: {ret_lbl}"))
    if not jobs:
        print(f"  {style.dim('No saved undo manifests yet.')}")
        return 0
    now = datetime.now()
    rows: list[str] = []
    for j in reversed(jobs):
        exp_raw = j.get("expires_at") or ""
        if not exp_raw:
            exp_txt = "never expires"
        else:
            try:
                delta = datetime.fromisoformat(exp_raw) - now
                if delta.total_seconds() <= 0:
                    exp_txt = "expired"
                else:
                    days = delta.days
                    hrs = delta.seconds // 3600
                    exp_txt = f"expires in {days}d {hrs}h"
            except ValueError:
                exp_txt = exp_raw
        ops_count = j.get("actions", 0)
        redo_tag = " · redo ready" if j.get("has_redo") else ""
        rows.append(f"{j.get('root')}  {style.dim(f'({ops_count} ops{redo_tag} · {exp_txt})')}")
    pager_view("Undo/Redo receipts", rows, style, page_size=8)
    tip = 'Tip: Run `dysfunc undo "<path>"`, `dysfunc redo "<path>"`, or `dysfunc jobs --prune`.'
    print(f"\n  {style.dim(tip)}")
    return 0


def cmd_go(argv: list[str], style: Style) -> int:
    from .config import load_config
    from .go_runner import execute_go_plan, handle_go_management, merged_go_aliases, parse_go_tokens

    handled = handle_go_management(argv, style)
    if handled is not None:
        return handled

    cfg = load_config()
    plan = parse_go_tokens(argv, default_target=Path.cwd(), aliases=merged_go_aliases(cfg))
    ok, _info = execute_go_plan(plan, style=style)
    return 0 if ok else 1


def cmd_history(argv: list[str], style: Style) -> int:
    from .history import delete_conversation, get_history_dir, list_conversations, load_conversation

    sub = argv[0].lower() if argv else "list"
    target = argv[1] if len(argv) > 1 else ""
    if sub in ("json", "view", "show"):
        if not target:
            items = list_conversations(limit=1)
            if not items:
                print(f"\n  {style.dim('No saved conversations yet.')}\n")
                return 0
            target = items[0]["id"]
        rec, path = load_conversation(target)
        if rec is None or path is None:
            print(f"\n  {style.red('!')} Conversation not found: {target}\n")
            return 1
        print(path.read_text(encoding="utf-8"))
        return 0
    if sub in ("delete", "del", "rm"):
        if not target:
            print(f"\n  {style.yellow('!')} Usage: dysfunc history delete <id-or-number>\n")
            return 1
        ok, msg = delete_conversation(target)
        icon = style.bright_green("✓") if ok else style.red("!")
        print(f"\n  {icon} {msg}\n")
        return 0 if ok else 1
    if sub in ("dir", "path"):
        print(str(get_history_dir()))
        return 0

    items = list_conversations(limit=25)
    print(f"\n  {style.bold('Saved AI Conversations')} {style.dim(f'({get_history_dir()})')}")
    if not items:
        print(f"  {style.dim('No saved conversations yet — chat with `dysfunc ai` to save JSON history.')}\n")
        return 0
    for idx, it in enumerate(items, 1):
        ts = (it.get("updated_at") or "").replace("T", " ")[:16]
        turns = it.get("turn_count", 0)
        prov = it.get("provider") or "?"
        mdl = it.get("model") or "?"
        sid = it["id"]
        print(
            f"  {style.cyan(f'{idx:>2}.')} {it['title']}  "
            f"{style.dim(f'[{ts} · {turns}t · {prov}/{mdl} · {sid}]')}"
        )
    print(f"\n  {style.dim('Resume in chat: /history · View JSON: dysfunc history json <#|id> · Delete: dysfunc history delete <#|id>')}\n")
    return 0


SUBCOMMANDS = {
    "help": cmd_help,
    "go": cmd_go,
    "ai": cmd_ai,
    "agent": cmd_ai,
    "history": cmd_history,
    "hist": cmd_history,
    "chats": cmd_history,
    "settings": cmd_settings,
    "config": cmd_settings,
    "update": cmd_update,
    "jobs": cmd_jobs,
    "rm": cmd_rm,
    "delete": cmd_rm,
    "del": cmd_rm,
    "dupes": cmd_dupes,
    "duplicates": cmd_dupes,
    "check": cmd_check,
    "verify": cmd_check,
    "music": cmd_music,
    "sort": cmd_sort,
    "rename": cmd_rename,
    "prune": cmd_prune,
    "stats": cmd_stats,
    "du": cmd_stats,
    "find": cmd_find,
    "search": cmd_find,
    "info": cmd_info,
    "trash": cmd_trash,
    "undo": cmd_undo,
    "redo": cmd_redo,
}
