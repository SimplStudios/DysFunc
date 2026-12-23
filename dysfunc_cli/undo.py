"""Undo & Redo manifest tracking (.dysfunc-undo.json / .dysfunc-redo.json) with size diffs & Timeshift guard."""

from __future__ import annotations

import json
import os
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import __version__
from .platform_check import backup_tool_note, is_protected_path
from .utils import format_bytes


UNDO_FILENAME = ".dysfunc-undo.json"
REDO_FILENAME = ".dysfunc-redo.json"
HISTORY_DIRNAME = ".dysfunc-history"
TRASH_DIRNAME = ".dysfunc_trash"
TIMESHIFT_NOTE = backup_tool_note()


def _safe_size(path: Path) -> int | None:
    try:
        if path.is_symlink():
            return 0
        if path.is_file():
            return path.stat().st_size
    except OSError:
        return None
    return None


def format_size_delta(prev_size: int | None, new_size: int | None) -> str:
    """Human-readable before -> after file size summary."""
    if prev_size is None and new_size is None:
        return "size n/a"
    if prev_size is None:
        return f"new → {format_bytes(new_size or 0)}"
    if new_size is None:
        return f"{format_bytes(prev_size)} → removed"
    delta = new_size - prev_size
    sign = "+" if delta > 0 else ""
    if delta == 0:
        return f"{format_bytes(prev_size)} → {format_bytes(new_size)} (unchanged)"
    return f"{format_bytes(prev_size)} → {format_bytes(new_size)} ({sign}{format_bytes(delta)})"


def save_history_blob(root: Path, data: bytes, hint: str = "blob") -> str:
    """Persist an exact byte snapshot inside `<root>/.dysfunc-history/` for edit/metadata Undo/Redo."""
    hdir = root / HISTORY_DIRNAME
    hdir.mkdir(parents=True, exist_ok=True)
    safe_hint = "".join(c if c.isalnum() or c in "-_." else "_" for c in hint)[:40]
    snap = hdir / f"{uuid.uuid4().hex[:10]}_{safe_hint}"
    snap.write_bytes(data)
    return str(snap)


@dataclass
class UndoAction:
    kind: str  # "rename", "move", "quarantine", "create", "edit", "metadata", "mkdir"
    src: str
    dst: str = ""
    timestamp: str = ""
    prev_size: int | None = None
    new_size: int | None = None
    backup_before: str = ""
    backup_after: str = ""
    meta_before: dict[str, Any] = field(default_factory=dict)
    meta_after: dict[str, Any] = field(default_factory=dict)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "src": self.src,
            "dst": self.dst,
            "timestamp": self.timestamp or datetime.now().isoformat(timespec="seconds"),
            "prev_size": self.prev_size,
            "new_size": self.new_size,
            "size_summary": format_size_delta(self.prev_size, self.new_size),
            "backup_before": self.backup_before,
            "backup_after": self.backup_after,
            "meta_before": self.meta_before,
            "meta_after": self.meta_after,
            "note": self.note,
        }


@dataclass
class UndoLog:
    root: Path
    actions: list[UndoAction] = field(default_factory=list)
    system_warnings: list[str] = field(default_factory=list)

    def _guard_system_path(self, path: Path) -> bool:
        if is_protected_path(path):
            msg = f"'{path}' is a protected Linux system path. {TIMESHIFT_NOTE}"
            if msg not in self.system_warnings:
                self.system_warnings.append(msg)
            return True
        return False

    def record(
        self,
        kind: str,
        src: Path,
        dst: Path,
        prev_size: int | None = None,
        new_size: int | None = None,
        note: str = "",
    ) -> None:
        if self._guard_system_path(src) or self._guard_system_path(dst):
            return
        p_sz = prev_size if prev_size is not None else _safe_size(dst if dst.exists() else src)
        n_sz = new_size if new_size is not None else _safe_size(dst)
        self.actions.append(
            UndoAction(
                kind=kind,
                src=str(src),
                dst=str(dst),
                timestamp=datetime.now().isoformat(timespec="seconds"),
                prev_size=p_sz,
                new_size=n_sz,
                note=note,
            )
        )

    def record_create(self, path: Path, new_size: int, note: str = "") -> None:
        if self._guard_system_path(path):
            return
        self.actions.append(
            UndoAction(
                kind="create",
                src="",
                dst=str(path),
                timestamp=datetime.now().isoformat(timespec="seconds"),
                prev_size=None,
                new_size=new_size,
                note=note,
            )
        )

    def record_mkdir(self, path: Path, note: str = "") -> None:
        if self._guard_system_path(path):
            return
        self.actions.append(
            UndoAction(
                kind="mkdir",
                src="",
                dst=str(path),
                timestamp=datetime.now().isoformat(timespec="seconds"),
                note=note,
            )
        )

    def record_rmdir(self, path: Path, note: str = "") -> None:
        if self._guard_system_path(path):
            return
        self.actions.append(
            UndoAction(
                kind="rmdir",
                src=str(path),
                dst="",
                timestamp=datetime.now().isoformat(timespec="seconds"),
                note=note,
            )
        )

    def record_edit(
        self,
        path: Path,
        prev_bytes: bytes,
        new_bytes: bytes,
        note: str = "",
    ) -> None:
        if self._guard_system_path(path):
            return
        before_snap = save_history_blob(self.root, prev_bytes, f"before_{path.name}")
        after_snap = save_history_blob(self.root, new_bytes, f"after_{path.name}")
        self.actions.append(
            UndoAction(
                kind="edit",
                src=str(path),
                dst=str(path),
                timestamp=datetime.now().isoformat(timespec="seconds"),
                prev_size=len(prev_bytes),
                new_size=len(new_bytes),
                backup_before=before_snap,
                backup_after=after_snap,
                note=note,
            )
        )

    def record_metadata(
        self,
        path: Path,
        meta_before: dict[str, Any],
        meta_after: dict[str, Any],
        prev_bytes: bytes | None = None,
        new_bytes: bytes | None = None,
        prev_size: int | None = None,
        new_size: int | None = None,
        note: str = "",
    ) -> None:
        if self._guard_system_path(path):
            return
        b_before = save_history_blob(self.root, prev_bytes, f"meta_before_{path.name}") if prev_bytes is not None else ""
        b_after = save_history_blob(self.root, new_bytes, f"meta_after_{path.name}") if new_bytes is not None else ""
        self.actions.append(
            UndoAction(
                kind="metadata",
                src=str(path),
                dst=str(path),
                timestamp=datetime.now().isoformat(timespec="seconds"),
                prev_size=prev_size if prev_size is not None else meta_before.get("size"),
                new_size=new_size if new_size is not None else meta_after.get("size"),
                backup_before=b_before,
                backup_after=b_after,
                meta_before=meta_before,
                meta_after=meta_after,
                note=note,
            )
        )

    @property
    def has_actions(self) -> bool:
        return bool(self.actions)

    def save(self, retention_days: int | None = None, *, merge_existing: bool = False) -> Path | None:
        """Persist `.dysfunc-undo.json` with retention metadata (default 3 days from config)."""
        if not self.actions and not self.system_warnings:
            return None
        from .config import load_config, register_job
        if retention_days is None:
            retention_days = load_config().retention_days

        now = datetime.now()
        expires_at = (now + timedelta(days=retention_days)).isoformat(timespec="seconds") if retention_days > 0 else ""

        manifest_path = self.root / UNDO_FILENAME
        merged_actions = [a.to_dict() for a in self.actions]
        merged_warnings = list(self.system_warnings)
        if merge_existing and manifest_path.exists():
            try:
                prev_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(prev_data, dict):
                    prev_actions = prev_data.get("actions", [])
                    if isinstance(prev_actions, list):
                        merged_actions = list(prev_actions) + merged_actions
                    prev_warns = prev_data.get("system_warnings", [])
                    if isinstance(prev_warns, list):
                        for w in prev_warns:
                            ws = str(w)
                            if ws not in merged_warnings:
                                merged_warnings.insert(0, ws)
            except (OSError, json.JSONDecodeError):
                pass
        payload = {
            "app": "DysFunc",
            "version": __version__,
            "root": str(self.root),
            "created_at": now.isoformat(timespec="seconds"),
            "retention_days": retention_days,
            "expires_at": expires_at,
            "system_warnings": merged_warnings,
            "actions": merged_actions,
        }
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            # A fresh action invalidates any stale redo branch
            redo_path = self.root / REDO_FILENAME
            if redo_path.exists():
                try:
                    redo_path.unlink()
                except OSError:
                    pass
            try:
                register_job(self.root, len(merged_actions), retention_days, has_redo=False)
            except OSError:
                pass
            return manifest_path
        except OSError:
            return None


@dataclass
class UndoResult:
    restored: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    details: list[str] = field(default_factory=list)
    system_warnings: list[str] = field(default_factory=list)
    manifest_found: bool = False
    redo_saved: bool = False


def load_receipt(root: Path, which: str = "undo") -> dict[str, Any] | None:
    """Load `.dysfunc-undo.json` or `.dysfunc-redo.json` if present."""
    fname = UNDO_FILENAME if which == "undo" else REDO_FILENAME
    p = root / fname
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _apply_meta_snapshot(path: Path, meta: dict[str, Any]) -> None:
    if not meta or not (path.exists() or path.is_symlink()):
        return
    if "mode" in meta and meta["mode"]:
        try:
            m_str = str(meta["mode"])
            mode_val = int(m_str[2:], 8) if m_str.startswith("0o") else int(m_str, 8)
            os.chmod(path, mode_val)
        except (OSError, ValueError):
            pass
    if "mtime" in meta and "atime" in meta:
        try:
            os.utime(path, (float(meta["atime"]), float(meta["mtime"])))
        except (OSError, ValueError, TypeError):
            pass


def _cleanup_empty_dirs(root: Path, dirname: str) -> None:
    target = root / dirname
    if not target.exists() or not target.is_dir():
        return
    try:
        for sub in sorted(target.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if sub.is_dir():
                try:
                    sub.rmdir()
                except OSError:
                    pass
        target.rmdir()
    except OSError:
        pass


def rollback_last_run(root: Path, dry_run: bool = False) -> UndoResult:
    """
    Reverse every action recorded in `.dysfunc-undo.json` in exact LIFO order,
    and write `.dysfunc-redo.json` so the user can re-apply changes if desired.
    Refuses to roll back protected Linux system paths (advises Timeshift).
    """
    result = UndoResult()
    manifest_path = root / UNDO_FILENAME
    if not manifest_path.exists():
        return result

    result.manifest_found = True
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        raw_actions = data.get("actions", [])
        sys_warns = data.get("system_warnings", [])
        if isinstance(sys_warns, list):
            result.system_warnings.extend(str(w) for w in sys_warns)
    except (OSError, json.JSONDecodeError) as exc:
        result.errors.append(f"Couldn't read undo manifest: {exc}")
        return result

    if not isinstance(raw_actions, list):
        result.errors.append("Undo manifest format looks damaged.")
        return result

    redo_actions: list[dict[str, Any]] = []

    for entry in reversed(raw_actions):
        if not isinstance(entry, dict):
            result.skipped += 1
            continue
        kind = str(entry.get("kind", "move"))
        src_str = str(entry.get("src", ""))
        dst_str = str(entry.get("dst", ""))
        prev_size = entry.get("prev_size")
        new_size = entry.get("new_size")

        # Never attempt undo on protected Linux system paths
        for check_p in (src_str, dst_str):
            if check_p and is_protected_path(Path(check_p)):
                msg = f"Skipped protected system path '{check_p}'. {TIMESHIFT_NOTE}"
                result.system_warnings.append(msg)
                result.skipped += 1
                check_p = "__BLOCKED__"
                break
        else:
            check_p = ""
        if check_p == "__BLOCKED__":
            continue

        try:
            if kind == "create":
                created = Path(dst_str)
                if not created.exists() and not created.is_symlink():
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would remove created {created.name} ({format_size_delta(new_size, None)})")
                    continue
                parked_dir = root / HISTORY_DIRNAME
                parked_dir.mkdir(parents=True, exist_ok=True)
                parked = parked_dir / f"undone_{uuid.uuid4().hex[:8]}_{created.name}"
                shutil.move(str(created), str(parked))
                r_entry = dict(entry)
                r_entry["backup_after"] = str(parked)
                redo_actions.append(r_entry)
                result.restored += 1
                result.details.append(f"undid create {created.name} ({format_size_delta(new_size, None)})")

            elif kind == "mkdir":
                created_dir = Path(dst_str)
                if not created_dir.exists() or not created_dir.is_dir():
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would remove empty dir {created_dir.name}/")
                    continue
                try:
                    created_dir.rmdir()
                    redo_actions.append(dict(entry))
                    result.restored += 1
                    result.details.append(f"removed created dir {created_dir.name}/")
                except OSError:
                    result.errors.append(f"Couldn't remove {created_dir.name}/ (not empty)")
                    result.skipped += 1

            elif kind == "rmdir":
                removed_dir = Path(src_str)
                if removed_dir.exists():
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would restore removed dir {removed_dir.name}/")
                    continue
                removed_dir.mkdir(parents=True, exist_ok=True)
                redo_actions.append(dict(entry))
                result.restored += 1
                result.details.append(f"restored removed dir {removed_dir.name}/")

            elif kind == "edit":
                target = Path(src_str or dst_str)
                snap_before = Path(str(entry.get("backup_before", "")))
                if not snap_before.exists():
                    result.errors.append(f"Missing undo snapshot for {target.name}")
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would revert {target.name} ({format_size_delta(new_size, prev_size)})")
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                cur_bytes = target.read_bytes() if target.exists() else b""
                prev_bytes = snap_before.read_bytes()
                target.write_bytes(prev_bytes)
                r_entry = dict(entry)
                if not r_entry.get("backup_after") or not Path(str(r_entry["backup_after"])).exists():
                    r_entry["backup_after"] = save_history_blob(root, cur_bytes, f"after_{target.name}")
                redo_actions.append(r_entry)
                result.restored += 1
                result.details.append(f"reverted {target.name} ({format_size_delta(new_size, prev_size)})")

            elif kind == "metadata":
                target = Path(src_str or dst_str)
                if not (target.exists() or target.is_symlink()):
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would restore metadata on {target.name} ({format_size_delta(new_size, prev_size)})")
                    continue
                b_before = str(entry.get("backup_before", ""))
                if b_before and Path(b_before).exists():
                    target.write_bytes(Path(b_before).read_bytes())
                _apply_meta_snapshot(target, entry.get("meta_before") or {})
                redo_actions.append(dict(entry))
                result.restored += 1
                result.details.append(f"restored metadata on {target.name} ({format_size_delta(new_size, prev_size)})")

            else:  # rename, move, quarantine
                if not src_str or not dst_str:
                    result.skipped += 1
                    continue
                original = Path(src_str)
                current = Path(dst_str)
                if not (current.exists() or current.is_symlink()):
                    result.skipped += 1
                    continue
                if original.exists() or original.is_symlink():
                    result.errors.append(f"Skipped restoring {original.name} (something already exists there)")
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would restore {original.name} ({format_size_delta(new_size, prev_size)})")
                    continue
                original.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(current), str(original))
                redo_actions.append(dict(entry))
                result.restored += 1
                result.details.append(f"restored {original.name} ({format_size_delta(prev_size, new_size)})")

        except OSError as exc:
            result.errors.append(f"Failed to undo {Path(dst_str or src_str).name}: {exc}")

    if not dry_run:
        _cleanup_empty_dirs(root, TRASH_DIRNAME)
        if redo_actions:
            # Store redo in forward chronological order so re-apply runs in original sequence
            redo_actions.reverse()
            redo_path = root / REDO_FILENAME
            redo_payload = {
                "app": "DysFunc",
                "version": __version__,
                "root": str(root),
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "retention_days": data.get("retention_days", 3),
                "expires_at": data.get("expires_at", ""),
                "system_warnings": result.system_warnings,
                "actions": redo_actions,
            }
            try:
                redo_path.write_text(json.dumps(redo_payload, indent=2), encoding="utf-8")
                result.redo_saved = True
                from .config import register_job
                register_job(root, len(redo_actions), int(data.get("retention_days", 3)), has_redo=True)
            except OSError:
                pass
        if result.restored > 0 and not result.errors:
            try:
                manifest_path.unlink()
            except OSError:
                pass

    return result


def redo_last_undo(root: Path, dry_run: bool = False) -> UndoResult:
    """
    Re-apply every undone action recorded in `.dysfunc-redo.json` in forward order,
    writing `.dysfunc-undo.json` back so the user can undo again anytime.
    """
    result = UndoResult()
    redo_path = root / REDO_FILENAME
    if not redo_path.exists():
        return result

    result.manifest_found = True
    try:
        data = json.loads(redo_path.read_text(encoding="utf-8"))
        raw_actions = data.get("actions", [])
    except (OSError, json.JSONDecodeError) as exc:
        result.errors.append(f"Couldn't read redo manifest: {exc}")
        return result

    if not isinstance(raw_actions, list):
        result.errors.append("Redo manifest format looks damaged.")
        return result

    re_undo_actions: list[dict[str, Any]] = []

    for entry in raw_actions:
        if not isinstance(entry, dict):
            result.skipped += 1
            continue
        kind = str(entry.get("kind", "move"))
        src_str = str(entry.get("src", ""))
        dst_str = str(entry.get("dst", ""))
        prev_size = entry.get("prev_size")
        new_size = entry.get("new_size")

        for check_p in (src_str, dst_str):
            if check_p and is_protected_path(Path(check_p)):
                result.system_warnings.append(f"Skipped protected system path '{check_p}'. {TIMESHIFT_NOTE}")
                result.skipped += 1
                check_p = "__BLOCKED__"
                break
        else:
            check_p = ""
        if check_p == "__BLOCKED__":
            continue

        try:
            if kind == "create":
                parked = Path(str(entry.get("backup_after", "")))
                dest = Path(dst_str)
                if not parked.exists():
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would re-create {dest.name} ({format_size_delta(None, new_size)})")
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(parked), str(dest))
                re_undo_actions.append(dict(entry))
                result.restored += 1
                result.details.append(f"re-created {dest.name} ({format_size_delta(None, new_size)})")

            elif kind == "mkdir":
                dest_dir = Path(dst_str)
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would re-create dir {dest_dir.name}/")
                    continue
                dest_dir.mkdir(parents=True, exist_ok=True)
                re_undo_actions.append(dict(entry))
                result.restored += 1
                result.details.append(f"re-created dir {dest_dir.name}/")

            elif kind == "rmdir":
                target_dir = Path(src_str)
                if not target_dir.exists() or not target_dir.is_dir():
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would re-remove empty dir {target_dir.name}/")
                    continue
                try:
                    target_dir.rmdir()
                    re_undo_actions.append(dict(entry))
                    result.restored += 1
                    result.details.append(f"re-removed empty dir {target_dir.name}/")
                except OSError:
                    result.errors.append(f"Couldn't re-remove {target_dir.name}/ (not empty)")
                    result.skipped += 1

            elif kind == "edit":
                target = Path(src_str or dst_str)
                snap_after = Path(str(entry.get("backup_after", "")))
                if not snap_after.exists():
                    result.errors.append(f"Missing redo snapshot for {target.name}")
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would re-apply edit to {target.name} ({format_size_delta(prev_size, new_size)})")
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(snap_after.read_bytes())
                re_undo_actions.append(dict(entry))
                result.restored += 1
                result.details.append(f"re-applied edit to {target.name} ({format_size_delta(prev_size, new_size)})")

            elif kind == "metadata":
                target = Path(src_str or dst_str)
                if not (target.exists() or target.is_symlink()):
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would re-apply metadata on {target.name} ({format_size_delta(prev_size, new_size)})")
                    continue
                b_after = str(entry.get("backup_after", ""))
                if b_after and Path(b_after).exists():
                    target.write_bytes(Path(b_after).read_bytes())
                _apply_meta_snapshot(target, entry.get("meta_after") or {})
                re_undo_actions.append(dict(entry))
                result.restored += 1
                result.details.append(f"re-applied metadata on {target.name} ({format_size_delta(prev_size, new_size)})")

            else:  # rename, move, quarantine
                original = Path(src_str)
                dest = Path(dst_str)
                if not (original.exists() or original.is_symlink()):
                    result.skipped += 1
                    continue
                if dest.exists() or dest.is_symlink():
                    result.errors.append(f"Skipped redoing {dest.name} (something already exists there)")
                    result.skipped += 1
                    continue
                if dry_run:
                    result.restored += 1
                    result.details.append(f"would re-move {original.name} → {dest.name} ({format_size_delta(prev_size, new_size)})")
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(original), str(dest))
                re_undo_actions.append(dict(entry))
                result.restored += 1
                result.details.append(f"re-applied {original.name} → {dest.name} ({format_size_delta(prev_size, new_size)})")

        except OSError as exc:
            result.errors.append(f"Failed to redo {Path(dst_str or src_str).name}: {exc}")

    if not dry_run:
        if re_undo_actions:
            undo_path = root / UNDO_FILENAME
            undo_payload = {
                "app": "DysFunc",
                "version": __version__,
                "root": str(root),
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "retention_days": data.get("retention_days", 3),
                "expires_at": data.get("expires_at", ""),
                "system_warnings": result.system_warnings,
                "actions": re_undo_actions,
            }
            try:
                undo_path.write_text(json.dumps(undo_payload, indent=2), encoding="utf-8")
                from .config import register_job
                register_job(root, len(re_undo_actions), int(data.get("retention_days", 3)), has_redo=False)
            except OSError:
                pass
        if result.restored > 0 and not result.errors:
            try:
                redo_path.unlink()
            except OSError:
                pass

    return result


def list_quarantine(root: Path) -> list[tuple[Path, int]]:
    trash_dir = root / TRASH_DIRNAME
    if not trash_dir.exists() or not trash_dir.is_dir():
        return []
    found: list[tuple[Path, int]] = []
    for p in sorted(trash_dir.rglob("*")):
        if p.is_file() or p.is_symlink():
            try:
                sz = 0 if p.is_symlink() else p.stat().st_size
            except OSError:
                sz = 0
            found.append((p, sz))
    return found


def purge_quarantine(root: Path) -> tuple[int, int]:
    items = list_quarantine(root)
    count = len(items)
    freed = sum(sz for _, sz in items)
    trash_dir = root / TRASH_DIRNAME
    if trash_dir.exists():
        shutil.rmtree(trash_dir, ignore_errors=True)
    return count, freed
