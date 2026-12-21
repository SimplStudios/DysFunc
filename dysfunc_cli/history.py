"""Zero-dependency JSON conversation history & zero-token rolling summarizer."""

from __future__ import annotations

from datetime import datetime
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from .config import get_config_dir, get_real_user_info

MAX_SAVED_SESSIONS = 50
_PATH_TOKEN_RE = re.compile(
    r"(?:~[/\\][^\s,;:)'\"]+|/[a-zA-Z0-9._/\-]{2,}|[A-Za-z]:\\[^\s,;:)'\"]+|\b[a-zA-Z0-9_-]+\.(?:py|js|ts|tsx|jsx|json|md|txt|csv|log|yml|yaml|toml|sh|mp3|flac|wav|zip|tar|gz|pdf|png|jpg|jpeg)\b)"
)
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def get_history_dir() -> Path:
    """Return owner-only directory storing saved conversation JSON files."""
    hdir = get_config_dir() / "history"
    hdir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(hdir, stat.S_IRWXU)  # 0700
    except OSError:
        pass
    return hdir


def _slugify(text: str, max_len: int = 32) -> str:
    low = _SLUG_RE.sub("-", (text or "").lower()).strip("-")
    if not low:
        return "chat"
    return low[:max_len].strip("-") or "chat"


def new_session_id(title_hint: str = "") -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{_slugify(title_hint)}"


def _safe_session_path(session_id: str) -> Path | None:
    sid = Path(str(session_id or "")).name
    if not sid:
        return None
    if not sid.endswith(".json"):
        sid += ".json"
    if ".." in sid or "/" in sid or "\\" in sid:
        return None
    hdir = get_history_dir().resolve()
    cand = (hdir / sid).resolve()
    if cand.parent != hdir:
        return None
    return cand


def _secure_write_json_0600(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)  # 0600
    except OSError:
        pass
    os.replace(tmp, path)
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        _user, _home, uid = get_real_user_info()
        if uid is not None and uid != 0:
            try:
                import pwd

                gid = pwd.getpwuid(uid).pw_gid
                os.chown(path.parent, uid, gid)
                os.chown(path, uid, gid)
            except (OSError, KeyError):
                pass


def _extract_title(
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
    fallback: str = "Conversation",
) -> str:
    for mlist in (cohere_messages, openai_messages):
        for m in mlist:
            if m.get("role") == "user" and isinstance(m.get("content"), str):
                txt = " ".join(m["content"].split())
                if txt and not txt.startswith("Summary of earlier chat:"):
                    return (txt[:64] + "…") if len(txt) > 64 else txt
    for c in gemini_contents:
        if c.get("role") == "user":
            parts = c.get("parts") or []
            for p in parts:
                if isinstance(p, dict) and p.get("text"):
                    txt = " ".join(str(p["text"]).split())
                    if txt and not txt.startswith("Summary of earlier chat:"):
                        return (txt[:64] + "…") if len(txt) > 64 else txt
    return fallback


def _build_transcript(
    dialect: str,
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
    summary: str = "",
) -> list[dict[str, str]]:
    """Build a human-readable compact transcript array stored inside each session JSON."""
    items: list[dict[str, str]] = []
    if summary:
        items.append({"role": "summary", "text": summary})
    if dialect == "gemini":
        for c in gemini_contents:
            role = str(c.get("role", ""))
            parts = c.get("parts") or []
            texts = [str(p.get("text", "")).strip() for p in parts if isinstance(p, dict) and p.get("text")]
            if texts:
                mapped = "assistant" if role == "model" else "user"
                items.append({"role": mapped, "text": "\n".join(texts)[:1200]})
    else:
        src = cohere_messages if dialect == "cohere" else openai_messages
        for m in src:
            role = str(m.get("role", ""))
            if role not in ("user", "assistant"):
                continue
            content = m.get("content")
            if isinstance(content, str):
                txt = content.strip()
            elif isinstance(content, list):
                txt = "\n".join(str(b.get("text", "")).strip() for b in content if isinstance(b, dict) and b.get("text")).strip()
            else:
                txt = ""
            if txt:
                items.append({"role": role, "text": txt[:1200]})
    return items


def _count_turns(transcript: list[dict[str, str]]) -> int:
    return sum(1 for item in transcript if item.get("role") == "user")


def prune_old_conversations(max_sessions: int = MAX_SAVED_SESSIONS) -> int:
    """Keep only the most recent `max_sessions` JSON history files."""
    hdir = get_history_dir()
    files = sorted(hdir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for old in files[max_sessions:]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def save_conversation(
    session_id: str | None,
    *,
    provider: str,
    dialect: str,
    model: str,
    cwd: Path | str,
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
    thought_history: list[dict[str, Any]] | None = None,
    summary: str = "",
    created_at: str | None = None,
    title: str | None = None,
) -> tuple[str, Path]:
    """Persist a conversation session as an owner-only JSON file and return (session_id, path)."""
    has_content = bool(
        (dialect == "gemini" and gemini_contents)
        or (dialect == "cohere" and len(cohere_messages) > 1)
        or (dialect != "gemini" and dialect != "cohere" and len(openai_messages) > 1)
    )
    resolved_title = (title or "").strip() or _extract_title(cohere_messages, gemini_contents, openai_messages)
    sid = (session_id or "").strip() or new_session_id(resolved_title)
    if sid.endswith(".json"):
        sid = sid[:-5]
    path = _safe_session_path(sid)
    if path is None:
        sid = new_session_id(resolved_title)
        path = get_history_dir() / f"{sid}.json"

    now_iso = datetime.now().isoformat(timespec="seconds")
    transcript = _build_transcript(dialect, cohere_messages, gemini_contents, openai_messages, summary=summary)
    turns = _count_turns(transcript)
    payload: dict[str, Any] = {
        "id": sid,
        "title": resolved_title,
        "created_at": created_at or now_iso,
        "updated_at": now_iso,
        "provider": provider,
        "dialect": dialect,
        "model": model,
        "cwd": str(cwd),
        "turn_count": turns if has_content else 0,
        "summary": summary,
        "cohere_messages": cohere_messages,
        "gemini_contents": gemini_contents,
        "openai_messages": openai_messages,
        "thought_history": (thought_history or [])[-50:],
        "transcript": transcript,
    }
    _secure_write_json_0600(path, payload)
    prune_old_conversations(MAX_SAVED_SESSIONS)
    return sid, path


def list_conversations(limit: int = 25) -> list[dict[str, Any]]:
    """Return lightweight metadata entries for saved conversations, newest first."""
    hdir = get_history_dir()
    entries: list[dict[str, Any]] = []
    for p in hdir.glob("*.json"):
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        entries.append({
            "id": str(raw.get("id") or p.stem),
            "title": str(raw.get("title") or p.stem),
            "created_at": str(raw.get("created_at") or ""),
            "updated_at": str(raw.get("updated_at") or ""),
            "provider": str(raw.get("provider") or ""),
            "dialect": str(raw.get("dialect") or ""),
            "model": str(raw.get("model") or ""),
            "cwd": str(raw.get("cwd") or ""),
            "turn_count": int(raw.get("turn_count") or 0),
            "has_summary": bool(raw.get("summary")),
            "path": str(p),
            "size_bytes": p.stat().st_size,
        })
    entries.sort(key=lambda e: (e.get("updated_at") or "", e.get("id") or ""), reverse=True)
    return entries[:limit]


def load_conversation(session_id_or_prefix: str) -> tuple[dict[str, Any] | None, Path | None]:
    """Load a saved conversation JSON by exact ID, numeric 1-based index, or unique prefix."""
    ref = str(session_id_or_prefix or "").strip()
    if not ref:
        return None, None
    # 1-based index from list_conversations
    if ref.isdigit():
        idx = int(ref) - 1
        items = list_conversations(limit=MAX_SAVED_SESSIONS)
        if 0 <= idx < len(items):
            p = Path(items[idx]["path"])
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                return (raw if isinstance(raw, dict) else None), p
            except (OSError, json.JSONDecodeError):
                return None, None
        return None, None

    exact = _safe_session_path(ref)
    if exact is not None and exact.exists():
        try:
            raw = json.loads(exact.read_text(encoding="utf-8"))
            return (raw if isinstance(raw, dict) else None), exact
        except (OSError, json.JSONDecodeError):
            return None, None

    # Substring / prefix match on ID or title
    low = ref.lower()
    matches = [e for e in list_conversations(limit=MAX_SAVED_SESSIONS) if low in e["id"].lower() or low in e["title"].lower()]
    if len(matches) == 1:
        p = Path(matches[0]["path"])
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            return (raw if isinstance(raw, dict) else None), p
        except (OSError, json.JSONDecodeError):
            return None, None
    return None, None


def delete_conversation(session_id_or_prefix: str) -> tuple[bool, str]:
    """Delete a saved conversation JSON file. Returns (deleted, message)."""
    rec, path = load_conversation(session_id_or_prefix)
    if rec is None or path is None:
        return False, f"Conversation not found: {session_id_or_prefix}"
    try:
        path.unlink()
        return True, f"Deleted conversation '{rec.get('id', path.stem)}'."
    except OSError as exc:
        return False, f"Could not delete conversation: {exc}"


# ── Zero-token extractive rolling summarizer ─────────────────────────────────


def _msg_char_size(obj: Any) -> int:
    try:
        return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))
    except TypeError:
        return len(str(obj))


def _is_clean_openai_boundary(msg_list: list[dict[str, Any]], idx: int) -> bool:
    """True when cutting before `idx` will NOT orphan any tool_call/tool response pair."""
    if idx <= 1 or idx >= len(msg_list):
        return False
    prev = msg_list[idx - 1]
    cur = msg_list[idx]
    if cur.get("role") == "tool":
        return False
    if prev.get("role") == "assistant" and prev.get("tool_calls"):
        return False
    return cur.get("role") == "user"


def _is_clean_gemini_boundary(contents: list[dict[str, Any]], idx: int) -> bool:
    """True when cutting before `idx` starts at a plain user text turn (not a functionResponse)."""
    if idx <= 0 or idx >= len(contents):
        return False
    cur = contents[idx]
    if cur.get("role") != "user":
        return False
    parts = cur.get("parts") or []
    if any(isinstance(p, dict) and "functionResponse" in p for p in parts):
        return False
    return True


def _extract_facts_from_text(text: str, *, max_len: int = 120) -> str:
    clean = " ".join((text or "").split())
    if not clean:
        return ""
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def _extract_summary_points(
    dropped_openai: list[dict[str, Any]],
    dropped_gemini: list[dict[str, Any]],
    existing_summary: str = "",
    max_summary_chars: int = 900,
) -> str:
    goals: list[str] = []
    actions: list[str] = []
    paths: list[str] = []
    seen_paths: set[str] = set()

    def _record_paths(s: str) -> None:
        for m in _PATH_TOKEN_RE.findall(s):
            tok = m.strip(".,;:)'\"")
            if len(tok) >= 3 and tok not in seen_paths and len(paths) < 12:
                seen_paths.add(tok)
                paths.append(tok)

    # Process OpenAI / Cohere dropped slice
    tc_map: dict[str, str] = {}
    for m in dropped_openai:
        role = str(m.get("role", ""))
        content = m.get("content")
        txt = content if isinstance(content, str) else ""
        if role == "user" and txt:
            if txt.startswith("Summary of earlier chat:"):
                if not existing_summary:
                    existing_summary = txt[len("Summary of earlier chat:") :].strip()
                continue
            goals.append(_extract_facts_from_text(txt, max_len=90))
            _record_paths(txt)
        elif role == "assistant":
            if isinstance(m.get("tool_calls"), list):
                for tc in m["tool_calls"]:
                    if isinstance(tc, dict):
                        fn = tc.get("function") or {}
                        nm = str(fn.get("name", "")).strip()
                        raw_args = fn.get("arguments")
                        eff = nm
                        if nm == "run_tool" and isinstance(raw_args, str):
                            try:
                                parsed = json.loads(raw_args)
                                if isinstance(parsed, dict) and parsed.get("name"):
                                    eff = str(parsed["name"])
                            except json.JSONDecodeError:
                                pass
                        if tc.get("id") and eff:
                            tc_map[str(tc["id"])] = eff
            if txt:
                _record_paths(txt)
        elif role == "tool" and txt:
            tn = tc_map.get(str(m.get("tool_call_id", "")), "tool")
            ok_tag = "ok"
            if '"ok":false' in txt or '"ok": false' in txt:
                ok_tag = "err"
            _record_paths(txt[:400])
            entry = f"{tn}:{ok_tag}"
            if entry not in actions:
                actions.append(entry)

    # Process Gemini dropped slice
    for c in dropped_gemini:
        role = str(c.get("role", ""))
        parts = c.get("parts") or []
        for p in parts:
            if not isinstance(p, dict):
                continue
            if p.get("text"):
                txt = str(p["text"])
                if role == "user":
                    if txt.startswith("Summary of earlier chat:"):
                        if not existing_summary:
                            existing_summary = txt[len("Summary of earlier chat:") :].strip()
                        continue
                    goals.append(_extract_facts_from_text(txt, max_len=90))
                _record_paths(txt)
            fr = p.get("functionResponse")
            if isinstance(fr, dict):
                tn = str(fr.get("name", "tool"))
                resp = fr.get("response", {})
                res = resp.get("result") if isinstance(resp, dict) else {}
                ok_tag = "err" if (isinstance(res, dict) and res.get("ok") is False) else "ok"
                _record_paths(str(res)[:300])
                entry = f"{tn}:{ok_tag}"
                if entry not in actions:
                    actions.append(entry)

    chunks: list[str] = []
    if existing_summary:
        chunks.append(existing_summary.strip())
    if goals:
        dedup_goals = list(dict.fromkeys(g for g in goals if g))[-5:]
        chunks.append("User asked: " + " | ".join(dedup_goals))
    if actions:
        chunks.append("Tools run: " + ", ".join(actions[-12:]))
    if paths:
        chunks.append("Paths: " + ", ".join(paths[-10:]))

    combined = " ; ".join(c for c in chunks if c)
    if len(combined) > max_summary_chars:
        # Keep the newest facts toward the tail plus leading context
        combined = "…" + combined[-(max_summary_chars - 1) :]
    return combined


def summarize_old_turns(
    cohere_messages: list[dict[str, Any]],
    gemini_contents: list[dict[str, Any]],
    openai_messages: list[dict[str, Any]],
    *,
    max_msgs: int = 14,
    max_chars: int = 10000,
    keep_recent: int = 6,
    existing_summary: str = "",
    max_summary_chars: int = 900,
) -> tuple[str, bool]:
    """
    Zero-token rolling summarizer: compresses oldest clean turn boundaries into a single
    cumulative summary string (never splitting tool_call / tool_response pairs).
    Returns (updated_summary, did_summarize).
    """
    updated = existing_summary
    did = False

    # OpenAI / Cohere histories keep system prompt at index 0
    for msg_list in (cohere_messages, openai_messages):
        if len(msg_list) <= 2:
            continue
        total_chars = sum(_msg_char_size(m) for m in msg_list[1:])
        if len(msg_list) - 1 <= max_msgs and total_chars <= max_chars:
            continue
        target_start = max(2, len(msg_list) - keep_recent)
        cut = -1
        for cand in range(target_start, 1, -1):
            if _is_clean_openai_boundary(msg_list, cand):
                cut = cand
                break
        if cut <= 1:
            # Try scanning slightly forward (still preserving at least the latest message)
            for cand in range(target_start + 1, len(msg_list)):
                if _is_clean_openai_boundary(msg_list, cand):
                    cut = cand
                    break
        if cut <= 1:
            continue
        dropped = msg_list[1:cut]
        updated = _extract_summary_points(
            dropped,
            [],
            existing_summary=updated,
            max_summary_chars=max_summary_chars,
        )
        del msg_list[1:cut]
        did = True

    # Gemini history has no system message at index 0
    if len(gemini_contents) > 2:
        total_chars = sum(_msg_char_size(c) for c in gemini_contents)
        if len(gemini_contents) > max_msgs or total_chars > max_chars:
            target_start = max(1, len(gemini_contents) - keep_recent)
            cut = -1
            for cand in range(target_start, 0, -1):
                if _is_clean_gemini_boundary(gemini_contents, cand):
                    cut = cand
                    break
            if cut <= 0:
                for cand in range(target_start + 1, len(gemini_contents)):
                    if _is_clean_gemini_boundary(gemini_contents, cand):
                        cut = cand
                        break
            if cut > 0:
                dropped_g = gemini_contents[:cut]
                updated = _extract_summary_points(
                    [],
                    dropped_g,
                    existing_summary=updated,
                    max_summary_chars=max_summary_chars,
                )
                del gemini_contents[:cut]
                did = True

    return updated, did
