"""Main interactive CLI orchestration for DysFunc."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from . import __tagline__, __version__
from .ascii_art import Style, render_goodbye, render_phase_header, render_welcome
from .declutter import DeclutterOptions, analyze_declutter, apply_declutter
from .drives import LocationChoice, discover_locations
from .organizer import (
    OrganizePlan,
    apply_organize,
    plan_music_order,
    plan_number_fix,
    plan_sort_alphabetical,
    plan_sort_by_date,
    plan_sort_by_type,
)
from .platform_check import is_protected_path, is_root, require_linux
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
from .ui import MenuItem, ToggleItem, confirm, prompt_path, select_menu, toggle_menu
from .undo import UndoLog, rollback_last_run
from .utils import format_bytes


def _choose_target(style: Style) -> Path | None:
    """
    Let the user pick a folder or external drive (USB, SD, MP3 player, phone).
    Shows the first 10 locations, with a 'Show more...' toggle for the rest.
    """
    locations: list[LocationChoice] = discover_locations()
    show_all = False
    page_size = 10

    while True:
        visible = locations if show_all else locations[:page_size]
        items: list[MenuItem] = []
        for idx, loc in enumerate(visible):
            items.append(
                MenuItem(
                    key=f"loc:{idx}",
                    label=loc.label,
                    badge=loc.display_tag,
                    detail=loc.detail,
                )
            )
        if not show_all and len(locations) > page_size:
            extra = len(locations) - page_size
            items.append(
                MenuItem(
                    key="__more__",
                    label=f"Show more ({extra} more found)...",
                    badge="MORE",
                )
            )
        elif show_all and len(locations) > page_size:
            items.append(
                MenuItem(
                    key="__less__",
                    label="Show first 10 only",
                    badge="LESS",
                )
            )
        items.append(
            MenuItem(
                key="__custom__",
                label="Type or paste a custom path...",
                badge="PATH",
            )
        )
        items.append(
            MenuItem(
                key="__quit__",
                label="Exit DysFunc",
                badge="QUIT",
            )
        )

        print("")
        choice = select_menu(
            "Where should we clean up today?",
            items,
            style,
            hint="↑/↓ pick a drive or folder · Enter select · q quit",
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
            raw = prompt_path("Paste or type the folder/drive path:", style)
            if not raw:
                continue
            target = Path(os.path.expanduser(raw))
        else:
            idx = int(choice.key.split(":", 1)[1])
            target = visible[idx].path

        if not target.exists():
            print(f"\n  {style.red('!')} Hmm, I can't find {style.bold(str(target))}. Double-check the path or plug the drive in.")
            continue
        if not target.is_dir():
            print(f"\n  {style.red('!')} That looks like a single file, not a folder. Pick a folder or drive instead.")
            continue
        if is_protected_path(target):
            print(
                f"\n  {style.bright_red('!')} Whoa there! {style.bold(str(target))} is a critical Linux system folder.\n"
                f"    I refuse to mess with system files—let's keep your computer happy and pick a user folder or drive."
            )
            continue

        try:
            resolved = target.resolve()
        except OSError:
            resolved = target

        print(f"\n  {style.cyan('Selected:')} {style.bold(str(resolved))}")
        if confirm("Are you sure you want to work on this folder/drive?", style, default=True):
            return resolved
        print(f"  {style.dim('No problem! Pick another one.')}")


def _print_scan_overview(index: ScanIndex, style: Style) -> None:
    print(f"\n  {style.bright_green('✓')} Quick scan complete! {style.bold(index.summary_line())}")
    if index.skipped_errors:
        print(
            f"  {style.dim(f'(Skipped {index.skipped_errors} locked/unreadable spots — running with sudo can see them if needed.)')}"
        )

    # Top folder preview (just names, clean & fast!)
    top_folders = [f.name for f in index.folders if f.depth == 1]
    if top_folders:
        preview = ", ".join(top_folders[:8])
        more = f" (+{len(top_folders) - 8} more)" if len(top_folders) > 8 else ""
        print(f"  {style.dim('Top folders:')} {preview}{more}")

    cats = index.category_summary()
    if cats:
        chips = [f"{cat}: {cnt}" for cat, cnt, _ in cats[:6]]
        print(f"  {style.dim('What I spotted:')} " + " · ".join(chips))


def _print_declutter_preview(plan, root: Path, style: Style, limit: int = 18) -> None:
    dups = plan.by_category("duplicate")
    corrupt = plan.by_category("corrupted")
    junk = plan.by_category("junk")

    print(
        f"\n  Found {style.bold(str(len(plan.items)))} item(s) to declutter "
        f"({style.yellow(format_bytes(plan.total_bytes))}):"
    )
    print(
        f"    • Duplicates: {style.bold(str(len(dups)))}   "
        f"• Corrupted/broken: {style.bold(str(len(corrupt)))}   "
        f"• OS junk: {style.bold(str(len(junk)))}"
    )
    print("")
    for item in plan.items[:limit]:
        try:
            rel = str(item.entry.path.relative_to(root))
        except ValueError:
            rel = item.entry.name
        if item.category == "duplicate":
            tag = style.yellow("[DUP]")
        elif item.category == "corrupted":
            tag = style.red("[BAD]")
        else:
            tag = style.dim("[JNK]")
        size_str = format_bytes(item.entry.size)
        print(f"    {tag} {rel} {style.dim(f'({size_str} — {item.reason})')}")
    if len(plan.items) > limit:
        print(f"    {style.dim(f'...and {len(plan.items) - limit} more item(s).')}")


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
            style,
            1,
            "DECLUTTER",
            "Hunt down duplicates & corrupted files before organizing",
        )
    )

    toggles = [
        ToggleItem(
            "same_folder",
            "Same-folder duplicates (name / copy variants)",
            checked=True,
            detail="Default: flags duplicates only when they share a name inside the same folder.",
        ),
        ToggleItem(
            "cross_folder",
            "Also catch same-name duplicates across folders",
            checked=False,
            detail="Careful: turns off folder-only boundary and checks the whole drive.",
        ),
        ToggleItem(
            "content_hash",
            "Deep SHA-256 content match (slower on huge drives)",
            checked=False,
            detail="Catches identical files even if they have totally different names.",
        ),
        ToggleItem(
            "corrupted",
            "Detect corrupted & broken files",
            checked=True,
            detail="Flags 0-byte files, broken symlinks, and damaged audio/image/PDF/ZIP/JSON headers.",
        ),
        ToggleItem(
            "junk",
            "Include OS/temp junk (.DS_Store, Thumbs.db, ._*)",
            checked=False,
            detail="Handy after moving drives between macOS, Windows, and Linux.",
        ),
        ToggleItem(
            "quarantine",
            "Safe Quarantine (.dysfunc_trash instead of hard delete)",
            checked=True,
            detail="Turn OFF only if you want files permanently deleted right away.",
        ),
    ]

    picked = toggle_menu("Phase 1 DysFunctionalities — pick your cleanup rules:", toggles, style, "Scan for clutter")
    if picked is None:
        print(f"  {style.dim('Skipping Phase 1 — moving right along!')}")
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
        print(f"  {style.dim('Nothing toggled on — skipping Phase 1!')}")
        return stats

    print(f"\n  {style.cyan('Checking folders for clutter...')}")
    plan = analyze_declutter(index, options)

    if not plan.items:
        print(f"  {style.bright_green('✓')} Surprisingly spotless! No duplicates or corrupted files caught.")
        return stats

    _print_declutter_preview(plan, root, style)

    if dry_run:
        print(f"\n  {style.yellow('[DRY RUN]')} Nothing was actually deleted or moved.")
        return stats

    action_word = "move these to .dysfunc_trash (safe quarantine)" if options.safe_quarantine else "PERMANENTLY delete these"
    if not confirm(f"Are you sure you want to {action_word}?", style, default=False):
        print(f"  {style.dim('Got it — left everything untouched!')}")
        return stats

    res = apply_declutter(root, plan, safe_quarantine=options.safe_quarantine, undo_log=undo_log, dry_run=dry_run)
    for item in plan.items:
        if item.category == "duplicate":
            stats["duplicates"] += 1
        elif item.category == "corrupted":
            stats["corrupted"] += 1
        else:
            stats["junk"] += 1
    stats["bytes_freed"] = res.bytes_freed

    if options.safe_quarantine:
        print(
            f"\n  {style.bright_green('✓')} Quarantined {style.bold(str(res.quarantined))} file(s) "
            f"({format_bytes(res.bytes_freed)}) into {style.dim('.dysfunc_trash')}!"
        )
    else:
        print(
            f"\n  {style.bright_green('✓')} Removed {style.bold(str(res.removed))} file(s) "
            f"and freed {style.bold(format_bytes(res.bytes_freed))}!"
        )
    for err in res.errors[:5]:
        print(f"  {style.yellow('!')} {err}")
    return stats


def _print_organize_preview(plan: OrganizePlan, root: Path, style: Style, limit: int = 18) -> None:
    print(f"\n  {style.bold(plan.mode_label)} — {len(plan.ops)} change(s) ready:")
    for note in plan.notes:
        print(f"  {style.dim(note)}")
    print("")
    for op in plan.ops[:limit]:
        try:
            src_rel = str(op.src.relative_to(root))
            dst_rel = str(op.dst.relative_to(root))
        except ValueError:
            src_rel = op.src.name
            dst_rel = op.dst.name
        tag = style.cyan("[DIR] ") if op.is_dir else style.dim("[FILE]")
        print(f"    {tag} {src_rel}  {style.bright_green('→')}  {dst_rel}")
    if len(plan.ops) > limit:
        print(f"    {style.dim(f'...and {len(plan.ops) - limit} more change(s).')}")


def _run_phase_organize(
    root: Path,
    undo_log: UndoLog,
    style: Style,
    dry_run: bool,
) -> int:
    total_applied = 0
    print(
        render_phase_header(
            style,
            2,
            "ORGANIZE",
            "Fix jumbled numbers, song orders, and messy folders",
        )
    )

    modes = [
        MenuItem(
            "number_fix",
            "Fix Number Order (1, 10, 2 → 01, 02, 10)",
            badge="SMART",
            detail="Fixes numbered folders & files so drives sort cleanly",
        ),
        MenuItem(
            "music_order",
            "Fix Song Order (Track Numbers / ID3 Tags)",
            badge="AUDIO",
            detail="Turns alphabetical song chaos back into album order",
        ),
        MenuItem(
            "by_type",
            "Sort Files into Type Folders (Music, Photos, Docs...)",
            badge="SORT",
            detail="Great for Downloads folders & mixed USB drives",
        ),
        MenuItem(
            "by_date",
            "Sort Files by Date (Year / Month)",
            badge="DATE",
            detail="Groups photos, backups, or docs chronologically",
        ),
        MenuItem(
            "alpha",
            "Sort Top-Level Files Alphabetically (A–Z / #)",
            badge="A-Z",
            detail="Buckets huge flat folders by starting letter",
        ),
        MenuItem(
            "folders_only",
            "Fix Numbered Folders Only (leave files alone)",
            badge="DIRS",
            detail="Zero-pads numbered folder names without touching files",
        ),
        MenuItem(
            "skip",
            "Skip Phase 2 (I'm happy with the current layout)",
            badge="SKIP",
        ),
    ]

    while True:
        choice = select_menu(
            "How would you like to organize your folders and files?",
            modes,
            style,
            hint="↑/↓ pick a DysFunctionality · Enter preview · q skip",
        )
        if choice is None or choice.key == "skip":
            print(f"  {style.dim('All good — skipping Phase 2!')}")
            return total_applied

        recursive = True
        plan: OrganizePlan

        if choice.key == "number_fix":
            scope_choice = select_menu(
                "How deep should we fix numbering?",
                [
                    MenuItem("both_rec", "Every folder & file (deep scan)", badge="ALL"),
                    MenuItem("top_only", "Top-level folder only", badge="TOP"),
                    MenuItem("seq_all", "Renumber unnumbered items sequentially too (01, 02...)", badge="SEQ"),
                ],
                style,
            )
            if scope_choice is None:
                continue
            plan = plan_number_fix(
                root,
                include_folders=True,
                include_files=True,
                recursive=(scope_choice.key != "top_only"),
                renumber_sequentially=(scope_choice.key == "seq_all"),
            )
        elif choice.key == "music_order":
            fmt_choice = select_menu(
                "How should your songs be named?",
                [
                    MenuItem("title", "01 - Title.mp3 (clean & short for MP3 players)", badge="SIMPLE"),
                    MenuItem("artist", "01 - Artist - Title.mp3 (when artist tags exist)", badge="FULL"),
                ],
                style,
            )
            if fmt_choice is None:
                continue
            plan = plan_music_order(
                root,
                recursive=True,
                include_artist=(fmt_choice.key == "artist"),
            )
        elif choice.key == "by_type":
            scope = select_menu(
                "Sort only loose top-level files, or gather from subfolders too?",
                [
                    MenuItem("top", "Top-level loose files only (keeps existing albums safe!)", badge="SAFE"),
                    MenuItem("deep", "Flatten & sort files from all subfolders", badge="DEEP"),
                ],
                style,
            )
            if scope is None:
                continue
            plan = plan_sort_by_type(root, recursive=(scope.key == "deep"))
        elif choice.key == "by_date":
            scope = select_menu(
                "Sort only loose top-level files, or all subfolders?",
                [
                    MenuItem("top", "Top-level loose files only", badge="SAFE"),
                    MenuItem("deep", "All files including subfolders", badge="DEEP"),
                ],
                style,
            )
            if scope is None:
                continue
            plan = plan_sort_by_date(root, recursive=(scope.key == "deep"))
        elif choice.key == "alpha":
            plan = plan_sort_alphabetical(root)
        elif choice.key == "folders_only":
            plan = plan_number_fix(root, include_folders=True, include_files=False, recursive=True)
        else:
            continue

        _ = recursive
        if not plan.ops:
            print(f"\n  {style.bright_green('✓')} Everything already looks neatly ordered for that mode!")
            for note in plan.notes:
                print(f"    {style.dim(note)}")
            if not confirm("Want to try another organize mode?", style, default=False):
                return total_applied
            continue

        _print_organize_preview(plan, root, style)

        if dry_run:
            print(f"\n  {style.yellow('[DRY RUN]')} Nothing was actually renamed or moved.")
            if not confirm("Want to preview another organize mode?", style, default=False):
                return total_applied
            continue

        if confirm(f"Are you sure you want to apply these {len(plan.ops)} rename/move changes?", style, default=True):
            res = apply_organize(plan, undo_log=undo_log, dry_run=dry_run)
            total_applied += res.applied
            print(f"\n  {style.bright_green('✓')} Organized {style.bold(str(res.applied))} item(s) cleanly!")
            for err in res.errors[:5]:
                print(f"  {style.yellow('!')} {err}")
        else:
            print(f"  {style.dim('No changes made for that mode.')}")

        if not confirm("Want to run another organize DysFunctionality?", style, default=False):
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
            style,
            3,
            "AFTERCARE",
            "Finishing touches that actually make life easier",
        )
    )

    toggles = [
        ToggleItem(
            "empty_dirs",
            "Sweep leftover empty folders",
            checked=True,
            detail="Clears hollow directories left behind after decluttering/sorting.",
        ),
        ToggleItem(
            "rename_doctor",
            "MP3 / FAT32 Rename Doctor",
            checked=True,
            detail="Fixes %20, double spaces, .mp3.mp3, and USB/MP3-player-unsafe symbols.",
        ),
        ToggleItem(
            "playlists",
            "Generate .m3u playlists for music folders",
            checked=False,
            detail="Creates a ready-to-play playlist.m3u matching your fresh track order.",
        ),
        ToggleItem(
            "snapshot",
            "Show Storage Snapshot & Top 10 Biggest Files",
            checked=True,
            detail="Quickly see what's hogging space on your drive.",
        ),
        ToggleItem(
            "report",
            "Save summary report (dysfunc-report.txt) & Undo Receipt",
            checked=True,
            detail="Lets you review changes later or run `dysfunc --undo` to roll back.",
        ),
    ]

    picked = toggle_menu("Phase 3 DysFunctionalities — choose your finishing touches:", toggles, style, "Run Aftercare")
    if picked is None:
        print(f"  {style.dim('Skipping Phase 3 — wrapping up!')}")
        # Still persist undo log if earlier phases moved/quarantined files
        if undo_log.has_actions and not dry_run:
            undo_log.save()
        return stats

    enabled = {t.key: t.checked for t in picked}

    # 1. Empty folder sweeper
    if enabled["empty_dirs"]:
        empties = find_empty_folders(root)
        if empties:
            print(f"\n  Found {style.bold(str(len(empties)))} empty folder(s):")
            for d in empties[:10]:
                try:
                    rel = str(d.relative_to(root))
                except ValueError:
                    rel = d.name
                print(f"    {style.dim('[EMPTY]')} {rel}")
            if len(empties) > 10:
                print(f"    {style.dim(f'...and {len(empties) - 10} more.')}")
            if dry_run:
                print(f"  {style.yellow('[DRY RUN]')} Would remove {len(empties)} empty folder(s).")
            elif confirm("Remove these empty folders?", style, default=True):
                count, errs = sweep_empty_folders(empties, dry_run=dry_run)
                stats["empty_dirs"] = count
                print(f"  {style.bright_green('✓')} Swept away {count} empty folder(s).")
                for err in errs[:3]:
                    print(f"  {style.yellow('!')} {err}")
        else:
            print(f"\n  {style.bright_green('✓')} No empty folders hanging around.")

    # 2. MP3 / FAT32 Rename Doctor
    if enabled["rename_doctor"]:
        name_ops = find_ugly_names(root)
        if name_ops:
            print(f"\n  Rename Doctor spotted {style.bold(str(len(name_ops)))} ugly or device-unfriendly name(s):")
            for op in name_ops[:12]:
                print(f"    {op.src.name}  {style.bright_green('→')}  {op.dst.name}")
            if len(name_ops) > 12:
                print(f"    {style.dim(f'...and {len(name_ops) - 12} more.')}")
            if dry_run:
                print(f"  {style.yellow('[DRY RUN]')} Would polish {len(name_ops)} name(s).")
            elif confirm("Polish these filenames so they play nicely everywhere?", style, default=True):
                count, errs = apply_rename_doctor(name_ops, undo_log=undo_log, dry_run=dry_run)
                stats["polished_names"] = count
                print(f"  {style.bright_green('✓')} Polished {count} name(s).")
                for err in errs[:3]:
                    print(f"  {style.yellow('!')} {err}")
        else:
            print(f"\n  {style.bright_green('✓')} Every filename already looks clean & FAT32-friendly!")

    # 3. Music playlist generator (.m3u)
    if enabled["playlists"]:
        music_folders = find_music_folders(root)
        if music_folders:
            print(f"\n  Found {style.bold(str(len(music_folders)))} music folder(s) ready for a playlist.m3u:")
            for folder, songs in music_folders[:8]:
                print(f"    • {folder.name} ({len(songs)} tracks)")
            if dry_run:
                print(f"  {style.yellow('[DRY RUN]')} Would write {len(music_folders)} playlist.m3u file(s).")
            elif confirm("Create playlist.m3u inside those music folders?", style, default=True):
                count, errs = generate_m3u_playlists(music_folders, dry_run=dry_run)
                stats["playlists"] = count
                print(f"  {style.bright_green('✓')} Created {count} playlist(s).")
                for err in errs[:3]:
                    print(f"  {style.yellow('!')} {err}")
        else:
            print(f"\n  {style.dim('No folders with 2+ songs found, so skipped playlist generation.')}")

    # Refresh snapshot after changes
    final_index = fast_scan(root, include_hidden=False)
    categories, biggest = build_storage_snapshot(final_index, top_n=10)

    # 4. Storage snapshot
    if enabled["snapshot"]:
        print(f"\n  {style.bold('Storage Snapshot')} ({format_bytes(final_index.total_size)} across {len(final_index.files)} files)")
        total = max(1, final_index.total_size)
        for cat, count, size in categories:
            pct = (size / total) * 100.0
            bar_len = int(round((size / total) * 20))
            bar = style.cyan("█" * bar_len) + style.dim("░" * (20 - bar_len))
            print(f"    {cat:<10} {bar} {format_bytes(size):>9}  {style.dim(f'({count} files, {pct:.0f}%)')}")
        if biggest:
            print(f"\n  {style.bold('Biggest Files:')}")
            for rel, size in biggest[:10]:
                print(f"    {style.yellow(format_bytes(size).rjust(9))}  {rel}")

    # 5. Undo Receipt & Summary Report
    if stats["empty_dirs"]:
        summary_stats.append(f"Empty folders swept: {stats['empty_dirs']}")
    if stats["polished_names"]:
        summary_stats.append(f"Filenames polished: {stats['polished_names']}")
    if stats["playlists"]:
        summary_stats.append(f"Playlists created: {stats['playlists']}")

    if undo_log.has_actions and not dry_run:
        undo_path = undo_log.save()
        if undo_path:
            print(f"\n  {style.dim('Undo receipt saved:')} {undo_path.name}")

    if enabled["report"] and not dry_run:
        report_path = write_summary_report(root, summary_stats, categories, biggest, dry_run=dry_run)
        if report_path:
            print(f"  {style.dim('Cleanup report saved:')} {report_path.name}")

    return stats


def _handle_undo(target: Path, style: Style, dry_run: bool) -> int:
    print(f"\n  Looking for an undo receipt in {style.bold(str(target))}...")
    if not dry_run and not confirm("Restore files from the last DysFunc run here?", style, default=False):
        print(f"  {style.dim('Cancelled — nothing was restored.')}")
        return 0
    res = rollback_last_run(target, dry_run=dry_run)
    if not res.manifest_found:
        print(f"  {style.yellow('!')} No .dysfunc-undo.json found in that folder, so there's nothing to undo.")
        return 1
    verb = "Would restore" if dry_run else "Restored"
    print(f"  {style.bright_green('✓')} {verb} {res.restored} item(s) ({res.skipped} skipped).")
    for err in res.errors[:5]:
        print(f"  {style.yellow('!')} {err}")
    print(render_goodbye(style, "All rolled back. Have a wonderful day!"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dysfunc",
        description=f"DysFunc — {__tagline__}. Lightweight Linux terminal file organizer.",
    )
    parser.add_argument("-p", "--path", help="Jump straight to a specific folder or drive path.")
    parser.add_argument("--dry-run", action="store_true", help="Preview everything without changing a single file.")
    parser.add_argument("--undo", action="store_true", help="Undo the last DysFunc run inside --path (or current folder).")
    parser.add_argument("--no-color", action="store_true", help="Disable terminal colors.")
    parser.add_argument("-v", "--version", action="version", version=f"DysFunc {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    # Enforce Linux-only right away!
    require_linux()

    parser = build_parser()
    args = parser.parse_args(argv)
    style = Style(enabled=False if args.no_color else None)

    try:
        print(render_welcome(style))
        if is_root():
            print(f"  {style.dim('Running with sudo — external drives & locked folders are unlocked. Be safe!')}")
        if args.dry_run:
            print(f"  {style.bright_yellow('DRY-RUN MODE:')} {style.dim('Just looking around, zero changes will be written.')}")

        # Quick --undo flow
        if args.undo:
            target = Path(os.path.expanduser(args.path)) if args.path else Path.cwd()
            if not target.exists() or not target.is_dir():
                print(f"\n  {style.red('!')} That folder doesn't exist: {target}")
                return 1
            return _handle_undo(target.resolve(), style, dry_run=args.dry_run)

        # Step 0: Locate folder/drive
        if args.path:
            candidate = Path(os.path.expanduser(args.path))
            if not candidate.exists() or not candidate.is_dir():
                print(f"\n  {style.red('!')} I couldn't find that folder/drive: {candidate}")
                return 1
            if is_protected_path(candidate):
                print(f"\n  {style.bright_red('!')} {candidate} is a critical Linux system folder. Refusing to touch it!")
                return 1
            root = candidate.resolve()
            print(f"\n  {style.cyan('Selected:')} {style.bold(str(root))}")
            if not confirm("Are you sure you want to work on this folder/drive?", style, default=True):
                print(render_goodbye(style, "No worries at all — have a wonderful day!"))
                return 0
        else:
            root = _choose_target(style)
            if root is None:
                print(render_goodbye(style, "Caught you next time — have a wonderful day!"))
                return 0

        # Step 0.5: Fast shallow scan (names & metadata only — no lag!)
        print(f"\n  {style.cyan('Scanning folder & file names...')}")
        index = fast_scan(root, include_hidden=False)
        _print_scan_overview(index, style)

        if not index.files and not index.folders:
            print(f"\n  {style.dim('This folder is completely empty already!')}")
            print(render_goodbye(style, "Nothing to clean up — have a wonderful day!"))
            return 0

        undo_log = UndoLog(root=root)

        # Phase 1: Declutter
        declutter_stats = _run_phase_declutter(root, index, undo_log, style, dry_run=args.dry_run)

        # Phase 2: Organize
        organized_count = _run_phase_organize(root, undo_log, style, dry_run=args.dry_run)

        # Build summary lines for Phase 3 report & finale
        summary_lines: list[str] = [
            f"Duplicates handled: {declutter_stats['duplicates']}",
            f"Corrupted files handled: {declutter_stats['corrupted']}",
            f"OS junk handled: {declutter_stats['junk']}",
            f"Space reclaimed: {format_bytes(declutter_stats['bytes_freed'])}",
            f"Items organized/renamed: {organized_count}",
        ]

        # Phase 3: Aftercare
        _run_phase_aftercare(root, undo_log, summary_lines, style, dry_run=args.dry_run)

        # Grand finale!
        print(f"\n  {style.dim('─' * 44)}")
        print(f"  {style.bold('All wrapped up!')}")
        print(f"    • Clutter handled: {declutter_stats['duplicates'] + declutter_stats['corrupted'] + declutter_stats['junk']} ({format_bytes(declutter_stats['bytes_freed'])})")
        print(f"    • Items organized: {organized_count}")
        if undo_log.has_actions and not args.dry_run:
            if shutil.which("dysfunc"):
                prog = "dysfunc"
            elif sys.argv[0].endswith("__main__.py"):
                prog = "python3 -m dysfunc_cli"
            else:
                prog = sys.argv[0]
            undo_cmd = f'{prog} --undo --path "{root}"'
            print(f"    • Change your mind? Run: {style.cyan(undo_cmd)}")

        print(render_goodbye(style, "We're all done — have a wonderful day!"))
        return 0

    except KeyboardInterrupt:
        print(f"\n\n  {style.yellow('Heads up:')} Stopped safely — nothing else was touched.")
        print(render_goodbye(style, "Catch you later, and have a wonderful day!"))
        return 130
