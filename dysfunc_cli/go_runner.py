"""Customizable composable one-sweep command runner for `dysfunc go <actions...>`."""

from __future__ import annotations

import fnmatch
import os
import shlex
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .ascii_art import Style, render_info_box, render_step_progress
from .config import DysFuncConfig, load_config, save_config
from .declutter import DeclutterOptions, analyze_declutter, apply_declutter
from .organizer import (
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
    write_summary_report,
)
from .scanner import fast_scan
from .spinner import Spinner
from .ui import confirm
from .undo import UndoLog, redo_last_undo, rollback_last_run
from .utils import format_bytes, parse_duration_seconds, parse_size


# Built-in customizable starter shortcuts (users can override or add more via `dysfunc go save <name> "<chain>"`)
BUILTIN_GO_ALIASES: dict[str, str] = {
    "tidy": "delete j-files d-files hash sort type clean e-dirs report",
    "musicfix": "delete j-files c-files number append clean m3u report",
    "mediafix": "delete j-files d-files hash sort date clean e-dirs report",
    "declutter": "delete j-files d-files c-files e-dirs report",
}

# Short token documentation shown in `dysfunc go help` and `dysfunc go aliases`
GO_TOKEN_GUIDE: list[tuple[str, str]] = [
    ("delete / del / rm", "Remove items following it (safe quarantine by default; add 'perm' to skip trash)"),
    ("d-files / dupes", "Duplicate files (add 'g'/'global' for cross-folder, 'h'/'hash' for SHA-256)"),
    ("c-files / corrupt", "Corrupted headers, 0-byte broken media/docs, or dangling symlinks"),
    ("j-files / junk", "OS junk (.DS_Store, Thumbs.db, ._*, desktop.ini, etc.)"),
    ("e-files / empty", "0-byte empty files"),
    ("e-dirs / prune", "Empty subdirectories (swept bottom-up)"),
    ("ext:.tmp,.log", "Match files by extension(s) inside delete"),
    ("old:30d / big:50M", "Match files older than 30d or larger than 50M inside delete"),
    ("<file> / *.glob", "Specific file(s), folder(s), or glob patterns inside delete"),
    ("all", "Every file in target folder (asks confirmation unless 'x' is passed)"),
    ("sort [mode]", "Organize files: type (default), date, alpha, number, music"),
    ("number [mode]", "Smart zero-padded sequence: append (default), pad, gaps, reindex, id3"),
    ("clean / polish", "FAT32 / Windows-safe filename sanitizer (alias: rename, names)"),
    ("m3u / playlist", "Generate relative playlist.m3u for audio folders (2+ tracks)"),
    ("report / rep", "Write dysfunc-data/dysfunc-report.txt"),
    ("stats / info", "Show compact storage usage summary"),
    ("undo / redo", "Rollback or re-apply last .dysfunc-undo.json receipt"),
    ("in <dir> / at <dir>", "Choose target folder (defaults to current folder)"),
    ("x / yes / -y", "Execute immediately without asking for confirmation"),
    ("p / preview / dry", "Dry-run preview — zero changes written"),
    ("perm / hard", "Permanent delete (bypass .dysfunc_trash)"),
    ("r / deep / rec", "Recursive mode where supported"),
    ("g / global", "Cross-folder duplicate scan"),
    ("h / hash / sha256", "SHA-256 exact-byte duplicate check"),
]

_CONNECTORS = frozenset({"+", ",", ";", "then", "and"})
_DELETE_VERBS = frozenset({"delete", "del", "rm"})
_SORT_MODES = frozenset({"type", "date", "alpha", "number", "music"})
_NUM_MODES = frozenset({"append", "pad", "gaps", "reindex", "id3"})
_MODIFIERS = frozenset({
    "x", "yes", "-y", "--yes",
    "p", "preview", "dry", "--dry-run",
    "perm", "hard", "--permanent",
    "r", "deep", "rec", "--recursive",
    "g", "global",
    "h", "hash", "sha256",
})
_ACTION_KEYWORDS = frozenset({
    "delete", "del", "rm",
    "sort", "number", "num",
    "clean", "polish", "rename", "names",
    "prune", "e-dirs", "empty-dirs",
    "m3u", "playlist",
    "report", "rep",
    "stats", "info",
    "undo", "redo",
})
_DELETE_CATEGORIES = frozenset({
    "d-files", "dupes", "duplicates",
    "c-files", "corrupt", "broken",
    "j-files", "junk",
    "e-files", "empty",
    "e-dirs", "empty-dirs",
    "all",
})


@dataclass
class GoPlan:
    target: Path
    auto_yes: bool = False
    dry_run: bool = False
    permanent: bool = False
    recursive: bool = False
    global_dupes: bool = False
    hash_dupes: bool = False
    do_delete: bool = False
    del_dupes: bool = False
    del_corrupt: bool = False
    del_junk: bool = False
    del_empty_files: bool = False
    del_all: bool = False
    del_patterns: list[str] = field(default_factory=list)
    del_exts: list[str] = field(default_factory=list)
    del_older_sec: float | None = None
    del_larger_bytes: int | None = None
    do_prune_dirs: bool = False
    sort_mode: str | None = None
    number_mode: str | None = None
    do_clean_names: bool = False
    do_m3u: bool = False
    do_report: bool = False
    do_stats: bool = False
    do_undo: bool = False
    do_redo: bool = False
    expanded_tokens: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def has_mutating_action(self) -> bool:
        return bool(
            self.do_delete
            or self.do_prune_dirs
            or self.sort_mode
            or self.number_mode
            or self.do_clean_names
            or self.do_m3u
            or self.do_report
            or self.do_undo
            or self.do_redo
        )

    def describe_steps(self) -> list[str]:
        steps: list[str] = []
        if self.do_undo:
            steps.append("undo last run")
        if self.do_redo:
            steps.append("redo last undone run")
        if self.do_delete:
            bits: list[str] = []
            if self.del_dupes:
                lbl = "d-files"
                flags: list[str] = []
                if self.global_dupes:
                    flags.append("global")
                if self.hash_dupes:
                    flags.append("sha256")
                bits.append(f"{lbl} ({', '.join(flags)})" if flags else lbl)
            if self.del_corrupt:
                bits.append("c-files")
            if self.del_junk:
                bits.append("j-files")
            if self.del_empty_files:
                bits.append("e-files")
            if self.del_all:
                bits.append("ALL files")
            if self.del_exts:
                bits.append("ext:" + ",".join(self.del_exts))
            if self.del_older_sec is not None:
                bits.append(f"older>{int(self.del_older_sec // 86400)}d")
            if self.del_larger_bytes is not None:
                bits.append(f"larger>{format_bytes(self.del_larger_bytes)}")
            if self.del_patterns:
                bits.append("targets:" + ", ".join(self.del_patterns[:4]) + ("..." if len(self.del_patterns) > 4 else ""))
            mode_tag = "PERMANENT" if self.permanent else "quarantine"
            steps.append(f"delete [{', '.join(bits) or 'nothing'}] ({mode_tag})")
        if self.sort_mode:
            steps.append(f"sort by {self.sort_mode}" + (" (recursive)" if self.recursive else ""))
        if self.number_mode:
            steps.append(f"number ({self.number_mode})")
        if self.do_clean_names:
            steps.append("clean filenames (FAT32/Windows-safe)")
        if self.do_prune_dirs:
            steps.append("prune empty dirs (e-dirs)")
        if self.do_m3u:
            steps.append("generate playlist.m3u")
        if self.do_stats:
            steps.append("storage stats")
        if self.do_report:
            steps.append("write dysfunc-data/dysfunc-report.txt")
        return steps


def _normalize_raw_tokens(tokens: list[str]) -> list[str]:
    """Split comma/plus-joined tokens like 'j-files,d-files' or 'clean+report' cleanly."""
    out: list[str] = []
    for tok in tokens:
        if tok in _CONNECTORS:
            continue
        # Keep paths, globs, ext:..., old:..., big:... intact if they don't use `+`
        if tok.startswith(("ext:", "old:", "older:", "big:", "larger:", "/", "./", "../", "~")):
            stripped = tok.strip(",;")
            if stripped:
                out.append(stripped)
            continue
        parts = [p.strip() for p in tok.replace("+", " ").replace(",", " ").replace(";", " ").split() if p.strip()]
        out.extend(p for p in parts if p.lower() not in _CONNECTORS)
    return out


def merged_go_aliases(cfg: DysFuncConfig | None = None) -> dict[str, str]:
    """Return built-in starter aliases merged with user-customized aliases (user wins)."""
    merged = dict(BUILTIN_GO_ALIASES)
    if cfg is not None:
        for k, v in cfg.go_aliases.items():
            if k.strip() and v.strip():
                merged[k.strip().lower()] = v.strip()
    return merged


def _expand_aliases(
    tokens: list[str],
    aliases: dict[str, str],
    *,
    depth: int = 0,
    seen: frozenset[str] = frozenset(),
) -> list[str]:
    """Recursively expand custom/built-in `go` shortcut names with cycle protection."""
    if depth >= 6:
        return tokens
    out: list[str] = []
    in_target_arg = False
    for tok in tokens:
        low = tok.lower()
        if in_target_arg:
            out.append(tok)
            in_target_arg = False
            continue
        if low in ("in", "at", "-p", "--path"):
            out.append(tok)
            in_target_arg = True
            continue
        if low in aliases and low not in seen:
            try:
                inner = _normalize_raw_tokens(shlex.split(aliases[low]))
            except ValueError:
                inner = _normalize_raw_tokens(aliases[low].split())
            out.extend(_expand_aliases(inner, aliases, depth=depth + 1, seen=seen | {low}))
        else:
            out.append(tok)
    return out


def parse_go_tokens(
    raw_tokens: list[str],
    *,
    default_target: Path | None = None,
    aliases: dict[str, str] | None = None,
) -> GoPlan:
    """Parse flexible `dysfunc go ...` tokens into a structured, safe GoPlan."""
    norm = _normalize_raw_tokens(raw_tokens)
    alias_map = aliases if aliases is not None else BUILTIN_GO_ALIASES
    tokens = _expand_aliases(norm, alias_map)

    plan = GoPlan(target=(default_target or Path.cwd()).resolve(), expanded_tokens=list(tokens))
    i = 0
    in_delete_scope = False

    while i < len(tokens):
        tok = tokens[i]
        low = tok.lower()

        # Target directory selector: `in <dir>`, `at <dir>`, `-p <dir>`, `--path <dir>`
        if low in ("in", "at", "-p", "--path") and i + 1 < len(tokens):
            plan.target = Path(os.path.expanduser(tokens[i + 1])).resolve()
            i += 2
            continue

        # Universal modifiers (allowed anywhere)
        if low in ("x", "yes", "-y", "--yes"):
            plan.auto_yes = True
            i += 1
            continue
        if low in ("p", "preview", "dry", "--dry-run"):
            plan.dry_run = True
            i += 1
            continue
        if low in ("perm", "hard", "--permanent"):
            plan.permanent = True
            i += 1
            continue
        if low in ("r", "deep", "rec", "--recursive"):
            plan.recursive = True
            i += 1
            continue
        if low in ("g", "global"):
            plan.global_dupes = True
            i += 1
            continue
        if low in ("h", "hash", "sha256"):
            plan.hash_dupes = True
            i += 1
            continue

        # Action verbs
        if low in _DELETE_VERBS:
            plan.do_delete = True
            in_delete_scope = True
            i += 1
            continue

        if low == "sort":
            in_delete_scope = False
            if i + 1 < len(tokens) and tokens[i + 1].lower() in _SORT_MODES:
                plan.sort_mode = tokens[i + 1].lower()
                i += 2
            else:
                plan.sort_mode = "type"
                i += 1
            continue

        if low in ("number", "num"):
            in_delete_scope = False
            if i + 1 < len(tokens) and tokens[i + 1].lower() in _NUM_MODES:
                plan.number_mode = tokens[i + 1].lower()
                i += 2
            else:
                plan.number_mode = "append"
                i += 1
            continue

        if low in ("clean", "polish", "rename", "names"):
            in_delete_scope = False
            plan.do_clean_names = True
            i += 1
            continue

        if low == "prune":
            in_delete_scope = False
            plan.do_prune_dirs = True
            i += 1
            continue

        if low in ("e-dirs", "empty-dirs"):
            plan.do_prune_dirs = True
            i += 1
            continue

        if low in ("m3u", "playlist"):
            in_delete_scope = False
            plan.do_m3u = True
            i += 1
            continue

        if low in ("report", "rep"):
            in_delete_scope = False
            plan.do_report = True
            i += 1
            continue

        if low in ("stats", "info"):
            in_delete_scope = False
            plan.do_stats = True
            i += 1
            continue

        if low == "undo":
            in_delete_scope = False
            plan.do_undo = True
            i += 1
            continue

        if low == "redo":
            in_delete_scope = False
            plan.do_redo = True
            i += 1
            continue

        # Delete shorthands (even if user omits `delete`, e.g., `dysfunc go d-files x` works intuitively!)
        if low in ("d-files", "dupes", "duplicates"):
            plan.do_delete = True
            plan.del_dupes = True
            i += 1
            continue
        if low in ("c-files", "corrupt", "broken"):
            plan.do_delete = True
            plan.del_corrupt = True
            i += 1
            continue
        if low in ("j-files", "junk"):
            plan.do_delete = True
            plan.del_junk = True
            i += 1
            continue
        if low in ("e-files", "empty"):
            plan.do_delete = True
            plan.del_empty_files = True
            i += 1
            continue
        if low == "all" and in_delete_scope:
            plan.do_delete = True
            plan.del_all = True
            i += 1
            continue

        # Filter tokens (`ext:.log,.bak`, `old:30d`, `big:50M`)
        if low.startswith("ext:"):
            plan.do_delete = True
            raw_exts = tok.split(":", 1)[1]
            for e in raw_exts.split(","):
                ec = e.strip().lower()
                if ec:
                    plan.del_exts.append(ec if ec.startswith(".") else "." + ec)
            i += 1
            continue

        if low.startswith(("old:", "older:")):
            sec = parse_duration_seconds(tok.split(":", 1)[1].strip())
            if sec is not None:
                plan.do_delete = True
                plan.del_older_sec = sec
            else:
                plan.warnings.append(f"Couldn't parse age filter '{tok}' (use e.g. old:30d)")
            i += 1
            continue

        if low.startswith(("big:", "larger:")):
            sz = parse_size(tok.split(":", 1)[1].strip())
            if sz is not None:
                plan.do_delete = True
                plan.del_larger_bytes = sz
            else:
                plan.warnings.append(f"Couldn't parse size filter '{tok}' (use e.g. big:100M)")
            i += 1
            continue

        # Explicit file/glob/dir inside a `delete` scope
        if in_delete_scope:
            plan.del_patterns.append(tok)
            i += 1
            continue

        # If not inside delete scope and looks like a real directory, hint or warn cleanly
        cand = Path(os.path.expanduser(tok))
        if tok == "." or (cand.exists() and cand.is_dir() and not plan.has_mutating_action()):
            plan.target = cand.resolve()
        else:
            plan.warnings.append(f"Unknown token '{tok}' (try `dysfunc go help`)")
        i += 1

    # If user wrote `dysfunc go delete` with no targets, warn clearly
    if plan.do_delete and not (
        plan.del_dupes
        or plan.del_corrupt
        or plan.del_junk
        or plan.del_empty_files
        or plan.del_all
        or plan.del_patterns
        or plan.del_exts
        or plan.del_older_sec is not None
        or plan.del_larger_bytes is not None
        or plan.do_prune_dirs
    ):
        plan.warnings.append("Nothing specified to delete (try: d-files, c-files, j-files, e-files, e-dirs, or a filename).")

    return plan


def _resolve_delete_targets(plan: GoPlan) -> list[Path]:
    """Resolve explicit filenames, globs, ext/age/size filters, or `all` inside plan.target."""
    root = plan.target
    matched: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        try:
            rp = p.resolve()
        except OSError:
            return
        if rp == root or rp in seen:
            return
        if rp.name in (".dysfunc_trash", ".dysfunc-history", ".dysfunc-undo.json", ".dysfunc-redo.json", "dysfunc-data"):
            return
        if ".dysfunc_trash" in rp.parts or ".dysfunc-history" in rp.parts:
            return
        if is_protected_path(rp):
            return
        seen.add(rp)
        matched.append(rp)

    # Explicit filenames or glob patterns
    for pat in plan.del_patterns:
        is_glob = any(ch in pat for ch in "*?[]")
        if is_glob:
            hits = root.rglob(pat) if plan.recursive else root.glob(pat)
            for h in hits:
                if h.exists() or h.is_symlink():
                    _add(h)
        else:
            direct = Path(os.path.expanduser(pat))
            cand = direct if direct.is_absolute() else (root / pat)
            if cand.exists() or cand.is_symlink():
                _add(cand)
            else:
                # Try case-insensitive / glob fallback inside root
                for h in root.iterdir():
                    if fnmatch.fnmatch(h.name.lower(), pat.lower()):
                        _add(h)

    # Filter-based matching (empty files, extensions, age, size, all)
    need_scan = bool(plan.del_empty_files or plan.del_exts or plan.del_older_sec is not None or plan.del_larger_bytes is not None or plan.del_all)
    if need_scan:
        now = time.time()
        walker = root.rglob("*") if plan.recursive else root.iterdir()
        for entry in walker:
            if not entry.is_file() and not entry.is_symlink():
                continue
            try:
                st = entry.lstat()
            except OSError:
                continue
            if plan.del_all:
                _add(entry)
                continue
            if plan.del_empty_files and entry.is_file() and st.st_size == 0:
                _add(entry)
            if plan.del_exts and entry.suffix.lower() in plan.del_exts:
                _add(entry)
            if plan.del_older_sec is not None and (now - st.st_mtime) >= plan.del_older_sec:
                _add(entry)
            if plan.del_larger_bytes is not None and st.st_size >= plan.del_larger_bytes:
                _add(entry)

    return matched


def _remove_explicit_targets(
    targets: list[Path],
    root: Path,
    undo_log: UndoLog,
    *,
    permanent: bool,
) -> tuple[int, int]:
    """Quarantine or permanently remove explicit target paths with undo support."""
    removed = 0
    freed = 0
    trash_dir = root / ".dysfunc_trash"
    for p in targets:
        try:
            size = p.lstat().st_size if (p.is_file() or p.is_symlink()) else 0
            if permanent:
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                else:
                    p.unlink()
            else:
                trash_dir.mkdir(parents=True, exist_ok=True)
                dest = trash_dir / p.name
                idx = 1
                while dest.exists() or dest.is_symlink():
                    dest = trash_dir / f"{p.stem}_{idx}{p.suffix}"
                    idx += 1
                shutil.move(str(p), str(dest))
                undo_log.record("quarantine", src=p, dst=dest, prev_size=size, new_size=size, note="go delete")
            removed += 1
            freed += max(0, size)
        except OSError:
            continue
    return removed, freed


def execute_go_plan(plan: GoPlan, style: Style | None = None) -> tuple[bool, dict[str, object]]:
    """Preview (if needed), confirm (unless `x`), and execute a GoPlan in one clean sweep."""
    st = style or Style(enabled=False)
    root = plan.target

    if not root.exists() or not root.is_dir():
        msg = f"Directory not found: {root}"
        print(f"\n  {st.red('!')} {msg}")
        return False, {"error": msg}

    if is_protected_path(root):
        msg = f"Refusing protected system path: {root}"
        print(f"\n  {st.bright_red('!')} {msg}")
        return False, {"error": msg}

    for warn in plan.warnings:
        print(f"  {st.yellow('!')} {warn}")

    steps = plan.describe_steps()
    if not steps:
        msg = "No actions matched. Try `dysfunc go help` or `dysfunc go aliases`."
        print(f"\n  {st.yellow('!')} {msg}")
        return False, {"error": msg}

    # Immediate undo / redo
    if plan.do_undo:
        if plan.dry_run:
            res = rollback_last_run(root, dry_run=True)
            print(f"  {st.bright_yellow('[DRY-RUN]')} Would restore {res.restored} item(s).")
            return True, {"undone": res.restored, "dry_run": True}
        if not plan.auto_yes and not confirm(f"Undo last DysFunction run in {root}?", st, default=False):
            return False, {"aborted": True}
        res = rollback_last_run(root, dry_run=False)
        print(f"  {st.bright_green('✓')} Restored {res.restored} item(s) ({res.skipped} skipped).")
        return res.manifest_found, {"undone": res.restored}

    if plan.do_redo:
        if plan.dry_run:
            res = redo_last_undo(root, dry_run=True)
            print(f"  {st.bright_yellow('[DRY-RUN]')} Would redo {res.restored} item(s).")
            return True, {"redone": res.restored, "dry_run": True}
        if not plan.auto_yes and not confirm(f"Redo last undone run in {root}?", st, default=True):
            return False, {"aborted": True}
        res = redo_last_undo(root, dry_run=False)
        print(f"  {st.bright_green('✓')} Redone {res.restored} item(s) ({res.skipped} skipped).")
        return res.manifest_found, {"redone": res.restored}

    # Gather plan preview
    with Spinner("Building go plan...", style=st):
        index = fast_scan(root, include_hidden=False)
        declutter_plan = None
        if plan.del_dupes or plan.del_corrupt or plan.del_junk:
            d_opts = DeclutterOptions(
                same_folder_duplicates=plan.del_dupes,
                cross_folder_duplicates=(plan.del_dupes and plan.global_dupes),
                content_hash_duplicates=(plan.del_dupes and plan.hash_dupes),
                detect_corrupted=plan.del_corrupt,
                include_junk=plan.del_junk,
                safe_quarantine=(not plan.permanent),
            )
            declutter_plan = analyze_declutter(index, d_opts)
        explicit_targets = _resolve_delete_targets(plan) if plan.do_delete else []

        org_plan = None
        if plan.sort_mode:
            if plan.sort_mode == "type":
                org_plan = plan_sort_by_type(root, recursive=plan.recursive)
            elif plan.sort_mode == "date":
                org_plan = plan_sort_by_date(root, recursive=plan.recursive)
            elif plan.sort_mode == "alpha":
                org_plan = plan_sort_alphabetical(root)
            elif plan.sort_mode == "number":
                org_plan = plan_smart_sequence(root, mode="append", recursive=plan.recursive)
            elif plan.sort_mode == "music":
                org_plan = plan_music_order(root)
        elif plan.number_mode:
            if plan.number_mode == "id3":
                org_plan = plan_music_order(root)
            else:
                org_plan = plan_smart_sequence(root, mode=plan.number_mode, recursive=plan.recursive)

        name_ops = find_ugly_names(root) if plan.do_clean_names else []
        empties = find_empty_folders(root) if plan.do_prune_dirs else []

    cat_count = len(declutter_plan.items) if declutter_plan else 0
    rows: list[tuple[str, str]] = [
        ("Folder", str(root)),
        ("Chain", " → ".join(steps)),
        ("Mode", "DRY-RUN (no changes)" if plan.dry_run else ("FAST EXECUTE (x)" if plan.auto_yes else "Confirm first")),
    ]
    if plan.do_delete:
        del_mode = "PERMANENT" if plan.permanent else "quarantine (.dysfunc_trash)"
        rows.append(("Delete targets", f"{cat_count + len(explicit_targets)} item(s) ({del_mode})"))
    if org_plan is not None:
        rows.append(("Organize ops", f"{len(org_plan.ops)} move/rename op(s)"))
    if plan.do_clean_names:
        rows.append(("Filename polish", f"{len(name_ops)} rename(s)"))
    if plan.do_prune_dirs:
        rows.append(("Empty dirs", f"{len(empties)} to prune"))

    print(render_step_progress(st, 1, 2, "DYSFUNC GO · PLAN", f"{len(steps)} step(s) queued"))
    print(render_info_box(st, "Go Execution Plan", rows, accent="yellow" if plan.dry_run else "cyan"))

    stats: dict[str, object] = {
        "target": str(root),
        "steps": steps,
        "deleted": 0,
        "bytes_freed": 0,
        "organized": 0,
        "cleaned_names": 0,
        "pruned_dirs": 0,
        "playlists": 0,
        "dry_run": plan.dry_run,
    }

    if plan.dry_run:
        if plan.do_stats:
            cats, _big = build_storage_snapshot(index, top_n=5)
            for cat, cnt, sz in cats:
                print(f"    {cat:<10} {cnt:>5} files  {format_bytes(sz):>9}")
        print(f"\n  {st.bright_yellow('[DRY-RUN]')} Preview complete — zero files modified.\n")
        return True, stats

    if not plan.auto_yes and plan.has_mutating_action():
        if not confirm(f"Run this `dysfunc go` chain ({len(steps)} step(s))?", st, default=True):
            print(f"  {st.dim('Cancelled — folder untouched.')}\n")
            stats["aborted"] = True
            return False, stats

    print(render_step_progress(st, 2, 2, "DYSFUNC GO · RUNNING", "Executing safely in one sweep"))
    undo_log = UndoLog(root=root)

    # 1. Delete categories & explicit targets
    total_del = 0
    total_freed = 0
    if declutter_plan and declutter_plan.items:
        d_res = apply_declutter(root, declutter_plan, safe_quarantine=(not plan.permanent), undo_log=undo_log, dry_run=False)
        cnt = d_res.quarantined or d_res.removed
        total_del += cnt
        total_freed += d_res.bytes_freed
    if explicit_targets:
        cnt, freed = _remove_explicit_targets(explicit_targets, root, undo_log, permanent=plan.permanent)
        total_del += cnt
        total_freed += freed
    if total_del:
        stats["deleted"] = total_del
        stats["bytes_freed"] = total_freed
        verb = "Deleted permanently" if plan.permanent else "Quarantined"
        print(f"  {st.bright_green('✓')} {verb} {total_del} item(s) ({format_bytes(total_freed)})")
    elif plan.do_delete:
        print(f"  {st.dim('• Nothing matched your delete targets.')}")

    # 2. Sort / Number
    if org_plan and org_plan.ops:
        o_res = apply_organize(org_plan, undo_log=undo_log, dry_run=False)
        stats["organized"] = o_res.applied
        print(f"  {st.bright_green('✓')} Organized {o_res.applied} item(s)")

    # 3. Clean filenames (re-scan after moves to avoid stale paths)
    if plan.do_clean_names:
        fresh_names = find_ugly_names(root)
        if fresh_names:
            cnt, _ = apply_rename_doctor(fresh_names, undo_log=undo_log)
            stats["cleaned_names"] = cnt
            print(f"  {st.bright_green('✓')} Sanitized {cnt} filename(s) (FAT32/Windows-safe)")

    # 4. Prune empty directories (re-scan after moves/deletes)
    if plan.do_prune_dirs:
        fresh_empties = find_empty_folders(root)
        if fresh_empties:
            cnt, _ = sweep_empty_folders(fresh_empties)
            stats["pruned_dirs"] = cnt
            print(f"  {st.bright_green('✓')} Pruned {cnt} empty folder(s)")

    # 5. Playlist (.m3u)
    if plan.do_m3u:
        m_folders = find_music_folders(root)
        if m_folders:
            cnt, _ = generate_m3u_playlists(m_folders)
            stats["playlists"] = cnt
            print(f"  {st.bright_green('✓')} Generated {cnt} playlist.m3u file(s)")

    # 6. Undo receipt
    undo_path: Path | None = None
    if undo_log.has_actions:
        undo_path = undo_log.save()
        stats["undo_path"] = str(undo_path)

    # 7. Stats / Report
    if plan.do_stats or plan.do_report:
        final_index = fast_scan(root, include_hidden=False)
        categories, biggest = build_storage_snapshot(final_index, top_n=8)
        if plan.do_stats:
            print(f"\n  {st.bold('Storage Summary')} ({format_bytes(final_index.total_size)} · {len(final_index.files)} files)")
            for cat, cnt, sz in categories:
                print(f"    {cat:<10} {cnt:>5} files  {format_bytes(sz):>9}")
        if plan.do_report:
            lines = [
                f"Go chain: {' -> '.join(steps)}",
                f"Deleted/quarantined: {total_del} ({format_bytes(total_freed)})",
                f"Organized ops: {stats['organized']}",
                f"Filenames sanitized: {stats['cleaned_names']}",
                f"Empty dirs pruned: {stats['pruned_dirs']}",
                f"Playlists created: {stats['playlists']}",
            ]
            rep_path = write_summary_report(root, lines, categories, biggest)
            if rep_path:
                stats["report_path"] = str(rep_path)
                print(f"  {st.bright_green('✓')} Report saved: {rep_path.parent.name}/{rep_path.name}")

    done_rows = [
        ("Deleted/quarantined", f"{total_del} ({format_bytes(total_freed)})"),
        ("Organized", f"{stats['organized']} op(s)"),
        ("Names polished", str(stats["cleaned_names"])),
        ("Empty dirs pruned", str(stats["pruned_dirs"])),
    ]
    if stats["playlists"]:
        done_rows.append(("Playlists created", f"{stats['playlists']} playlist.m3u"))
    if undo_path:
        done_rows.append(("Undo command", f'dysfunc undo "{root}"'))
    print(render_info_box(st, "Go Complete ✓", done_rows, accent="bright_green"))
    return True, stats


def render_go_help(style: Style) -> str:
    """Compact cheat sheet for `dysfunc go`."""
    save_ex = 'dysfunc go save cleanall "delete j-files d-files sort type clean"'
    lines = [
        "",
        f"  {style.bright_cyan(style.bold('dysfunc go'))} {style.dim('— customizable one-sweep command chains')}",
        f"  {style.dim('─' * 68)}",
        "",
        f"  {style.bold('Examples:')}",
        f"    {style.cyan('dysfunc go delete d-files x')}                        Quarantine duplicates immediately",
        f"    {style.cyan('dysfunc go delete report.txt d-files x')}             Delete file + dupes in one go",
        f"    {style.cyan('dysfunc go in ~/Downloads delete j-files d-files hash sort type clean x')}",
        f"    {style.cyan('dysfunc go delete *.tmp old:30d big:50M e-dirs x')}   Custom filters + empty dirs",
        f"    {style.cyan('dysfunc go delete d-files perm x')}                   Permanent delete (skip trash)",
        f"    {style.cyan('dysfunc go tidy x')}                                  Run built-in 'tidy' shortcut",
        f"    {style.cyan(save_ex)}",
        f"    {style.cyan('dysfunc go aliases')}                                 List built-in + your shortcuts",
        "",
        f"  {style.bold('Tokens & Shorthands:')}",
    ]
    for tok, desc in GO_TOKEN_GUIDE:
        lines.append(f"    {style.cyan(f'{tok:<20}')} {style.dim(desc)}")
    lines.append("")
    return "\n".join(lines)


def handle_go_management(tokens: list[str], style: Style) -> int | None:
    """
    Handle `dysfunc go help | aliases | save <name> <chain> | drop <name>`.
    Returns exit code int if handled, or None to proceed with running a `go` chain.
    """
    if not tokens or tokens[0].lower() in ("help", "-h", "--help"):
        print(render_go_help(style))
        return 0

    head = tokens[0].lower()
    cfg = load_config()

    if head in ("aliases", "presets", "list"):
        print(f"\n  {style.bold('Built-in `dysfunc go` shortcuts:')}")
        for name, body in BUILTIN_GO_ALIASES.items():
            overridden = style.dim(" (overridden by you)") if name in cfg.go_aliases else ""
            print(f"    {style.cyan(f'{name:<12}')} {body}{overridden}")
        print(f"\n  {style.bold('Your custom shortcuts:')}")
        if not cfg.go_aliases:
            tip_msg = 'None yet. Add one with: dysfunc go save myrun "delete j-files d-files clean"'
            print(f"    {style.dim(tip_msg)}")
        else:
            for name, body in sorted(cfg.go_aliases.items()):
                print(f"    {style.bright_green(f'{name:<12}')} {body}")
        print("")
        return 0

    if head == "save":
        if len(tokens) < 3:
            print(f"\n  {style.yellow('!')} Usage: dysfunc go save <name> \"<command chain>\"\n")
            return 1
        name = tokens[1].strip().lower()
        if not name.replace("-", "").replace("_", "").isalnum():
            print(f"\n  {style.red('!')} Shortcut name must be letters, numbers, '-' or '_'.\n")
            return 1
        chain = " ".join(tokens[2:]).strip()
        if not chain:
            print(f"\n  {style.red('!')} Shortcut body cannot be empty.\n")
            return 1
        cfg.go_aliases[name] = chain
        save_config(cfg)
        print(f"\n  {style.bright_green('✓')} Saved shortcut {style.cyan(name)} → {chain}")
        print(f"    Run it anytime with: {style.cyan(f'dysfunc go {name} x')}\n")
        return 0

    if head in ("drop", "remove", "unset"):
        if len(tokens) < 2:
            print(f"\n  {style.yellow('!')} Usage: dysfunc go drop <name>\n")
            return 1
        name = tokens[1].strip().lower()
        if name not in cfg.go_aliases:
            print(f"\n  {style.yellow('!')} Custom shortcut '{name}' not found.\n")
            return 1
        cfg.go_aliases.pop(name, None)
        save_config(cfg)
        print(f"\n  {style.bright_green('✓')} Removed custom shortcut '{name}'.\n")
        return 0

    return None
