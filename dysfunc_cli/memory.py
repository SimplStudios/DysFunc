"""Persistent MEMORY.md and PREFERENCES.md management for DysFunc AI."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from .config import get_config_dir


DEFAULT_MEMORY_TEMPLATE = (
    "# DysFunction AI Memory\n\n"
    "Long-term notes DysFunction AI keeps up to date automatically: OS/hardware details, favorite folders, "
    "active projects, filename habits, recurring tasks, and notable changes.\n"
)

DEFAULT_PREFERENCES_TEMPLATE = (
    "# DysFunction AI Preferences\n\n"
    "- Voice: Talk like a sharp, laid-back friend who's great with tech — use natural contractions, "
    "match the user's excitement when they're hyped, and never sound robotic or scripted.\n"
    "- Formatting: Keep replies crisp and scannable; skip filler openers and canned sign-offs.\n"
    "- Habits: Inspect before acting, preserve zero-padded numbering like '001 - Mood fr.mp3', "
    "and treat real system files with serious care.\n"
)


def get_memory_path(workspace: Path | None = None, scope: str = "global") -> Path:
    if scope == "workspace" and workspace is not None:
        return workspace / ".dysfunc" / "MEMORY.md"
    return get_config_dir() / "MEMORY.md"


def get_preferences_path() -> Path:
    return get_config_dir() / "PREFERENCES.md"


def _write_doc(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    os.replace(tmp, path)


def ensure_default_docs() -> tuple[Path, Path]:
    mem_p = get_memory_path()
    pref_p = get_preferences_path()
    if not mem_p.exists():
        try:
            _write_doc(mem_p, DEFAULT_MEMORY_TEMPLATE)
        except OSError:
            pass
    if not pref_p.exists():
        try:
            _write_doc(pref_p, DEFAULT_PREFERENCES_TEMPLATE)
        except OSError:
            pass
    return mem_p, pref_p


def read_doc(path: Path, fallback: str = "") -> str:
    if not path.exists():
        return fallback
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return fallback


def update_doc(path: Path, content: str, mode: str = "append") -> tuple[int, int]:
    """
    Update MEMORY.md or PREFERENCES.md (`append` or `replace`).
    Returns (prev_size, new_size).
    """
    existing = read_doc(path)
    prev_bytes = len(existing.encode("utf-8"))
    clean = content.strip()
    if mode == "replace":
        updated = clean + "\n"
    else:
        if not existing:
            updated = clean + "\n"
        else:
            sep = "\n" if clean.startswith("-") else "\n\n"
            updated = f"{existing}{sep}{clean}\n"
    _write_doc(path, updated)
    return prev_bytes, len(updated.encode("utf-8"))


def format_memory_context(workspace: Path | None = None) -> str:
    """Assemble global MEMORY.md, workspace MEMORY.md (if any), and PREFERENCES.md for the system prompt."""
    mem_p, pref_p = ensure_default_docs()
    sections: list[str] = []

    prefs_txt = read_doc(pref_p)[:3000]
    if prefs_txt:
        sections.append(f"PROJECT FILE — PREFERENCES.md ({pref_p}):\n{prefs_txt}")

    mem_txt = read_doc(mem_p)[:4000]
    if mem_txt:
        sections.append(f"PROJECT FILE — MEMORY.md ({mem_p}):\n{mem_txt}")

    if workspace is not None:
        ws_mem = get_memory_path(workspace, scope="workspace")
        if ws_mem.exists():
            ws_txt = read_doc(ws_mem)[:3000]
            if ws_txt:
                sections.append(f"PROJECT FILE — WORKSPACE MEMORY.md ({ws_mem}):\n{ws_txt}")

    return "\n\n".join(sections)
