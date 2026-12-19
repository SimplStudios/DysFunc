"""Phase 1: Declutter — finds duplicates (folder-scoped by default) and corrupted files."""

from __future__ import annotations

import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .scanner import FileEntry, ScanIndex
from .undo import TRASH_DIRNAME, UndoLog
from .utils import (
    check_file_corruption,
    is_copy_variant_name,
    is_junk_file,
    make_unique_path,
    normalize_duplicate_stem,
    sha256_file,
)


@dataclass
class DeclutterOptions:
    same_folder_duplicates: bool = True
    cross_folder_duplicates: bool = False
    content_hash_duplicates: bool = False
    detect_corrupted: bool = True
    include_junk: bool = False
    safe_quarantine: bool = True  # Move to .dysfunc_trash instead of permanent delete


@dataclass
class DeclutterItem:
    entry: FileEntry
    category: str  # "duplicate", "corrupted", "junk"
    reason: str
    keep_path: Path | None = None


@dataclass
class DeclutterPlan:
    items: list[DeclutterItem] = field(default_factory=list)
    skipped_unreadable: int = 0

    @property
    def total_bytes(self) -> int:
        return sum(i.entry.size for i in self.items)

    def by_category(self, category: str) -> list[DeclutterItem]:
        return [i for i in self.items if i.category == category]


@dataclass
class DeclutterResult:
    removed: int = 0
    quarantined: int = 0
    bytes_freed: int = 0
    trash_dir: Path | None = None
    errors: list[str] = field(default_factory=list)


def _pick_keeper(candidates: list[FileEntry]) -> FileEntry:
    """
    Pick the best file to KEEP from a duplicate group:
    1. Prefer files WITHOUT copy suffixes like '(1)' or '- copy'
    2. Prefer larger non-zero files (less likely truncated)
    3. Prefer shallower folder path
    4. Prefer older modification time (original)
    5. Deterministic alphabetical tie-breaker
    """
    return min(
        candidates,
        key=lambda f: (
            1 if is_copy_variant_name(f.name) else 0,
            0 if f.size > 0 else 1,
            -f.size,
            len(f.path.parts),
            f.mtime if f.mtime > 0 else float("inf"),
            f.name.casefold(),
            str(f.path),
        ),
    )


def analyze_declutter(index: ScanIndex, options: DeclutterOptions) -> DeclutterPlan:
    """
    Scan the fast-indexed entries according to user-selected DeclutterOptions.
    Guarantees at least one copy in every duplicate group is always preserved.
    """
    plan = DeclutterPlan()
    flagged_paths: set[Path] = set()

    # 1. Corrupted & broken files (runs per file with fast magic-byte header reads)
    if options.detect_corrupted:
        for entry in index.files:
            reason = check_file_corruption(entry.path)
            if reason:
                plan.items.append(
                    DeclutterItem(entry=entry, category="corrupted", reason=reason)
                )
                flagged_paths.add(entry.path)

    # 2. Optional OS junk files (.DS_Store, Thumbs.db, ._*, *.tmp, etc.)
    if options.include_junk:
        for entry in index.files:
            if entry.path in flagged_paths:
                continue
            if is_junk_file(entry.name):
                plan.items.append(
                    DeclutterItem(
                        entry=entry,
                        category="junk",
                        reason="OS/temp clutter file",
                    )
                )
                flagged_paths.add(entry.path)

    # Remaining healthy files eligible for duplicate checks (ignore symlinks)
    healthy_files = [
        f for f in index.files
        if f.path not in flagged_paths and not f.is_symlink
    ]

    # 3a. Same-folder duplicates (DEFAULT: same normalized name inside the same folder)
    if options.same_folder_duplicates:
        by_folder_name: dict[tuple[Path, str], list[FileEntry]] = defaultdict(list)
        for f in healthy_files:
            key = (f.parent, normalize_duplicate_stem(f.name))
            by_folder_name[key].append(f)

        for (_parent, norm_name), group in sorted(by_folder_name.items(), key=lambda kv: str(kv[0])):
            if len(group) < 2:
                continue
            keeper = _pick_keeper(group)
            for candidate in group:
                if candidate.path == keeper.path or candidate.path in flagged_paths:
                    continue
                if candidate.name.casefold() == keeper.name.casefold():
                    reason = f"same name in same folder as '{keeper.name}'"
                elif is_copy_variant_name(candidate.name):
                    reason = f"duplicate copy of '{keeper.name}' in same folder"
                else:
                    reason = f"matches '{keeper.name}' ({norm_name}) in same folder"
                plan.items.append(
                    DeclutterItem(
                        entry=candidate,
                        category="duplicate",
                        reason=reason,
                        keep_path=keeper.path,
                    )
                )
                flagged_paths.add(candidate.path)

    # 3b. Cross-folder duplicates by same name (toggleable!)
    if options.cross_folder_duplicates:
        remaining = [f for f in healthy_files if f.path not in flagged_paths]
        by_name: dict[str, list[FileEntry]] = defaultdict(list)
        for f in remaining:
            by_name[normalize_duplicate_stem(f.name)].append(f)

        for _norm_name, group in sorted(by_name.items(), key=lambda kv: kv[0]):
            if len(group) < 2:
                continue
            keeper = _pick_keeper(group)
            for candidate in group:
                if candidate.path == keeper.path or candidate.path in flagged_paths:
                    continue
                rel_keeper = _rel_label(keeper.path, index.root)
                plan.items.append(
                    DeclutterItem(
                        entry=candidate,
                        category="duplicate",
                        reason=f"same name as '{rel_keeper}' in another folder",
                        keep_path=keeper.path,
                    )
                )
                flagged_paths.add(candidate.path)

    # 3c. Content-based exact duplicates using SHA-256 (only hashes size-colliding files!)
    if options.content_hash_duplicates:
        remaining = [f for f in healthy_files if f.path not in flagged_paths and f.size > 0]
        by_size: dict[int, list[FileEntry]] = defaultdict(list)
        for f in remaining:
            by_size[f.size].append(f)

        for _size, size_group in by_size.items():
            if len(size_group) < 2:
                continue
            by_hash: dict[str, list[FileEntry]] = defaultdict(list)
            for f in size_group:
                # Respect same-folder vs cross-folder scope for content hashing
                try:
                    digest = sha256_file(f.path)
                except OSError:
                    plan.skipped_unreadable += 1
                    continue
                if options.cross_folder_duplicates:
                    by_hash[digest].append(f)
                else:
                    by_hash[f"{f.parent}::{digest}"].append(f)

            for _digest, group in by_hash.items():
                if len(group) < 2:
                    continue
                keeper = _pick_keeper(group)
                for candidate in group:
                    if candidate.path == keeper.path or candidate.path in flagged_paths:
                        continue
                    rel_keeper = _rel_label(keeper.path, index.root)
                    plan.items.append(
                        DeclutterItem(
                            entry=candidate,
                            category="duplicate",
                            reason=f"identical content to '{rel_keeper}'",
                            keep_path=keeper.path,
                        )
                    )
                    flagged_paths.add(candidate.path)

    # Sort neatly by folder then filename so previews are super readable
    plan.items.sort(key=lambda i: (str(i.entry.parent).casefold(), i.category, i.entry.name.casefold()))
    return plan


def _rel_label(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return path.name


def apply_declutter(
    root: Path,
    plan: DeclutterPlan,
    safe_quarantine: bool = True,
    undo_log: UndoLog | None = None,
    dry_run: bool = False,
) -> DeclutterResult:
    """Execute the declutter plan safely (quarantine or permanent delete)."""
    result = DeclutterResult()
    if not plan.items:
        return result

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    trash_batch = root / TRASH_DIRNAME / stamp
    if safe_quarantine and not dry_run:
        trash_batch.mkdir(parents=True, exist_ok=True)
        result.trash_dir = trash_batch

    for item in plan.items:
        src = item.entry.path
        if not (src.exists() or src.is_symlink()):
            continue

        if dry_run:
            if safe_quarantine:
                result.quarantined += 1
            else:
                result.removed += 1
            result.bytes_freed += item.entry.size
            continue

        try:
            if safe_quarantine:
                try:
                    rel = src.relative_to(root)
                except ValueError:
                    rel = Path(src.name)
                dest = make_unique_path(trash_batch / rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dest))
                if undo_log is not None:
                    undo_log.record("quarantine", src, dest)
                result.quarantined += 1
                result.bytes_freed += item.entry.size
            else:
                if src.is_symlink() or src.is_file():
                    src.unlink()
                    result.removed += 1
                    result.bytes_freed += item.entry.size
                else:
                    # Safety guard: declutter never recursively nukes whole directories
                    result.errors.append(f"Skipped directory {src.name}")
        except OSError as exc:
            result.errors.append(f"Couldn't handle '{src.name}': {exc.strerror or exc}")

    # Clean up empty trash folder if nothing ended up in it
    if safe_quarantine and not dry_run and result.quarantined == 0:
        try:
            trash_batch.rmdir()
            (root / TRASH_DIRNAME).rmdir()
        except OSError:
            pass
        result.trash_dir = None

    return result
