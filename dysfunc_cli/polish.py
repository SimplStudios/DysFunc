"""Phase 3: Aftercare — Empty Folder Sweeper, MP3/FAT32 Rename Doctor, Playlists, Storage Snapshot & Report."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .scanner import DATA_DIRNAME, INTERNAL_NAMES, SKIP_DIR_NAMES, ScanIndex, fast_scan
from .undo import UndoLog
from .utils import (
    AUDIO_EXTENSIONS,
    format_bytes,
    make_unique_path,
    natural_sort_key,
    sanitize_filename,
)


REPORT_FILENAME = "dysfunc-report.txt"


def get_data_dir(root: Path) -> Path:
    """Return the dedicated `dysfunc-data/` directory inside `root` for reports & exports."""
    return root / DATA_DIRNAME


@dataclass
class RenameDoctorOp:
    src: Path
    dst: Path
    is_dir: bool


@dataclass
class AftercareResult:
    empty_dirs_removed: int = 0
    names_polished: int = 0
    playlists_created: int = 0
    report_path: Path | None = None
    undo_path: Path | None = None
    errors: list[str] = field(default_factory=list)


def find_empty_folders(root: Path) -> list[Path]:
    """Find all empty folders inside `root`, deepest-first. Never includes `root` itself."""
    empties: list[Path] = []
    # Track simulated removals so nested empty chains (a/b/c) are all caught cleanly!
    removed_sim: set[Path] = set()
    all_dirs: list[Path] = []

    stack: list[Path] = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if entry.name in INTERNAL_NAMES or entry.name in SKIP_DIR_NAMES:
                        continue
                    try:
                        if not entry.is_symlink() and entry.is_dir(follow_symlinks=False):
                            p = Path(entry.path)
                            all_dirs.append(p)
                            stack.append(p)
                    except OSError:
                        continue
        except OSError:
            continue

    all_dirs.sort(key=lambda p: len(p.parts), reverse=True)
    for d in all_dirs:
        try:
            with os.scandir(d) as it:
                children = [Path(e.path) for e in it]
        except OSError:
            continue
        remaining = [c for c in children if c not in removed_sim]
        if not remaining:
            empties.append(d)
            removed_sim.add(d)

    return empties


def sweep_empty_folders(empties: list[Path], dry_run: bool = False) -> tuple[int, list[str]]:
    """Remove empty folders safely (deepest-first)."""
    removed = 0
    errors: list[str] = []
    for d in empties:
        if dry_run:
            removed += 1
            continue
        try:
            d.rmdir()
            removed += 1
        except OSError as exc:
            errors.append(f"Couldn't remove empty folder '{d.name}': {exc.strerror or exc}")
    return removed, errors


def find_ugly_names(root: Path) -> list[RenameDoctorOp]:
    """
    Find files and folders with ugly or FAT32/MP3-player-unfriendly names:
    e.g. `%20`, double spaces, `<>:"/\\|?*`, double extensions `.mp3.mp3`, trailing spaces/dots.
    Ordered deepest-first so folder renames never break nested paths.
    """
    ops: list[RenameDoctorOp] = []
    reserved: set[Path] = set()
    index = fast_scan(root, include_hidden=False)

    # Files first, then folders deepest-first
    for f in sorted(index.files, key=lambda x: len(x.path.parts), reverse=True):
        if f.is_symlink:
            continue
        clean = sanitize_filename(f.name, is_dir=False)
        if clean != f.name:
            dst = make_unique_path(f.parent / clean, reserved)
            reserved.add(dst)
            ops.append(RenameDoctorOp(src=f.path, dst=dst, is_dir=False))

    for d in sorted(index.folders, key=lambda x: len(x.path.parts), reverse=True):
        clean = sanitize_filename(d.name, is_dir=True)
        if clean != d.name:
            dst = make_unique_path(d.path.parent / clean, reserved)
            reserved.add(dst)
            ops.append(RenameDoctorOp(src=d.path, dst=dst, is_dir=True))

    return ops


def apply_rename_doctor(
    ops: list[RenameDoctorOp],
    undo_log: UndoLog | None = None,
    dry_run: bool = False,
) -> tuple[int, list[str]]:
    count = 0
    errors: list[str] = []
    for op in ops:
        if not op.src.exists():
            continue
        if dry_run:
            count += 1
            continue
        try:
            case_only = (
                op.src.parent == op.dst.parent
                and op.src.name.casefold() == op.dst.name.casefold()
                and op.src.name != op.dst.name
            )
            if case_only:
                tmp_path = op.src.parent / f".__dysfunc_tmp_{id(op)}_{op.src.name}"
                os.rename(op.src, tmp_path)
                os.rename(tmp_path, op.dst)
                final_dst = op.dst
            else:
                final_dst = make_unique_path(op.dst) if op.dst.exists() else op.dst
                os.rename(op.src, final_dst)
            if undo_log is not None:
                undo_log.record("rename", op.src, final_dst)
            count += 1
        except OSError as exc:
            errors.append(f"Couldn't polish '{op.src.name}': {exc.strerror or exc}")
    return count, errors


def find_music_folders(root: Path) -> list[tuple[Path, list[Path]]]:
    """Find every folder containing at least 2 audio files, sorted naturally."""
    result: list[tuple[Path, list[Path]]] = []
    dirs: list[Path] = [root]
    index = fast_scan(root, include_hidden=False)
    dirs.extend(f.path for f in index.folders)

    for d in dirs:
        try:
            songs = [
                Path(e.path)
                for e in os.scandir(d)
                if not e.is_symlink() and e.is_file(follow_symlinks=False) and Path(e.name).suffix.lower() in AUDIO_EXTENSIONS
            ]
        except OSError:
            continue
        if len(songs) >= 2:
            songs.sort(key=lambda p: natural_sort_key(p.name))
            result.append((d, songs))

    return result


def generate_m3u_playlists(
    music_folders: list[tuple[Path, list[Path]]],
    dry_run: bool = False,
) -> tuple[int, list[str]]:
    """Create a portable relative `.m3u` playlist inside each music folder."""
    created = 0
    errors: list[str] = []
    for folder, songs in music_folders:
        playlist_path = folder / "playlist.m3u"
        lines = ["#EXTM3U", f"# Generated by DysFunc on {datetime.now().strftime('%Y-%m-%d %H:%M')}"]
        for song in songs:
            lines.append(song.name)
        content = "\n".join(lines) + "\n"
        if dry_run:
            created += 1
            continue
        try:
            playlist_path.write_text(content, encoding="utf-8")
            created += 1
        except OSError as exc:
            errors.append(f"Couldn't write playlist in '{folder.name}': {exc.strerror or exc}")
    return created, errors


def build_storage_snapshot(index: ScanIndex, top_n: int = 10) -> tuple[list[tuple[str, int, int]], list[tuple[str, int]]]:
    """
    Return:
    - categories: [(category, count, bytes), ...]
    - biggest_files: [(relative_path, bytes), ...] (top N)
    """
    categories = index.category_summary()
    biggest = sorted(index.files, key=lambda f: f.size, reverse=True)[:top_n]
    big_rows: list[tuple[str, int]] = []
    for item in biggest:
        if item.size <= 0:
            continue
        try:
            label = str(item.path.relative_to(index.root))
        except ValueError:
            label = item.name
        big_rows.append((label, item.size))
    return categories, big_rows


def write_summary_report(
    root: Path,
    stats_lines: list[str],
    categories: list[tuple[str, int, int]],
    biggest: list[tuple[str, int]],
    dry_run: bool = False,
) -> Path | None:
    """Save a readable `dysfunc-report.txt` receipt inside `<root>/dysfunc-data/`."""
    data_dir = get_data_dir(root)
    report_path = data_dir / REPORT_FILENAME
    if dry_run:
        return report_path
    lines = [
        "DysFunc Cleanup Report",
        "======================",
        f"Folder: {root}",
        f"Date:   {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "Summary",
        "-------",
    ]
    lines.extend(f"  - {s}" for s in stats_lines)
    if categories:
        lines.extend(["", "Space by Category", "-----------------"])
        for cat, count, size in categories:
            lines.append(f"  - {cat:<12} {count:>5} files   {format_bytes(size):>10}")
    if biggest:
        lines.extend(["", "Largest Files", "-------------"])
        for rel, size in biggest:
            lines.append(f"  - {format_bytes(size):>10}  {rel}")
    lines.extend([
        "",
        "Tip: Run `dysfunc undo` inside this folder (or pass --path) if you ever want to roll back moves/renames/quarantined items.",
        "",
        "Have a wonderful day! — DysFunction",
        "",
    ])
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        report_path.write_text("\n".join(lines), encoding="utf-8")
        return report_path
    except OSError:
        return None
