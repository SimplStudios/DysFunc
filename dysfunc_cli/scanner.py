"""Fast metadata-only directory scanner (collects names & stats without reading file bodies)."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from .utils import categorize_extension, format_bytes


# Dedicated folder where DysFunc saves reports and exported command outputs
DATA_DIRNAME = "dysfunc-data"

# Internal DysFunc storage folders/files ignored during scans & cleanups
INTERNAL_NAMES = frozenset({
    ".dysfunc_trash",
    ".dysfunc-undo.json",
    ".dysfunc-redo.json",
    ".dysfunc-history",
    "dysfunc-report.txt",
    DATA_DIRNAME,
})

# Skip noisy VCS / cache / DysFunc internal directories so we never accidentally break git repos, venvs, or reports
SKIP_DIR_NAMES = frozenset({".git", ".dysfunc_trash", ".dysfunc-history", DATA_DIRNAME})


@dataclass
class FileEntry:
    path: Path
    parent: Path
    name: str
    size: int
    mtime: float
    is_symlink: bool


@dataclass
class FolderEntry:
    path: Path
    name: str
    depth: int


@dataclass
class ScanIndex:
    root: Path
    folders: list[FolderEntry] = field(default_factory=list)
    files: list[FileEntry] = field(default_factory=list)
    skipped_errors: int = 0
    elapsed_ms: float = 0.0

    @property
    def total_size(self) -> int:
        return sum(f.size for f in self.files)

    def category_summary(self) -> list[tuple[str, int, int]]:
        """Return list of (category, count, total_bytes) sorted by total bytes desc."""
        counts: dict[str, int] = {}
        sizes: dict[str, int] = {}
        for item in self.files:
            cat = categorize_extension(item.name)
            counts[cat] = counts.get(cat, 0) + 1
            sizes[cat] = sizes.get(cat, 0) + item.size
        rows = [(cat, counts[cat], sizes[cat]) for cat in counts]
        rows.sort(key=lambda r: (r[2], r[1]), reverse=True)
        return rows

    def summary_line(self) -> str:
        return (
            f"{len(self.folders)} dirs, {len(self.files)} files "
            f"({format_bytes(self.total_size)}) indexed in {self.elapsed_ms:.0f} ms"
        )

    def detect_profile(self) -> tuple[str, str]:
        """
        Infer the dominant directory workload from metadata/extensions.
        Returns (profile_key, technical_label).
        """
        if not self.files:
            return "empty", "Empty directory"
        total = len(self.files)
        counts = {cat: cnt for cat, cnt, _ in self.category_summary()}
        if counts.get("Music", 0) / total >= 0.45:
            return "audio", "Audio library / MP3 player media"
        if counts.get("Photos", 0) / total >= 0.5:
            return "photos", "Image / DCIM media directory"
        if counts.get("Code", 0) / total >= 0.45:
            return "code", "Source / development workspace"
        name_cf = self.root.name.casefold()
        if "download" in name_cf:
            return "downloads", "Downloads staging directory"
        if counts.get("Videos", 0) / total >= 0.45:
            return "videos", "Video media directory"
        if counts.get("Documents", 0) / total >= 0.5:
            return "docs", "Document archive"
        return "general", "Mixed filesystem directory"


def fast_scan(root: Path, include_hidden: bool = False) -> ScanIndex:
    """
    Walk `root` quickly using `os.scandir` to collect folder and file names & stat metadata.
    Never opens or hashes individual files, so even slow USB/MP3 drives stay snappy.
    """
    start = time.monotonic()
    index = ScanIndex(root=root)

    # Iterative DFS avoids recursion limit crashes on deeply nested folders
    stack: list[tuple[Path, int]] = [(root, 0)]

    while stack:
        current_dir, depth = stack.pop()
        try:
            with os.scandir(current_dir) as it:
                entries = list(it)
        except OSError:
            index.skipped_errors += 1
            continue

        for entry in entries:
            name = entry.name
            if name in INTERNAL_NAMES:
                continue
            if name in SKIP_DIR_NAMES:
                continue

            entry_path = Path(entry.path)
            try:
                is_link = entry.is_symlink()
                is_dir = not is_link and entry.is_dir(follow_symlinks=False)
            except OSError:
                index.skipped_errors += 1
                continue

            if is_dir:
                if not include_hidden and name.startswith("."):
                    continue
                index.folders.append(FolderEntry(path=entry_path, name=name, depth=depth + 1))
                stack.append((entry_path, depth + 1))
            else:
                # Keep hidden files only if requested OR they are known junk/symlinks
                if not include_hidden and name.startswith(".") and not is_link:
                    if name.lower() not in (".ds_store",) and not name.startswith("._"):
                        continue
                size = 0
                mtime = 0.0
                if not is_link:
                    try:
                        st = entry.stat(follow_symlinks=False)
                        size = st.st_size
                        mtime = st.st_mtime
                    except OSError:
                        index.skipped_errors += 1
                index.files.append(
                    FileEntry(
                        path=entry_path,
                        parent=current_dir,
                        name=name,
                        size=size,
                        mtime=mtime,
                        is_symlink=is_link,
                    )
                )

    index.elapsed_ms = (time.monotonic() - start) * 1000.0
    return index
