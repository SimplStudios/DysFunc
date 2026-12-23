"""Main CLI router and calm, paginated 3-phase interactive wizard for DysFunction (cmd: dysfunc)."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from . import __tagline__, __version__
from .ascii_art import (
    Style,
    render_goodbye,
    render_info_box,
    render_phase_header,
    render_section_header,
    render_step_progress,
    render_welcome,
)
from .commands import SUBCOMMANDS
from .config import load_config, prune_expired_jobs
from .declutter import DeclutterOptions, analyze_declutter, apply_declutter
from .go_runner import execute_go_plan, merged_go_aliases, parse_go_tokens
from .spinner import Spinner
from .updater import maybe_auto_update_on_start
from .drives import LocationChoice, discover_locations
from .organizer import (
    OrganizePlan,
    analyze_sequence,
    apply_organize,
    plan_music_order,
    plan_smart_sequence,
    plan_sort_alphabetical,
    plan_sort_by_date,
    plan_sort_by_type,
)
from .platform_check import get_os_profile, is_protected_path, is_root, is_windows, require_supported_os
from .polish import (
    apply_rename_doctor,
    build_storage_snapshot,
    find_empty_folders,
    find_music_folders,
    find_ugly_names,
    generate_m3u_playlists,
    sweep_empty_folders,
    write_summary_report,
)
from .scanner import ScanIndex, fast_scan
from .ui import (
    MenuItem,
    ToggleItem,
    confirm,
    pager_view,
    pause_step,
    prompt_path,
    select_menu,
    toggle_menu,
)
from .undo import UndoLog, rollback_last_run
from .utils import format_bytes


def _invoked_prog() -> str:
    if shutil.which("dysfunc"):
        return "dysfunc"
    if sys.argv and sys.argv[0].endswith("__main__.py"):
        return "python3 -m dysfunc_cli"
    return sys.argv[0] if sys.argv else "dysfunc"


def _choose_target(style: Style) -> Path | None:
    """Interactive mountpoint & directory selector (first 10 + Show more...)."""
    locations: list[LocationChoice] = discover_locations()
    show_all = False
    page_size = 10

    while True:
        visible = locations if show_all else locations[:page_size]
        items: list[MenuItem] = [
            MenuItem(key=f"loc:{idx}", label=loc.label, badge=loc.display_tag, detail=loc.detail)
            for idx, loc in enumerate(visible)
        ]
        if not show_all and len(locations) > page_size:
            extra = len(locations) - page_size
            items.append(MenuItem(key="__more__", label=f"Show more ({extra} additional mount/dir)...", badge="MORE"))
        elif show_all and len(locations) > page_size:
            items.append(MenuItem(key="__less__", label="Show first 10 only", badge="LESS"))
        items.append(MenuItem(key="__custom__", label="Enter custom path...", badge="PATH"))
        items.append(MenuItem(key="__quit__", label="Exit", badge="QUIT"))

        print("")
        choice = select_menu(
            "Select target directory or mountpoint",
            items,
            style,
            hint="↑/↓ navigate · Enter select · q exit",
        )
        if choice is None or choice.key == "__quit__":
            return None
        if choice.key == "__more__":
            show_all = True
            continue
        if choice.key == "__less__":
            show_all = False
            continue
        if choice.key == "__custom__":
            raw = prompt_path("Target directory / mountpoint path:", style)
            if not raw:
                continue
            target = Path(os.path.expanduser(raw))
        else:
            idx = int(choice.key.split(":", 1)[1])
            target = visible[idx].path

        if not target.exists():
            print(f"\n  {style.red('!')} Path not found: {style.bold(str(target))}")
            continue
        if not target.is_dir():
            print(f"\n  {style.red('!')} Target is a file, not a directory: {target}")
            continue
        if is_protected_path(target):
            print(
                f"\n  {style.bright_red('!')} Refusing protected system path: {style.bold(str(target))}\n"
                f"    Select a user folder or removable drive."
            )
            continue

        resolved = target.resolve()
        print(f"\n  {style.cyan('Target:')} {style.bold(str(resolved))}")
        if confirm("Confirm target directory?", style, default=True):
            return resolved
        print(f"  {style.dim('Selection cleared.')}")


def _print_scan_overview(index: ScanIndex, style: Style) -> str:
    profile_key, profile_label = index.detect_profile()
    cats = index.category_summary()
    top_cats = " · ".join(f"{cat} ({cnt})" for cat, cnt, _ in cats[:4]) or "none yet"
    rows: list[tuple[str, str]] = [
        ("Folder", str(index.root)),
        ("Detected type", profile_label),
        ("Contents", f"{len(index.files)} file(s) · {len(index.folders)} folder(s) · {format_bytes(index.total_size)}"),
        ("Top types", top_cats),
    ]
    seq_root = analyze_sequence(index.root, is_dir_group=False)
    if seq_root.numbered:
        rows.append(("Sequence", seq_root.status_summary()))
    if index.skipped_errors:
        elev = get_os_profile()["elevated_hint"]
        rows.append(("Skipped", f"{index.skipped_errors} unreadable (try: {elev})"))
    print(render_info_box(style, "Folder Dashboard", rows, accent="cyan"))
    return profile_key


def _prompt_go_interactive(style: Style, target: Path, dry_run: bool = False) -> int:
    """Let the user type any customizable `dysfunc go` chain right inside Manual Mode."""
    import shlex

    print(render_step_progress(style, 3, 4, "CUSTOM GO COMMAND", f"Folder: {target}"))
    print(f"  {style.dim('Examples: delete d-files x  |  delete j-files c-files sort type clean x  |  tidy x')}")
    try:
        raw = input(f"\n  {style.cyan('dysfunc go ›')} ").strip()
    except (EOFError, KeyboardInterrupt):
        return 0
    if not raw:
        print(f"  {style.dim('Cancelled.')}")
        return 0
    try:
        tokens = shlex.split(raw)
    except ValueError:
        tokens = raw.split()
    if dry_run and "preview" not in tokens and "dry" not in tokens and "p" not in tokens:
        tokens.append("preview")
    cfg = load_config()
    plan = parse_go_tokens(tokens, default_target=target, aliases=merged_go_aliases(cfg))
    ok, _info = execute_go_plan(plan, style=style)
    return 0 if ok else 1


def _prompt_sort_basis(style: Style, include_id3: bool = True) -> str | None:
    options = [
        MenuItem("mtime_asc", "Date modified — oldest first (mtime ↑)", badge="MTIME"),
        MenuItem("mtime_desc", "Date modified — newest first (mtime ↓)", badge="MTIME"),
        MenuItem("name", "Natural filename order (radix sort)", badge="NAME"),
    ]
    if include_id3:
        options.append(MenuItem("id3", "Embedded ID3v1/ID3v2 track number", badge="ID3"))
    options.append(MenuItem("size_desc", "File size — largest first", badge="SIZE"))
    picked = select_menu("Choose ordering basis for unnumbered / re-indexed items:", options, style)
    return picked.key if picked else None


def _run_phase_declutter(
    root: Path,
    index: ScanIndex,
    undo_log: UndoLog,
    style: Style,
    dry_run: bool,
) -> dict[str, int]:
    stats = {"duplicates": 0, "corrupted": 0, "junk": 0, "bytes_freed": 0}
    print(
        render_phase_header(
            style, 1, 3, "DECLUTTER",
            "Duplicate resolution, integrity verification & quarantine staging",
        )
    )

    toggles = [
        ToggleItem(
            "same_folder",
            "Same-directory duplicates (normalized stem / copy suffix)",
            checked=True,
            detail="Default: compares case-insensitively and strips '(1)'/'copy' within each directory.",
        ),
        ToggleItem(
            "cross_folder",
            "Cross-directory filename duplicates",
            checked=False,
            detail="Expands collision detection across the entire scanned tree.",
        ),
        ToggleItem(
            "content_hash",
            "SHA-256 content digest verification",
            checked=False,
            detail="Hashes size-colliding files to catch identical payloads with distinct names.",
        ),
        ToggleItem(
            "corrupted",
            "Integrity check (0-byte, dangling symlinks, magic headers)",
            checked=True,
            detail="Validates MP3, FLAC, OGG, WAV, JPG, PNG, GIF, WebP, PDF, ZIP/OOXML, MP4, JSON.",
        ),
        ToggleItem(
            "junk",
            "OS/FAT32 metadata junk (.DS_Store, Thumbs.db, ._*)",
            checked=False,
            detail="Removes residual files left by macOS/Windows file managers.",
        ),
        ToggleItem(
            "quarantine",
            "Quarantine staging (.dysfunc_trash + LIFO undo receipt)",
            checked=True,
            detail="Disable only for immediate permanent unlink().",
        ),
    ]

    picked = toggle_menu("Configure Phase 1 rules:", toggles, style, "Analyze target")
    if picked is None:
        print(f"  {style.dim('Phase 1 skipped.')}")
        return stats

    enabled = {t.key: t.checked for t in picked}
    options = DeclutterOptions(
        same_folder_duplicates=enabled["same_folder"],
        cross_folder_duplicates=enabled["cross_folder"],
        content_hash_duplicates=enabled["content_hash"],
        detect_corrupted=enabled["corrupted"],
        include_junk=enabled["junk"],
        safe_quarantine=enabled["quarantine"],
    )
    if not any([
        options.same_folder_duplicates,
        options.cross_folder_duplicates,
        options.content_hash_duplicates,
        options.detect_corrupted,
        options.include_junk,
    ]):
        print(f"  {style.dim('No rules enabled — Phase 1 skipped.')}")
        return stats

    with Spinner("Running Phase 1 analysis (duplicates & integrity)...", style=style):
        plan = analyze_declutter(index, options)

    if not plan.items:
        print(f"  {style.bright_green('✓')} Zero clutter items detected.")
        return stats

    dups = len(plan.by_category("duplicate"))
    corrupt = len(plan.by_category("corrupted"))
    junk = len(plan.by_category("junk"))
    print(
        f"  {style.bold('Findings:')} {dups} duplicate(s) · {corrupt} corrupt/broken · "
        f"{junk} junk · {style.yellow(format_bytes(plan.total_bytes))}"
    )

    rows: list[str] = []
    for item in plan.items:
        try:
            rel = str(item.entry.path.relative_to(root))
        except ValueError:
            rel = item.entry.name
        tag = style.yellow("[DUP]") if item.category == "duplicate" else (style.red("[BAD]") if item.category == "corrupted" else style.dim("[JNK]"))
        rows.append(f"{tag} {rel}  {style.dim(f'({format_bytes(item.entry.size)} · {item.reason})')}")

    pager_view("Phase 1 preview", rows, style, page_size=8)

    if dry_run:
        print(f"\n  {style.bright_yellow('[DRY-RUN]')} No filesystem modifications executed.")
        return stats

    action_desc = "quarantine into .dysfunc_trash" if options.safe_quarantine else "PERMANENTLY unlink"
    if not confirm(f"Proceed to {action_desc} {len(plan.items)} item(s)?", style, default=False):
        print(f"  {style.dim('Aborted — target untouched.')}")
        return stats

    res = apply_declutter(root, plan, safe_quarantine=options.safe_quarantine, undo_log=undo_log, dry_run=dry_run)
    stats["duplicates"] = dups
    stats["corrupted"] = corrupt
    stats["junk"] = junk
    stats["bytes_freed"] = res.bytes_freed

    verb = "Quarantined" if options.safe_quarantine else "Unlinked"
    print(f"\n  {style.bright_green('✓')} {verb} {res.quarantined or res.removed} item(s) ({format_bytes(res.bytes_freed)}).")
    for err in res.errors[:5]:
        print(f"  {style.yellow('!')} {err}")
    return stats


def _run_phase_organize(
    root: Path,
    profile_key: str,
    undo_log: UndoLog,
    style: Style,
    dry_run: bool,
) -> int:
    total_applied = 0
    print(
        render_phase_header(
            style, 2, 3, "ORGANIZE",
            "Sequence verification, zero-padding, ID3 track ordering & taxonomy",
        )
    )

    if profile_key == "audio":
        print(f"  {style.cyan('Hint:')} Audio/MP3 layout detected — pre-numbered prefixes like '001 - Mood fr.mp3' are preserved.\n")

    modes = [
        MenuItem("smart_seq", "Smart Sequence Fix (preserves '001' width, handles mixed files)", badge="SMART"),
        MenuItem("music_id3", "Audio Track Order (ID3v1/ID3v2 TRCK tags → zero-padded)", badge="ID3"),
        MenuItem("by_type", "Taxonomy Sort (Music, Photos, Videos, Docs, Archives, Code)", badge="MIME"),
        MenuItem("by_date", "Chronological Sort (YYYY/MM - Month via mtime)", badge="DATE"),
        MenuItem("alpha", "Alphabetical Buckets (A–Z / #)", badge="A-Z"),
        MenuItem("folders_only", "Numbered Directories Only (leave files untouched)", badge="DIRS"),
        MenuItem("skip", "Skip Phase 2", badge="SKIP"),
    ]

    while True:
        choice = select_menu("Select organization strategy:", modes, style)
        if choice is None or choice.key == "skip":
            print(f"  {style.dim('Phase 2 skipped.')}")
            return total_applied

        plan: OrganizePlan
        if choice.key == "smart_seq":
            # Show concise audit of root directory before asking how to handle mixed/numbered sets
            rep = analyze_sequence(root, is_dir_group=False)
            print(f"\n  {style.dim('Root sequence check:')} {rep.status_summary()}")
            seq_mode = select_menu(
                "How should existing numbering & unnumbered files be handled?",
                [
                    MenuItem("append", "Append unnumbered after existing max (preserves '001..N')", badge="SAFE"),
                    MenuItem("pad_only", "Normalize zero-pad width only (1 → 001, leave unnumbered)", badge="PAD"),
                    MenuItem("gaps_only", "Close gaps & resolve duplicate prefixes only", badge="GAPS"),
                    MenuItem("reindex", "Re-index ALL items cleanly from 001/01", badge="ALL"),
                ],
                style,
            )
            if seq_mode is None:
                continue
            sort_by = "name"
            if seq_mode.key in ("append", "reindex"):
                picked_basis = _prompt_sort_basis(style, include_id3=(profile_key == "audio"))
                if picked_basis is None:
                    continue
                sort_by = picked_basis
            depth_choice = select_menu(
                "Recursion depth:",
                [
                    MenuItem("rec", "All subdirectories (bottom-up safe)", badge="DEEP"),
                    MenuItem("top", "Target root only", badge="TOP"),
                ],
                style,
            )
            if depth_choice is None:
                continue
            plan = plan_smart_sequence(
                root,
                mode=seq_mode.key,
                sort_by=sort_by,
                recursive=(depth_choice.key == "rec"),
                include_folders=True,
                include_files=True,
            )
        elif choice.key == "music_id3":
            fmt_choice = select_menu(
                "Track naming template:",
                [
                    MenuItem("title", "001/01 - Title.mp3 (compact for hardware MP3 players)", badge="SHORT"),
                    MenuItem("artist", "001/01 - Artist - Title.mp3", badge="FULL"),
                ],
                style,
            )
            if fmt_choice is None:
                continue
            plan = plan_music_order(root, recursive=True, include_artist=(fmt_choice.key == "artist"))
        elif choice.key == "by_type":
            scope = select_menu(
                "Scope:",
                [
                    MenuItem("top", "Root-level files only (keeps album dirs intact)", badge="SAFE"),
                    MenuItem("deep", "Flatten & categorize all subdirectories", badge="DEEP"),
                ],
                style,
            )
            if scope is None:
                continue
            plan = plan_sort_by_type(root, recursive=(scope.key == "deep"))
        elif choice.key == "by_date":
            scope = select_menu(
                "Scope:",
                [
                    MenuItem("top", "Root-level files only", badge="SAFE"),
                    MenuItem("deep", "All files recursively", badge="DEEP"),
                ],
                style,
            )
            if scope is None:
                continue
            plan = plan_sort_by_date(root, recursive=(scope.key == "deep"))
        elif choice.key == "alpha":
            plan = plan_sort_alphabetical(root)
        elif choice.key == "folders_only":
            plan = plan_smart_sequence(root, mode="append", sort_by="name", recursive=True, include_folders=True, include_files=False)
        else:
            continue

        if not plan.ops:
            print(f"\n  {style.bright_green('✓')} No rename/move operations required.")
            for note in plan.notes:
                print(f"    {style.dim(note)}")
            if not confirm("Run another organize strategy?", style, default=False):
                return total_applied
            continue

        rows = []
        for op in plan.ops:
            try:
                src_rel = str(op.src.relative_to(root))
                dst_rel = str(op.dst.relative_to(root))
            except ValueError:
                src_rel, dst_rel = op.src.name, op.dst.name
            tag = style.cyan("[DIR]") if op.is_dir else style.dim("[FILE]")
            rows.append(f"{tag} {src_rel}  {style.bright_green('→')}  {dst_rel}  {style.dim(f'({op.reason})')}")

        for note in plan.notes:
            print(f"  {style.dim(note)}")
        pager_view(plan.mode_label, rows, style, page_size=8)

        if dry_run:
            print(f"\n  {style.bright_yellow('[DRY-RUN]')} Zero rename/move operations executed.")
            if not confirm("Preview another strategy?", style, default=False):
                return total_applied
            continue

        if confirm(f"Execute {len(plan.ops)} rename/move operation(s)?", style, default=True):
            res = apply_organize(plan, undo_log=undo_log, dry_run=dry_run)
            total_applied += res.applied
            print(f"\n  {style.bright_green('✓')} Applied {res.applied} operation(s).")
            for err in res.errors[:5]:
                print(f"  {style.yellow('!')} {err}")
        else:
            print(f"  {style.dim('Operation aborted.')}")

        if not confirm("Apply another Phase 2 strategy?", style, default=False):
            return total_applied


def _run_phase_aftercare(
    root: Path,
    undo_log: UndoLog,
    summary_stats: list[str],
    style: Style,
    dry_run: bool,
) -> dict[str, int]:
    stats = {"empty_dirs": 0, "polished_names": 0, "playlists": 0}
    print(
        render_phase_header(
            style, 3, 3, "AFTERCARE",
            "Pruning, FAT32 sanitization, .m3u indexing, telemetry & rollback log",
        )
    )

    toggles = [
        ToggleItem("empty_dirs", "Prune hollow/empty directories (bottom-up)", checked=True),
        ToggleItem("rename_doctor", "FAT32 / MP3-player filename sanitizer", checked=True),
        ToggleItem("playlists", "Generate relative playlist.m3u for audio folders", checked=False),
        ToggleItem("snapshot", "Display disk usage breakdown (top 8 largest)", checked=True),
        ToggleItem("report", "Write dysfunc-data/dysfunc-report.txt & .dysfunc-undo.json", checked=True),
    ]

    picked = toggle_menu("Select Phase 3 tasks:", toggles, style, "Run Aftercare")
    if picked is None:
        if undo_log.has_actions and not dry_run:
            undo_log.save()
        return stats

    enabled = {t.key: t.checked for t in picked}

    if enabled["empty_dirs"]:
        empties = find_empty_folders(root)
        if empties:
            rows = [f"{style.dim('[EMPTY]')} {d.relative_to(root)}" for d in empties]
            pager_view("Empty directories", rows, style, page_size=8)
            if not dry_run and confirm(f"Remove {len(empties)} empty directory(ies)?", style, default=True):
                cnt, _ = sweep_empty_folders(empties)
                stats["empty_dirs"] = cnt
                print(f"  {style.bright_green('✓')} Pruned {cnt} empty directory(ies).")
        else:
            print(f"\n  {style.bright_green('✓')} Zero empty directories.")

    if enabled["rename_doctor"]:
        name_ops = find_ugly_names(root)
        if name_ops:
            rows = [f"{op.src.name}  {style.bright_green('→')}  {op.dst.name}" for op in name_ops]
            pager_view("Filename sanitization preview", rows, style, page_size=8)
            if not dry_run and confirm(f"Sanitize {len(name_ops)} filename(s)?", style, default=True):
                cnt, _ = apply_rename_doctor(name_ops, undo_log=undo_log)
                stats["polished_names"] = cnt
                print(f"  {style.bright_green('✓')} Sanitized {cnt} filename(s).")
        else:
            print(f"\n  {style.bright_green('✓')} All filenames are FAT32-safe.")

    if enabled["playlists"]:
        music_folders = find_music_folders(root)
        if music_folders:
            rows = [f"{folder.name}  {style.dim(f'({len(songs)} tracks)')}" for folder, songs in music_folders]
            pager_view("Audio folders for playlist.m3u", rows, style, page_size=8)
            if not dry_run and confirm(f"Generate {len(music_folders)} playlist.m3u file(s)?", style, default=True):
                cnt, _ = generate_m3u_playlists(music_folders)
                stats["playlists"] = cnt
                print(f"  {style.bright_green('✓')} Created {cnt} playlist(s).")
        else:
            print(f"\n  {style.dim('No audio folders with 2+ tracks detected.')}")

    final_index = fast_scan(root, include_hidden=False)
    categories, biggest = build_storage_snapshot(final_index, top_n=8)

    if enabled["snapshot"]:
        print(render_section_header(style, "Storage Snapshot", f"{format_bytes(final_index.total_size)} · {len(final_index.files)} files"))
        total = max(1, final_index.total_size)
        for cat, count, size in categories:
            pct = (size / total) * 100.0
            bar_len = int(round((size / total) * 18))
            bar = style.cyan("█" * bar_len) + style.dim("░" * (18 - bar_len))
            print(f"    {cat:<10} {bar} {format_bytes(size):>9}  {style.dim(f'({count}, {pct:.0f}%)')}")
        if biggest:
            b_rows = [f"{style.yellow(format_bytes(sz).rjust(9))}  {rel}" for rel, sz in biggest]
            pager_view(f"Top {len(biggest)} largest files", b_rows, style, page_size=8)

    if stats["empty_dirs"]:
        summary_stats.append(f"Empty dirs pruned: {stats['empty_dirs']}")
    if stats["polished_names"]:
        summary_stats.append(f"Filenames sanitized: {stats['polished_names']}")
    if stats["playlists"]:
        summary_stats.append(f"Playlists generated: {stats['playlists']}")

    if undo_log.has_actions and not dry_run:
        undo_path = undo_log.save()
        if undo_path:
            print(f"\n  {style.dim('Undo manifest:')} {undo_path.name}")
    if enabled["report"] and not dry_run:
        report_path = write_summary_report(root, summary_stats, categories, biggest)
        if report_path:
            print(f"  {style.dim('Audit report:')}  {report_path.parent.name}/{report_path.name}")

    return stats


def _handle_undo(target: Path, style: Style, dry_run: bool) -> int:
    if not dry_run and not confirm(f"Undo the last DysFunction run in {target}?", style, default=False):
        print(f"  {style.dim('No worries, cancelled.')}")
        return 0
    res = rollback_last_run(target, dry_run=dry_run)
    if not res.manifest_found:
        print(f"  {style.yellow('!')} Couldn't find a .dysfunc-undo.json file in {target}.")
        return 1
    verb = "Would restore" if dry_run else "Restored"
    print(f"  {style.bright_green('✓')} {verb} {res.restored} item(s) ({res.skipped} skipped).")
    for err in res.errors[:5]:
        print(f"  {style.yellow('!')} {err}")
    print(render_goodbye(style, "All rolled back — have a wonderful day!"))
    return 0


def build_wizard_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dysfunc",
        add_help=False,
        description=f"DysFunction — {__tagline__}. Free, open-source file organizer by SimplStudios (Linux, macOS, Windows).",
    )
    parser.add_argument("-p", "--path", help="Target directory or mountpoint.")
    parser.add_argument("--dry-run", action="store_true", help="Non-destructive preview mode.")
    parser.add_argument("--undo", action="store_true", help="Rollback last run via .dysfunc-undo.json.")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI color sequences.")
    parser.add_argument("-v", "--version", action="version", version=f"DysFunction {__version__}")
    parser.add_argument("-h", "--help", action="store_true", help="Show command reference.")
    return parser


def main(argv: list[str] | None = None) -> int:
    require_supported_os()

    args_list = list(sys.argv[1:] if argv is None else argv)
    no_color = "--no-color" in args_list
    filtered_args = [a for a in args_list if a != "--no-color"]
    style = Style(enabled=False if no_color else None)

    try:
        # Subcommand dispatch: dysfunc help | ai | settings | update | jobs | rm | music | ...
        if filtered_args and filtered_args[0] in SUBCOMMANDS:
            cmd_name = filtered_args[0]
            return SUBCOMMANDS[cmd_name](filtered_args[1:], style)

        force_manual = False
        if filtered_args and filtered_args[0] in ("wizard", "manual"):
            force_manual = True
            filtered_args = filtered_args[1:]
        elif (
            filtered_args
            and not filtered_args[0].startswith("-")
            and not Path(os.path.expanduser(filtered_args[0])).exists()
        ):
            import difflib

            bad_cmd = filtered_args[0]
            valid = sorted(set(SUBCOMMANDS.keys()) | {"manual", "wizard"})
            matches = difflib.get_close_matches(bad_cmd.lower(), valid, n=1, cutoff=0.55)
            hint = f" Did you mean 'dysfunc {matches[0]}'?" if matches else ""
            sys.stderr.write(f"Unknown command '{bad_cmd}'.{hint} Run 'dysfunc help' for all commands.\n")
            return 2

        parser = build_wizard_parser()
        args = parser.parse_args(filtered_args)

        if args.help:
            from .commands import render_help
            print(render_help(style))
            return 0

        # Quiet maintenance: prune expired .dysfunc-undo.json receipts (never deletes user files)
        try:
            prune_expired_jobs()
        except OSError:
            pass

        cfg = load_config()
        print(render_welcome(style, version=__version__))
        if is_root():
            elev_msg = "Running as Administrator." if is_windows() else "Running with sudo (full access for external drives and protected folders)."
            print(f"  {style.dim(elev_msg)}")
        if args.dry_run:
            print(f"  {style.bright_yellow('Dry run:')} {style.dim('just previewing — nothing will be changed.')}")

        # Auto-check (and auto-update if enabled); exit cleanly if files were replaced on disk
        if maybe_auto_update_on_start(cfg, style):
            return 0

        if args.undo:
            target = Path(os.path.expanduser(args.path)) if args.path else Path.cwd()
            if not target.exists() or not target.is_dir():
                print(f"\n  {style.red('!')} Directory not found: {target}")
                return 1
            return _handle_undo(target.resolve(), style, dry_run=args.dry_run)

        # Let users choose Manual vs Automatic (AI) vs One-Sweep when launching bare `dysfunc`
        if not force_manual and not args.path and sys.stdin.isatty():
            print("")
            launch = select_menu(
                "How would you like to run DysFunction?",
                [
                    MenuItem("manual", "Manual Mode — dashboard, `go` chains & clean wizard", badge="MANUAL"),
                    MenuItem("ai", f"Automatic (AI) — {cfg.provider.title()} / {cfg.active_model()}", badge="AI"),
                    MenuItem("settings", "Settings — API keys, models, Tavily, perms & updates", badge="CONFIG"),
                    MenuItem("jobs", "Recent Jobs & Undo Receipts", badge="JOBS"),
                    MenuItem("update", "Check for Updates", badge="UPD"),
                    MenuItem("exit", "Exit", badge="QUIT"),
                ],
                style,
                hint="↑/↓ choose mode · Enter continue · q exit",
            )
            if launch is None or launch.key == "exit":
                print(render_goodbye(style, "Catch you later — have a wonderful day!"))
                return 0
            if launch.key == "ai":
                from .ai_agent import run_ai_session
                return run_ai_session(style)
            if launch.key == "settings":
                from .ai_agent import configure_ai_interactive
                configure_ai_interactive(cfg, style)
                print(render_goodbye(style, "Settings saved — have a wonderful day!"))
                return 0
            if launch.key == "jobs":
                return SUBCOMMANDS["jobs"]([], style)
            if launch.key == "update":
                return SUBCOMMANDS["update"]([], style)

        if args.path:
            candidate = Path(os.path.expanduser(args.path))
            if not candidate.exists() or not candidate.is_dir():
                print(f"\n  {style.red('!')} Directory not found: {candidate}")
                return 1
            if is_protected_path(candidate):
                print(f"\n  {style.bright_red('!')} Refusing protected system path: {candidate}")
                return 1
            root = candidate.resolve()
            print(f"\n  {style.cyan('Target:')} {style.bold(str(root))}")
            if not confirm("Work in this folder?", style, default=True):
                print(render_goodbye(style, "No worries, cancelled — have a wonderful day!"))
                return 0
        else:
            print(render_step_progress(style, 1, 4, "PICK A FOLDER", "Choose a folder or drive to clean up"))
            root = _choose_target(style)
            if root is None:
                print(render_goodbye(style, "Catch you later — have a wonderful day!"))
                return 0

        print(render_step_progress(style, 2, 4, "FOLDER OVERVIEW", "Quick look — nothing's been touched yet"))
        with Spinner("Taking a quick look...", style=style):
            index = fast_scan(root, include_hidden=False)
        profile_key = _print_scan_overview(index, style)

        if not index.files and not index.folders:
            print(f"\n  {style.dim('That folder is empty — nothing to do here.')}")
            print(render_goodbye(style, "All clear — have a wonderful day!"))
            return 0

        # Calm, uncluttered Manual Mode Action Hub (skip menu when non-interactive stdin)
        if sys.stdin.isatty() and not args.dry_run:
            action = select_menu(
                "Pick an action for this folder:",
                [
                    MenuItem("go_tidy", "Go: tidy — junk + dupes (SHA-256) + sort type + clean", detail="dysfunc go tidy", badge="GO"),
                    MenuItem("go_musicfix", "Go: musicfix — keep '001' + clean + playlist.m3u", detail="dysfunc go musicfix", badge="AUDIO"),
                    MenuItem("go_mediafix", "Go: mediafix — dupes + YYYY/MM date folders", detail="dysfunc go mediafix", badge="MEDIA"),
                    MenuItem("go_declutter", "Go: declutter — junk + dupes + corrupt + empty dirs", detail="dysfunc go declutter", badge="CLEAN"),
                    MenuItem("go_custom", "Type a custom `dysfunc go` command...", detail="e.g. delete d-files x", badge="CMD"),
                    MenuItem("wizard", "Custom 3-Phase Wizard (step-by-step control)", detail="Pick every rule yourself", badge="FULL"),
                    MenuItem("undo", "Undo Last Run in this folder", detail=".dysfunc-undo.json rollback", badge="UNDO"),
                    MenuItem("exit", "Back / Exit", badge="QUIT"),
                ],
                style,
            )
            if action is None or action.key == "exit":
                print(render_goodbye(style, "Catch you later — have a wonderful day!"))
                return 0
            if action.key == "go_custom":
                rc = _prompt_go_interactive(style, root, dry_run=args.dry_run)
                print(render_goodbye(style, "All done — have a wonderful day!"))
                return rc
            if action.key.startswith("go_"):
                alias_name = action.key[3:]
                tokens = [alias_name] + (["preview"] if args.dry_run else [])
                plan = parse_go_tokens(tokens, default_target=root, aliases=merged_go_aliases(cfg))
                execute_go_plan(plan, style=style)
                print(render_goodbye(style, "All done — have a wonderful day!"))
                return 0
            if action.key == "undo":
                return _handle_undo(root, style, dry_run=False)

        undo_log = UndoLog(root=root)

        print(render_step_progress(style, 3, 4, "CUSTOM WIZARD", "Declutter → Organize → Aftercare"))
        pause_step(style, "Press Enter to start Phase 1 (Declutter)...")
        declutter_stats = _run_phase_declutter(root, index, undo_log, style, dry_run=args.dry_run)

        pause_step(style, "Press Enter to continue to Phase 2 (Organize)...")
        organized_count = _run_phase_organize(root, profile_key, undo_log, style, dry_run=args.dry_run)

        summary_lines = [
            f"Duplicates handled: {declutter_stats['duplicates']}",
            f"Corrupt/broken handled: {declutter_stats['corrupted']}",
            f"OS junk handled: {declutter_stats['junk']}",
            f"Bytes reclaimed: {format_bytes(declutter_stats['bytes_freed'])}",
            f"Rename/move ops applied: {organized_count}",
        ]

        pause_step(style, "Press Enter to continue to Phase 3 (Aftercare)...")
        _run_phase_aftercare(root, undo_log, summary_lines, style, dry_run=args.dry_run)

        prog = _invoked_prog()
        clutter_total = declutter_stats["duplicates"] + declutter_stats["corrupted"] + declutter_stats["junk"]
        print(render_step_progress(style, 4, 4, "ALL DONE", "Every change was logged safely"))
        sum_rows: list[tuple[str, str]] = [
            ("Clutter handled", f"{clutter_total} item(s) ({format_bytes(declutter_stats['bytes_freed'])})"),
            ("Rename/move ops", f"{organized_count}"),
        ]
        if undo_log.has_actions and not args.dry_run:
            sum_rows.append(("Undo command", f'{prog} undo "{root}"'))
        sum_rows.append(("More commands", f"{prog} help"))
        print(render_info_box(style, "Session Summary", sum_rows, accent="bright_green"))

        print(render_goodbye(style, "All done — have a wonderful day!"))
        return 0

    except KeyboardInterrupt:
        print(f"\n\n  {style.yellow('Stopped:')} Cancelled right away — no half-finished changes left behind.")
        print(render_goodbye(style, "Catch you later — have a wonderful day!"))
        return 130
