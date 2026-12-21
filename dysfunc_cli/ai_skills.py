"""Built-in and user-extensible Agent Skills for DysFunc AI."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import get_skills_dir


@dataclass(frozen=True)
class AgentSkill:
    name: str
    summary: str
    guidance: str
    source: str = "built-in"


BUILTIN_SKILLS: tuple[AgentSkill, ...] = (
    AgentSkill(
        name="create-any-file",
        summary="Create any file type directly in a folder (code, config, docs, SVG, HTML, or binary via base64).",
        guidance=(
            "Use `write_file` (text or `content_base64`, optional `executable=True`) or `batch_create_files` "
            "to create any file type directly inside the target/workspace folder. Every creation records an "
            "Undo/Redo receipt with previous (0 B new) and current file size."
        ),
    ),
    AgentSkill(
        name="scaffold-project",
        summary="Scaffold clean multi-folder project structures and starter files in one organized receipt.",
        guidance=(
            "Plan the directory layout first, create folders with `create_directory`, then populate starter "
            "files with `batch_create_files`. Report the created tree and total bytes written."
        ),
    ),
    AgentSkill(
        name="edit-and-patch",
        summary="Surgically edit, append, or multi-patch existing files while saving Undo/Redo snapshots.",
        guidance=(
            "Always `read_file` before editing. Use `edit_file` for exact replacements or `patch_file` for "
            "multi-chunk edits, line-range edits, or appending. Always report previous → current file size."
        ),
    ),
    AgentSkill(
        name="metadata-editor",
        summary="Inspect and edit file timestamps (mtime/atime), POSIX chmod mode, and MP3 ID3v2.3 tags.",
        guidance=(
            "Use `file_info` first, then `edit_metadata` to update timestamps, octal permissions, or MP3 "
            "tags (title, artist, album, track, year, genre). All changes are captured in Undo/Redo receipts."
        ),
    ),
    AgentSkill(
        name="safe-rollback",
        summary="Apologize and undo mistakes cleanly with .dysfunc-undo.json; redo with .dysfunc-redo.json.",
        guidance=(
            "If you ever make a mistake on user files, apologize sincerely and immediately call `restore_undo` "
            "to roll back the exact previous bytes/names/metadata. Use `redo_last_undo` when the user wants "
            "to re-apply an undone run. ALWAYS be honest that Linux system files cannot be undone by DysFunc "
            "Undo and recommend Timeshift (or Btrfs/ZFS snapshots) for system-level recovery."
        ),
    ),
    AgentSkill(
        name="mp3-librarian",
        summary="Preserve existing zero-padded numbering (e.g. '001 - Mood fr.mp3'), fix mixed sets, tag ID3 & build .m3u.",
        guidance=(
            "Run `music_audit` first. Never shrink '001' to '01'. Use `organize_files` with `strategy='number'` "
            "and `mode='append'` for mixed numbered+unnumbered folders unless asked to reindex."
        ),
    ),
)


def load_custom_skills() -> list[AgentSkill]:
    """Load optional user-authored `.md` skill files from `~/.config/dysfunc/skills/`."""
    skills_dir = get_skills_dir()
    if not skills_dir.exists() or not skills_dir.is_dir():
        return []
    found: list[AgentSkill] = []
    for p in sorted(skills_dir.glob("*.md")):
        try:
            text = p.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if not text:
            continue
        first_line = text.splitlines()[0].lstrip("#").strip()[:100]
        found.append(
            AgentSkill(
                name=p.stem,
                summary=first_line or "Custom user skill",
                guidance=text[:800],
                source=str(p),
            )
        )
    return found


def list_all_skills() -> list[AgentSkill]:
    return [*BUILTIN_SKILLS, *load_custom_skills()]


def format_skills_for_prompt() -> str:
    parts = []
    for sk in list_all_skills():
        if sk.source != "built-in":
            parts.append(f"{sk.name} ({sk.summary[:60]})")
        else:
            parts.append(sk.name)
    return ", ".join(parts) + " (`list_skills`)"
