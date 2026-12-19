"""Undo manifest tracking and safe rollback for DysFunc actions."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


UNDO_FILENAME = ".dysfunc-undo.json"
TRASH_DIRNAME = ".dysfunc_trash"


@dataclass
class UndoAction:
    kind: str  # "rename", "move", "quarantine"
    src: str
    dst: str
    timestamp: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "src": self.src,
            "dst": self.dst,
            "timestamp": self.timestamp or datetime.now().isoformat(timespec="seconds"),
        }


@dataclass
class UndoLog:
    root: Path
    actions: list[UndoAction] = field(default_factory=list)

    def record(self, kind: str, src: Path, dst: Path) -> None:
        self.actions.append(
            UndoAction(
                kind=kind,
                src=str(src),
                dst=str(dst),
                timestamp=datetime.now().isoformat(timespec="seconds"),
            )
        )

    @property
    def has_actions(self) -> bool:
        return bool(self.actions)

    def save(self) -> Path | None:
        """Persist the undo manifest into the cleaned root directory."""
        if not self.actions:
            return None
        manifest_path = self.root / UNDO_FILENAME
        payload = {
            "app": "DysFunc",
            "version": "1.0.0",
            "root": str(self.root),
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "actions": [a.to_dict() for a in self.actions],
        }
        try:
            manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return manifest_path
        except OSError:
            return None


@dataclass
class UndoResult:
    restored: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    manifest_found: bool = False


def rollback_last_run(root: Path, dry_run: bool = False) -> UndoResult:
    """
    Reverse every rename, move, and quarantine recorded in `.dysfunc-undo.json`
    in exact LIFO order so nested folder renames undo cleanly.
    """
    result = UndoResult()
    manifest_path = root / UNDO_FILENAME
    if not manifest_path.exists():
        return result

    result.manifest_found = True
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        raw_actions = data.get("actions", [])
    except (OSError, json.JSONDecodeError) as exc:
        result.errors.append(f"Couldn't read undo manifest: {exc}")
        return result

    if not isinstance(raw_actions, list):
        result.errors.append("Undo manifest format looks damaged.")
        return result

    for entry in reversed(raw_actions):
        if not isinstance(entry, dict):
            result.skipped += 1
            continue
        src_str = entry.get("src")
        dst_str = entry.get("dst")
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
            continue

        try:
            original.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(current), str(original))
            result.restored += 1
        except OSError as exc:
            result.errors.append(f"Failed to restore {original.name}: {exc}")

    if not dry_run:
        # Remove empty trash directory if we restored everything out of it
        trash_dir = root / TRASH_DIRNAME
        if trash_dir.exists() and trash_dir.is_dir():
            try:
                # Sweep empty subdirectories inside trash first
                for sub in sorted(trash_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                    if sub.is_dir():
                        try:
                            sub.rmdir()
                        except OSError:
                            pass
                trash_dir.rmdir()
            except OSError:
                pass
        if result.restored > 0 and not result.errors:
            try:
                manifest_path.unlink()
            except OSError:
                pass

    return result
