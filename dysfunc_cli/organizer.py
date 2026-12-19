"""Phase 2: Organize — fixes out-of-order numbered folders/files, music tracks, types, dates, and A-Z."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .scanner import INTERNAL_NAMES, SKIP_DIR_NAMES
from .undo import UndoLog
from .utils import (
    AUDIO_EXTENSIONS,
    categorize_extension,
    make_unique_path,
    natural_sort_key,
    parse_numeric_prefix,
    read_audio_tag,
    sanitize_filename,
    split_leading_number,
)


@dataclass
class OrganizeOp:
    src: Path
    dst: Path
    is_dir: bool
    reason: str


@dataclass
class OrganizePlan:
    ops: list[OrganizeOp] = field(default_factory=list)
    mode_label: str = ""
    notes: list[str] = field(default_factory=list)


@dataclass
class OrganizeResult:
    applied: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class NumberedItemInfo:
    path: Path
    number: int
    raw_digits: str
    remainder: str
    ext: str
    is_dir: bool


@dataclass
class SequenceReport:
    """Diagnostic breakdown of existing numeric prefixes inside one folder."""

    directory: Path
    numbered: list[NumberedItemInfo] = field(default_factory=list)
    unnumbered: list[Path] = field(default_factory=list)
    detected_width: int = 2
    max_number: int = 0
    duplicate_numbers: list[int] = field(default_factory=list)
    gaps: list[int] = field(default_factory=list)
    inconsistent_widths: bool = False
    is_audio_folder: bool = False

    @property
    def total_items(self) -> int:
        return len(self.numbered) + len(self.unnumbered)

    @property
    def is_mixed(self) -> bool:
        return bool(self.numbered) and bool(self.unnumbered)

    @property
    def is_clean(self) -> bool:
        return (
            bool(self.numbered)
            and not self.unnumbered
            and not self.duplicate_numbers
            and not self.gaps
            and not self.inconsistent_widths
        )

    def status_summary(self) -> str:
        if not self.numbered:
            return f"{len(self.unnumbered)} unnumbered item(s) — no existing numeric prefix"
        rng = f"{min(i.number for i in self.numbered):0{self.detected_width}d}–{self.max_number:0{self.detected_width}d}"
        issues: list[str] = []
        if self.is_mixed:
            issues.append(f"{len(self.unnumbered)} unnumbered alongside {len(self.numbered)} numbered")
        if self.duplicate_numbers:
            dup_s = ", ".join(f"{n:0{self.detected_width}d}" for n in self.duplicate_numbers[:4])
            issues.append(f"duplicate prefix(es): {dup_s}")
        if self.gaps:
            gap_s = ", ".join(f"{n:0{self.detected_width}d}" for n in self.gaps[:4])
            more = f" (+{len(self.gaps) - 4})" if len(self.gaps) > 4 else ""
            issues.append(f"gap(s): {gap_s}{more}")
        if self.inconsistent_widths:
            issues.append("mixed zero-pad widths")
        if not issues:
            return f"Valid sequence ({self.detected_width}-digit pad, {rng}) — no changes needed"
        return f"Pre-numbered ({self.detected_width}-digit pad, {rng}) · " + " · ".join(issues)


def _list_immediate(directory: Path, include_hidden: bool = False) -> tuple[list[Path], list[Path]]:
    """Return (dirs, files) directly inside `directory`, excluding DysFunc internals."""
    dirs: list[Path] = []
    files: list[Path] = []
    try:
        with os.scandir(directory) as it:
            for entry in it:
                name = entry.name
                if name in INTERNAL_NAMES or name in SKIP_DIR_NAMES:
                    continue
                if not include_hidden and name.startswith("."):
                    continue
                p = Path(entry.path)
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        dirs.append(p)
                    else:
                        files.append(p)
                except OSError:
                    continue
    except OSError:
        return [], []
    return dirs, files


def _collect_directories(root: Path, recursive: bool, include_hidden: bool = False) -> list[Path]:
    """Collect target directories ordered deepest-first so renames never invalidate child paths."""
    if not recursive:
        return [root]
    found: list[Path] = [root]
    stack: list[Path] = [root]
    while stack:
        current = stack.pop()
        sub_dirs, _ = _list_immediate(current, include_hidden=include_hidden)
        for sd in sub_dirs:
            found.append(sd)
            stack.append(sd)
    found.sort(key=lambda p: len(p.parts), reverse=True)
    return found


def _pad_width(count: int, max_num: int = 0, preserve_width: int = 0) -> int:
    highest = max(count, max_num)
    if highest >= 1000:
        needed = 4
    elif highest >= 100:
        needed = 3
    else:
        needed = 2
    return max(needed, preserve_width)


def _clean_track_title(stem: str) -> str:
    """Strip leading track numbers & tidy separators from a song filename stem."""
    _num, rest = split_leading_number(stem)
    cleaned = rest if rest else stem
    cleaned = re.sub(r"^[\s\-_.]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or stem


def _sort_key_for_basis(path: Path, basis: str) -> tuple:
    """Sort key honoring the user's chosen ordering basis."""
    if basis == "mtime_asc":
        try:
            mt = path.stat().st_mtime
        except OSError:
            mt = 0.0
        return (mt, natural_sort_key(path.name))
    if basis == "mtime_desc":
        try:
            mt = path.stat().st_mtime
        except OSError:
            mt = 0.0
        return (-mt, natural_sort_key(path.name))
    if basis == "size_desc":
        try:
            sz = path.stat().st_size
        except OSError:
            sz = 0
        return (-sz, natural_sort_key(path.name))
    if basis == "id3":
        tag = read_audio_tag(path)
        return (0 if tag.track is not None else 1, tag.track or 0, natural_sort_key(path.name))
    # Default: natural name order
    return (0, natural_sort_key(path.name))


def analyze_sequence(directory: Path, is_dir_group: bool = False) -> SequenceReport:
    """
    Inspect existing numeric prefixes (like '001 - Mood fr.mp3') in a directory.
    Detects pad width, gaps, duplicate prefixes, mixed widths, and mixed numbered/unnumbered sets.
    """
    sub_dirs, files = _list_immediate(directory)
    targets = sub_dirs if is_dir_group else files
    audio_count = sum(1 for f in files if f.suffix.lower() in AUDIO_EXTENSIONS)
    report = SequenceReport(
        directory=directory,
        is_audio_folder=(not is_dir_group and bool(files) and audio_count / len(files) >= 0.5),
    )

    seen_counts: dict[int, int] = {}
    widths: set[int] = set()
    for p in targets:
        if is_dir_group:
            num, raw, rest = parse_numeric_prefix(p.name)
            ext = ""
        else:
            num, raw, rest = parse_numeric_prefix(p.stem)
            ext = p.suffix
        if num is not None:
            report.numbered.append(
                NumberedItemInfo(path=p, number=num, raw_digits=raw, remainder=rest, ext=ext, is_dir=is_dir_group)
            )
            seen_counts[num] = seen_counts.get(num, 0) + 1
            widths.add(len(raw))
        else:
            report.unnumbered.append(p)

    if report.numbered:
        report.numbered.sort(key=lambda i: (i.number, natural_sort_key(i.path.name)))
        report.max_number = max(i.number for i in report.numbered)
        # Preserve the largest zero-padded width (e.g. 001 -> width 3!)
        zero_padded_widths = [len(i.raw_digits) for i in report.numbered if len(i.raw_digits) >= 2 and i.raw_digits.startswith("0")]
        existing_pref = max(zero_padded_widths) if zero_padded_widths else max(widths)
        report.detected_width = _pad_width(report.total_items, report.max_number, preserve_width=existing_pref)
        report.duplicate_numbers = sorted(n for n, c in seen_counts.items() if c > 1)
        nums_set = set(seen_counts.keys())
        min_num = 1 if min(nums_set) == 1 else min(nums_set)
        report.gaps = [n for n in range(min_num, report.max_number + 1) if n not in nums_set]
        # Only flag inconsistent width if items actually differ in digit length below max_number's width
        effective_widths = {len(i.raw_digits) for i in report.numbered}
        report.inconsistent_widths = len(effective_widths) > 1

    return report


def plan_smart_sequence(
    root: Path,
    mode: str = "append",
    sort_by: str = "mtime_asc",
    recursive: bool = True,
    include_folders: bool = False,
    include_files: bool = True,
) -> OrganizePlan:
    """
    Smart sequence organizer that respects pre-existing numbering like '001 - Mood fr.mp3'.
    Modes:
      - 'append'    : Preserve existing numbers (and pad width!), append unnumbered items after max_num using `sort_by`.
      - 'pad_only'  : Normalize pad widths only without renumbering or touching unnumbered files.
      - 'gaps_only' : Close gaps & resolve duplicate prefixes among pre-numbered items only.
      - 'reindex'   : Renumber every item cleanly (preserving existing 001+ pad width) ordered by `sort_by`.
    `sort_by`: 'mtime_asc' | 'mtime_desc' | 'name' | 'id3' | 'size_desc'
    """
    basis_labels = {
        "mtime_asc": "date modified (oldest first)",
        "mtime_desc": "date modified (newest first)",
        "name": "natural name",
        "id3": "ID3 track tag",
        "size_desc": "size (largest first)",
    }
    mode_labels = {
        "append": f"Append Unnumbered After Existing ({basis_labels.get(sort_by, sort_by)})",
        "pad_only": "Normalize Zero-Pad Width Only",
        "gaps_only": "Repair Gaps & Duplicate Prefixes Only",
        "reindex": f"Full Re-Index ({basis_labels.get(sort_by, sort_by)})",
    }
    plan = OrganizePlan(mode_label=mode_labels.get(mode, "Smart Sequence Fix"))
    dirs_to_visit = _collect_directories(root, recursive=recursive)
    reserved: set[Path] = set()
    clean_skipped = 0

    for d in dirs_to_visit:
        for is_dir_group in (True, False):
            if is_dir_group and not include_folders:
                continue
            if not is_dir_group and not include_files:
                continue

            rep = analyze_sequence(d, is_dir_group=is_dir_group)
            if rep.total_items == 0:
                continue

            if rep.is_clean and mode != "reindex":
                clean_skipped += 1
                continue

            width = rep.detected_width
            if mode == "reindex":
                all_items = [i.path for i in rep.numbered] + list(rep.unnumbered)
                all_items.sort(key=lambda p: _sort_key_for_basis(p, sort_by))
                width = _pad_width(len(all_items), preserve_width=(width if rep.numbered else 2))
                for idx, item in enumerate(all_items, start=1):
                    if is_dir_group:
                        clean = _clean_track_title(item.name) if split_leading_number(item.name)[0] is not None else item.name
                        new_name = f"{idx:0{width}d} - {clean}"
                    else:
                        clean = _clean_track_title(item.stem) if split_leading_number(item.stem)[0] is not None else item.stem
                        new_name = f"{idx:0{width}d} - {clean}{item.suffix}"
                    new_name = sanitize_filename(new_name, is_dir=is_dir_group)
                    if new_name != item.name:
                        dst = make_unique_path(d / new_name, reserved)
                        reserved.add(dst)
                        plan.ops.append(OrganizeOp(src=item, dst=dst, is_dir=is_dir_group, reason=f"reindex ({sort_by})"))
                continue

            if mode == "pad_only":
                for info in rep.numbered:
                    if len(info.raw_digits) == width:
                        continue
                    padded = f"{info.number:0{width}d}"
                    new_name = f"{padded} - {info.remainder}{info.ext}" if info.remainder else f"{padded}{info.ext}"
                    if new_name != info.path.name:
                        dst = make_unique_path(d / new_name, reserved)
                        reserved.add(dst)
                        plan.ops.append(OrganizeOp(src=info.path, dst=dst, is_dir=is_dir_group, reason=f"pad {len(info.raw_digits)}→{width} digits"))
                continue

            if mode == "gaps_only":
                if not rep.numbered:
                    continue
                ordered = sorted(rep.numbered, key=lambda i: (i.number, natural_sort_key(i.path.name)))
                width = _pad_width(len(ordered), preserve_width=width)
                for idx, info in enumerate(ordered, start=1):
                    padded = f"{idx:0{width}d}"
                    new_name = f"{padded} - {info.remainder}{info.ext}" if info.remainder else f"{padded}{info.ext}"
                    if new_name != info.path.name:
                        dst = make_unique_path(d / new_name, reserved)
                        reserved.add(dst)
                        plan.ops.append(OrganizeOp(src=info.path, dst=dst, is_dir=is_dir_group, reason="close gap/collision"))
                continue

            # mode == "append" (preserves existing numbers like '001 - Mood fr.mp3'!)
            if not rep.numbered:
                # All unnumbered: number them cleanly according to user's chosen sort basis
                unnum_sorted = sorted(rep.unnumbered, key=lambda p: _sort_key_for_basis(p, sort_by))
                width = _pad_width(len(unnum_sorted))
                for idx, item in enumerate(unnum_sorted, start=1):
                    base = item.name if is_dir_group else item.stem
                    ext = "" if is_dir_group else item.suffix
                    new_name = sanitize_filename(f"{idx:0{width}d} - {base}{ext}", is_dir=is_dir_group)
                    if new_name != item.name:
                        dst = make_unique_path(d / new_name, reserved)
                        reserved.add(dst)
                        plan.ops.append(OrganizeOp(src=item, dst=dst, is_dir=is_dir_group, reason=f"index by {sort_by}"))
                continue

            # Keep pre-numbered items intact (only fix inconsistent pad width or collision)
            width = _pad_width(rep.total_items, rep.max_number, preserve_width=width)
            used_nums: set[int] = set()
            next_num = rep.max_number + 1
            for info in rep.numbered:
                assigned = info.number
                if assigned in used_nums:
                    assigned = next_num
                    next_num += 1
                    reason = "resolve duplicate prefix"
                elif len(info.raw_digits) != width:
                    reason = f"normalize pad → {width} digits"
                else:
                    used_nums.add(assigned)
                    continue
                used_nums.add(assigned)
                padded = f"{assigned:0{width}d}"
                new_name = f"{padded} - {info.remainder}{info.ext}" if info.remainder else f"{padded}{info.ext}"
                if new_name != info.path.name:
                    dst = make_unique_path(d / new_name, reserved)
                    reserved.add(dst)
                    plan.ops.append(OrganizeOp(src=info.path, dst=dst, is_dir=is_dir_group, reason=reason))

            # Append unnumbered items after existing highest number using user's chosen basis!
            if rep.unnumbered:
                unnum_sorted = sorted(rep.unnumbered, key=lambda p: _sort_key_for_basis(p, sort_by))
                for item in unnum_sorted:
                    while next_num in used_nums:
                        next_num += 1
                    assigned = next_num
                    used_nums.add(assigned)
                    next_num += 1
                    base = item.name if is_dir_group else item.stem
                    ext = "" if is_dir_group else item.suffix
                    new_name = sanitize_filename(f"{assigned:0{width}d} - {base}{ext}", is_dir=is_dir_group)
                    if new_name != item.name:
                        dst = make_unique_path(d / new_name, reserved)
                        reserved.add(dst)
                        plan.ops.append(
                            OrganizeOp(
                                src=item,
                                dst=dst,
                                is_dir=is_dir_group,
                                reason=f"append after existing ({sort_by})",
                            )
                        )

    if clean_skipped:
        plan.notes.append(f"Preserved {clean_skipped} folder(s) with already-valid zero-padded numbering.")
    return plan


def plan_number_fix(
    root: Path,
    include_folders: bool = True,
    include_files: bool = True,
    recursive: bool = True,
    renumber_sequentially: bool = False,
) -> OrganizePlan:
    """
    Fix out-of-order numbered folders and files (e.g. `1, 10, 2, 3` -> `01, 02, 03, 10`).
    If `renumber_sequentially` is True, assigns clean sequential numbers (01, 02, ...)
    even to items that were missing numbers.
    """
    plan = OrganizePlan(mode_label="Fix Number Order (Zero-Pad / Natural)")
    dirs_to_visit = _collect_directories(root, recursive=recursive)
    reserved: set[Path] = set()

    for d in dirs_to_visit:
        sub_dirs, files = _list_immediate(d)

        targets: list[tuple[Path, bool]] = []
        if include_folders:
            for p in sub_dirs:
                targets.append((p, True))
        if include_files:
            for p in files:
                targets.append((p, False))

        if not targets:
            continue

        # Process folders and files separately so numbering makes sense per group
        for is_dir_group in (True, False):
            group = [p for p, is_d in targets if is_d == is_dir_group]
            if not group:
                continue

            if renumber_sequentially:
                group.sort(key=lambda p: natural_sort_key(p.name))
                width = _pad_width(len(group))
                for idx, item in enumerate(group, start=1):
                    if is_dir_group:
                        _, rest = split_leading_number(item.name)
                        base = rest if rest else item.name
                        new_name = f"{idx:0{width}d} - {base}" if rest != "" or not item.name.isdigit() else f"{idx:0{width}d}"
                    else:
                        stem = item.stem
                        ext = item.suffix
                        clean_stem = _clean_track_title(stem)
                        new_name = f"{idx:0{width}d} - {clean_stem}{ext}"
                    new_name = sanitize_filename(new_name, is_dir=is_dir_group)
                    if new_name != item.name:
                        dst = make_unique_path(d / new_name, reserved)
                        reserved.add(dst)
                        plan.ops.append(
                            OrganizeOp(
                                src=item,
                                dst=dst,
                                is_dir=is_dir_group,
                                reason="sequential renumber",
                            )
                        )
            else:
                # Only zero-pad items that already have leading numbers
                numbered: list[tuple[Path, int, str, str]] = []
                for item in group:
                    if is_dir_group:
                        num, rest = split_leading_number(item.name)
                        if num is not None:
                            numbered.append((item, num, rest, ""))
                    else:
                        num, rest = split_leading_number(item.stem)
                        if num is not None:
                            numbered.append((item, num, rest, item.suffix))
                if not numbered:
                    continue
                max_num = max(n for _, n, _, _ in numbered)
                width = _pad_width(len(numbered), max_num)
                numbered.sort(key=lambda t: (t[1], natural_sort_key(t[0].name)))

                for item, num, rest, ext in numbered:
                    padded = f"{num:0{width}d}"
                    if rest:
                        # Keep clean uniform separator "01 - Name"
                        new_name = f"{padded} - {rest}{ext}"
                    else:
                        new_name = f"{padded}{ext}"
                    # Keep original separator if it's already nicely formatted and just needed padding
                    if is_dir_group and not rest:
                        new_name = padded
                    if new_name != item.name:
                        dst = make_unique_path(d / new_name, reserved)
                        reserved.add(dst)
                        plan.ops.append(
                            OrganizeOp(
                                src=item,
                                dst=dst,
                                is_dir=is_dir_group,
                                reason="zero-pad number order",
                            )
                        )

    return plan


def plan_music_order(
    root: Path,
    recursive: bool = True,
    include_artist: bool = False,
) -> OrganizePlan:
    """
    Fix song folders that were ordered by name instead of track number.
    Reads ID3v1/ID3v2 track numbers (or falls back to filename leading numbers)
    and formats tracks cleanly as `01 - Title.mp3` (or `01 - Artist - Title.mp3`).
    """
    plan = OrganizePlan(mode_label="Fix Song Order (Track Numbers / ID3)")
    dirs_to_visit = _collect_directories(root, recursive=recursive)
    reserved: set[Path] = set()
    tagged_count = 0
    total_audio = 0

    for d in dirs_to_visit:
        _, files = _list_immediate(d)
        audio_files = [f for f in files if f.suffix.lower() in AUDIO_EXTENSIONS]
        if not audio_files:
            continue

        total_audio += len(audio_files)
        meta: list[tuple[Path, int | None, str, str | None]] = []
        for song in audio_files:
            tag = read_audio_tag(song)
            lead_num, _ = split_leading_number(song.stem)
            track_num = tag.track if tag.track is not None else lead_num
            if tag.track is not None:
                tagged_count += 1
            title = tag.title.strip() if tag.title else _clean_track_title(song.stem)
            artist = tag.artist.strip() if tag.artist else None
            meta.append((song, track_num, title, artist))

        # Sort by track number first (tracks with numbers come before unnumbered), then natural name
        meta.sort(key=lambda t: (0 if t[1] is not None else 1, t[1] or 0, natural_sort_key(t[0].name)))

        max_track = max((t[1] for t in meta if t[1] is not None), default=0)
        width = _pad_width(len(meta), max_track)

        used_numbers: set[int] = set()
        next_fallback = 1
        for song, track_num, title, artist in meta:
            if track_num is not None and track_num not in used_numbers:
                assigned = track_num
            elif track_num is not None:
                # Two tracks claim the same number: keep natural slot without colliding
                while next_fallback in used_numbers:
                    next_fallback += 1
                assigned = next_fallback
            else:
                while next_fallback in used_numbers:
                    next_fallback += 1
                assigned = next_fallback
            used_numbers.add(assigned)

            parts = [f"{assigned:0{width}d}"]
            if include_artist and artist:
                parts.append(artist)
            parts.append(title)
            raw_new = " - ".join(parts) + song.suffix.lower()
            new_name = sanitize_filename(raw_new, is_dir=False)

            if new_name != song.name:
                dst = make_unique_path(d / new_name, reserved)
                reserved.add(dst)
                reason = "ID3/track order" if track_num is not None else "natural song order"
                plan.ops.append(OrganizeOp(src=song, dst=dst, is_dir=False, reason=reason))

    if total_audio == 0:
        plan.notes.append("No audio files found here (checked .mp3, .flac, .ogg, .m4a, .wav, etc.).")
    elif tagged_count > 0:
        plan.notes.append(f"Read embedded track numbers from {tagged_count}/{total_audio} song(s).")
    else:
        plan.notes.append(f"No ID3 track tags found; ordered {total_audio} song(s) cleanly using filenames.")

    return plan


def plan_sort_by_type(root: Path, recursive: bool = False) -> OrganizePlan:
    """Group loose files into clean category folders (Music, Photos, Videos, Documents, etc.)."""
    plan = OrganizePlan(mode_label="Sort Files by Type")
    category_names = {"Music", "Photos", "Videos", "Documents", "Archives", "Code", "Other"}
    reserved: set[Path] = set()

    if recursive:
        dirs_to_visit = _collect_directories(root, recursive=True)
    else:
        dirs_to_visit = [root]

    for d in dirs_to_visit:
        # Don't re-sort files already sitting directly inside a top-level category folder
        if d.parent == root and d.name in category_names:
            continue
        _, files = _list_immediate(d)
        for f in files:
            cat = categorize_extension(f.name)
            dest_dir = root / cat
            if f.parent == dest_dir:
                continue
            dst = make_unique_path(dest_dir / f.name, reserved)
            reserved.add(dst)
            plan.ops.append(OrganizeOp(src=f, dst=dst, is_dir=False, reason=f"type → {cat}/"))
    return plan


def plan_sort_by_date(root: Path, recursive: bool = False) -> OrganizePlan:
    """Group files into `YYYY/MM - Month` folders based on modification date."""
    plan = OrganizePlan(mode_label="Sort Files by Date (Year / Month)")
    reserved: set[Path] = set()
    dirs_to_visit = _collect_directories(root, recursive=recursive)

    for d in dirs_to_visit:
        _, files = _list_immediate(d)
        for f in files:
            try:
                mtime = f.stat().st_mtime
            except OSError:
                continue
            dt = datetime.fromtimestamp(mtime)
            year_dir = dt.strftime("%Y")
            month_dir = dt.strftime("%m - %B")
            dest_dir = root / year_dir / month_dir
            if f.parent == dest_dir:
                continue
            dst = make_unique_path(dest_dir / f.name, reserved)
            reserved.add(dst)
            plan.ops.append(
                OrganizeOp(src=f, dst=dst, is_dir=False, reason=f"date → {year_dir}/{month_dir}/")
            )
    return plan


def plan_sort_alphabetical(root: Path) -> OrganizePlan:
    """Group top-level files into neat letter folders (A-Z, or `#` for numbers/symbols)."""
    plan = OrganizePlan(mode_label="Sort Files Alphabetically (A–Z / #)")
    reserved: set[Path] = set()
    _, files = _list_immediate(root)
    for f in files:
        first_char = f.name.lstrip("._ ")[:1].upper()
        bucket = first_char if first_char.isalpha() and first_char.isascii() else "#"
        dest_dir = root / bucket
        if f.parent == dest_dir:
            continue
        dst = make_unique_path(dest_dir / f.name, reserved)
        reserved.add(dst)
        plan.ops.append(OrganizeOp(src=f, dst=dst, is_dir=False, reason=f"letter → {bucket}/"))
    return plan


def apply_organize(
    plan: OrganizePlan,
    undo_log: UndoLog | None = None,
    dry_run: bool = False,
) -> OrganizeResult:
    """
    Apply rename/move operations safely.
    Handles case-only renames on FAT32/case-insensitive drives via a temporary hop!
    """
    result = OrganizeResult()
    if not plan.ops:
        return result

    # Detect two-step cycles (e.g., A->B and B->A) so nothing gets overwritten or stuck
    src_set = {op.src for op in plan.ops}
    staged: list[tuple[OrganizeOp, Path]] = []

    if dry_run:
        result.applied = len(plan.ops)
        return result

    # Step 1: move any op whose destination currently matches another op's source
    # or is a case-only rename into a unique temp name first.
    ops_to_run: list[OrganizeOp] = []
    for op in plan.ops:
        if not op.src.exists():
            continue
        case_only = (
            op.src.parent == op.dst.parent
            and op.src.name.casefold() == op.dst.name.casefold()
            and op.src.name != op.dst.name
        )
        needs_stage = case_only or (op.dst in src_set and op.dst != op.src)
        if needs_stage:
            tmp_name = f".__dysfunc_tmp_{id(op)}_{op.src.name}"
            tmp_path = op.src.parent / tmp_name
            try:
                os.rename(op.src, tmp_path)
                staged.append((op, tmp_path))
            except OSError as exc:
                result.errors.append(f"Couldn't stage '{op.src.name}': {exc.strerror or exc}")
        else:
            ops_to_run.append(op)

    # Step 2: run direct ops
    for op in ops_to_run:
        try:
            op.dst.parent.mkdir(parents=True, exist_ok=True)
            final_dst = make_unique_path(op.dst) if op.dst.exists() else op.dst
            shutil.move(str(op.src), str(final_dst))
            if undo_log is not None:
                kind = "rename" if op.src.parent == final_dst.parent else "move"
                undo_log.record(kind, op.src, final_dst)
            result.applied += 1
        except OSError as exc:
            result.errors.append(f"Couldn't move '{op.src.name}' → '{op.dst.name}': {exc.strerror or exc}")

    # Step 3: finalize staged ops
    for op, tmp_path in staged:
        try:
            op.dst.parent.mkdir(parents=True, exist_ok=True)
            final_dst = make_unique_path(op.dst) if op.dst.exists() else op.dst
            shutil.move(str(tmp_path), str(final_dst))
            if undo_log is not None:
                kind = "rename" if op.src.parent == final_dst.parent else "move"
                undo_log.record(kind, op.src, final_dst)
            result.applied += 1
        except OSError as exc:
            # Best-effort restore of temp path if finalizing failed
            try:
                if tmp_path.exists() and not op.src.exists():
                    os.rename(tmp_path, op.src)
            except OSError:
                pass
            result.errors.append(f"Couldn't rename '{op.src.name}' → '{op.dst.name}': {exc.strerror or exc}")

    return result
