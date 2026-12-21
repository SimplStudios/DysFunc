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


_DOC_CACHE: dict[str, tuple[int, int, str]] = {}


def read_doc(path: Path, fallback: str = "") -> str:
    key = str(path)
    try:
        st = path.stat()
    except OSError:
        _DOC_CACHE.pop(key, None)
        return fallback
    cached = _DOC_CACHE.get(key)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    try:
        text = path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return fallback
    _DOC_CACHE[key] = (st.st_mtime_ns, st.st_size, text)
    return text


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
    _DOC_CACHE.pop(str(path), None)
    return prev_bytes, len(updated.encode("utf-8"))


def doc_fingerprint(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


_DEFAULT_BOILERPLATE_LINES: frozenset[str] = frozenset(
    " ".join(ln.split()).strip().lower()
    for ln in (DEFAULT_MEMORY_TEMPLATE + "\n" + DEFAULT_PREFERENCES_TEMPLATE).splitlines()
    if ln.strip()
)


def strip_default_boilerplate(text: str) -> str:
    """Remove unmodified template headings/instructions, keeping only custom user notes/rules."""
    if not text:
        return ""
    kept: list[str] = []
    for raw in text.splitlines():
        s = raw.rstrip()
        if not s.strip():
            continue
        norm = " ".join(s.split()).strip().lower()
        if norm in _DEFAULT_BOILERPLATE_LINES:
            continue
        kept.append(s)
    return "\n".join(kept).strip()


def _clip_doc_for_prompt(text: str, limit: int, tool_name: str) -> str:
    compact = "\n".join(ln.rstrip() for ln in text.splitlines() if ln.strip())
    if len(compact) <= limit:
        return compact
    return f"{compact[:limit].rstrip()}\n...[trimmed; {tool_name}()]"


def format_memory_context(
    workspace: Path | None = None,
    *,
    compact_headers: bool = False,
    strip_defaults: bool = False,
    eco: bool = False,
    max_eco_chars: int = 140,
) -> str:
    """Assemble global/workspace MEMORY.md and PREFERENCES.md, stripping default boilerplate or collapsing to 1 line for Eco."""
    mem_p, pref_p = ensure_default_docs()

    prefs_txt = read_doc(pref_p)
    mem_txt = read_doc(mem_p)
    ws_txt = ""
    ws_mem = get_memory_path(workspace, scope="workspace") if workspace is not None else None
    if ws_mem is not None and ws_mem.exists():
        ws_txt = read_doc(ws_mem)

    if strip_defaults or eco:
        prefs_txt = strip_default_boilerplate(prefs_txt)
        mem_txt = strip_default_boilerplate(mem_txt)
        ws_txt = strip_default_boilerplate(ws_txt)

    if eco:
        bits: list[str] = []
        for raw in (prefs_txt, mem_txt, ws_txt):
            if not raw:
                continue
            for ln in raw.splitlines():
                clean = " ".join(ln.lstrip("-* ").split())
                if clean:
                    bits.append(clean)
        if not bits:
            return ""
        joined = "Eco Mem: " + " | ".join(bits)
        if len(joined) > max_eco_chars:
            joined = joined[: max_eco_chars - 1].rstrip() + "…"
        return joined

    sections: list[str] = []
    if prefs_txt:
        if strip_defaults:
            hdr = "Prefs:"
        elif compact_headers:
            hdr = f"PREFERENCES.md ({pref_p}):"
        else:
            hdr = f"PROJECT FILE — PREFERENCES.md ({pref_p}):"
        sections.append(f"{hdr}\n{_clip_doc_for_prompt(prefs_txt, 900 if strip_defaults else 1000, 'read_preferences')}")

    if mem_txt:
        if strip_defaults:
            hdr = "Mem:"
        elif compact_headers:
            hdr = f"MEMORY.md ({mem_p}):"
        else:
            hdr = f"PROJECT FILE — MEMORY.md ({mem_p}):"
        sections.append(f"{hdr}\n{_clip_doc_for_prompt(mem_txt, 1000 if strip_defaults else 1200, 'read_memory')}")

    if ws_txt and ws_mem is not None:
        if strip_defaults:
            hdr = "WS Mem:"
        elif compact_headers:
            hdr = f"WS MEMORY.md ({ws_mem}):"
        else:
            hdr = f"PROJECT FILE — WORKSPACE MEMORY.md ({ws_mem}):"
        sections.append(f"{hdr}\n{_clip_doc_for_prompt(ws_txt, 700 if strip_defaults else 800, 'read_memory')}")

    sep = "\n" if (compact_headers or strip_defaults) else "\n\n"
    return sep.join(sections)
