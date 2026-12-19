"""Persistent DysFunc configuration, AI credentials, permissions, retention, and job registry."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .platform_check import get_real_user_info


COHERE_MODELS: list[tuple[str, str]] = [
    ("command-a-03-2025", "Flagship — best tool use & intricate reasoning"),
    ("command-a-reasoning-08-2025", "Deep thinking blocks & complex multi-step tasks"),
    ("command-r-plus-08-2024", "Strong tool calling & long-context reading"),
    ("command-r-08-2024", "Fast & lightweight for everyday tasks"),
]

GEMINI_MODELS: list[tuple[str, str]] = [
    ("gemini-helium", "Fast default — crisp Q&A, organizing & everyday tools"),
    ("gemini-4-neon", "Complex reasoning, scripting & intricate multi-step work"),
    ("gemini-4-carbon", "Deep reasoning & complex troubleshooting"),
    ("gemini-3.5-flash-lite", "Ultra-fast & lightweight"),
]

RETENTION_PRESETS: list[tuple[int, str]] = [
    (1, "1 day"),
    (2, "2 days"),
    (3, "3 days (default)"),
    (4, "4 days"),
    (5, "5 days"),
    (0, "Keep forever (manual cleanup only)"),
]


def get_config_dir() -> Path:
    """Resolve user-owned config dir even when invoked via sudo."""
    override = os.environ.get("DYSFUNC_CONFIG_DIR")
    if override:
        return Path(override)
    _user, home, _uid = get_real_user_info()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and os.geteuid() != 0:
        return Path(xdg) / "dysfunc"
    return home / ".config" / "dysfunc"


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def get_jobs_path() -> Path:
    return get_config_dir() / "jobs.json"


def get_skills_dir() -> Path:
    return get_config_dir() / "skills"


THINKING_MODES: list[tuple[str, str]] = [
    ("dropdown", "Collapsed dropdown (▸ Thought — use /think to expand)"),
    ("expanded", "Always expanded (▾ full thinking block shown inline)"),
    ("hidden", "Hidden (clean replies only)"),
]


@dataclass
class AIPermissions:
    """
    Granular AI capability gates enforced both in the system prompt
    AND inside every Python tool executor.
    """

    open: bool = True    # Browse/list directories, discover mounts, stats, search
    read: bool = True    # Read non-system files, verify integrity, inspect hashes/ID3
    write: bool = True   # Create, edit, organize, rename, quarantine, delete files
    admin: bool = False  # DANGEROUS: access protected system paths & run shell commands


@dataclass
class DysFuncConfig:
    provider: str = "cohere"  # "cohere" | "gemini"
    cohere_api_key: str = ""
    cohere_model: str = "command-a-03-2025"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-helium"
    show_thinking: bool = True
    thinking_mode: str = "dropdown"  # "dropdown" | "expanded" | "hidden"
    default_workspace: str = ""
    default_folders: list[str] = field(default_factory=list)
    retention_days: int = 3  # 1-5 typical, custom allowed, 0 = keep forever
    auto_update: bool = True
    check_updates: bool = True
    last_update_check: float = 0.0
    latest_known_version: str = ""
    permissions: AIPermissions = field(default_factory=AIPermissions)

    def active_model(self) -> str:
        return self.cohere_model if self.provider == "cohere" else self.gemini_model

    def active_api_key(self) -> str:
        if self.provider == "cohere":
            return self.cohere_api_key or os.environ.get("COHERE_API_KEY", "").strip()
        return self.gemini_api_key or os.environ.get("GEMINI_API_KEY", "").strip()

    def api_key_for(self, provider: str) -> str:
        if provider == "cohere":
            return self.cohere_api_key or os.environ.get("COHERE_API_KEY", "").strip()
        return self.gemini_api_key or os.environ.get("GEMINI_API_KEY", "").strip()

    def auto_save_active_key(self) -> bool:
        """
        Automatically persist an active API key discovered via env var
        (COHERE_API_KEY / GEMINI_API_KEY) to this device (chmod 0600)
        so the user doesn't have to re-enter it on future runs.
        Returns True if a new key was saved.
        """
        changed = False
        env_co = os.environ.get("COHERE_API_KEY", "").strip()
        env_ge = os.environ.get("GEMINI_API_KEY", "").strip()
        if not self.cohere_api_key and env_co:
            self.cohere_api_key = env_co
            changed = True
        if not self.gemini_api_key and env_ge:
            self.gemini_api_key = env_ge
            changed = True
        if changed:
            save_config(self)
        return changed

    def to_dict(self) -> dict:
        data = asdict(self)
        return data

    @classmethod
    def from_dict(cls, raw: dict) -> "DysFuncConfig":
        perms_raw = raw.get("permissions", {})
        if not isinstance(perms_raw, dict):
            perms_raw = {}
        perms = AIPermissions(
            open=bool(perms_raw.get("open", True)),
            read=bool(perms_raw.get("read", True)),
            write=bool(perms_raw.get("write", True)),
            admin=bool(perms_raw.get("admin", False)),
        )
        provider = str(raw.get("provider", "cohere")).lower()
        if provider not in ("cohere", "gemini"):
            provider = "cohere"
        try:
            retention = max(0, int(raw.get("retention_days", 3)))
        except (TypeError, ValueError):
            retention = 3
        try:
            last_check = float(raw.get("last_update_check", 0.0))
        except (TypeError, ValueError):
            last_check = 0.0
        show_thinking = bool(raw.get("show_thinking", True))
        thinking_mode = str(raw.get("thinking_mode", "dropdown" if show_thinking else "hidden")).lower()
        if thinking_mode not in ("dropdown", "expanded", "hidden"):
            thinking_mode = "dropdown" if show_thinking else "hidden"
        raw_folders = raw.get("default_folders", [])
        folders = [str(f) for f in raw_folders if str(f).strip()] if isinstance(raw_folders, list) else []
        return cls(
            provider=provider,
            cohere_api_key=str(raw.get("cohere_api_key", "")),
            cohere_model=str(raw.get("cohere_model", "command-a-03-2025")) or "command-a-03-2025",
            gemini_api_key=str(raw.get("gemini_api_key", "")),
            gemini_model=str(raw.get("gemini_model", "gemini-helium")) or "gemini-helium",
            show_thinking=(thinking_mode != "hidden"),
            thinking_mode=thinking_mode,
            default_workspace=str(raw.get("default_workspace", "")),
            default_folders=folders,
            retention_days=retention,
            auto_update=bool(raw.get("auto_update", True)),
            check_updates=bool(raw.get("check_updates", True)),
            last_update_check=last_check,
            latest_known_version=str(raw.get("latest_known_version", "")),
            permissions=perms,
        )


def mask_key(key: str) -> str:
    """Safely mask API keys for terminal display."""
    k = key.strip()
    if not k:
        return "(not set)"
    if len(k) <= 8:
        return "•" * len(k)
    return f"{k[:4]}{'•' * min(12, len(k) - 8)}{k[-4:]}"


def _secure_write_json(path: Path, payload: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)  # 0600 owner-only
    except OSError:
        pass
    os.replace(tmp, path)
    # If invoked via sudo, chown config dir/file back to the real human user so non-sudo works later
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


def load_config() -> DysFuncConfig:
    path = get_config_path()
    if not path.exists():
        return DysFuncConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return DysFuncConfig.from_dict(raw)
    except (OSError, json.JSONDecodeError):
        pass
    return DysFuncConfig()


def save_config(cfg: DysFuncConfig) -> Path:
    path = get_config_path()
    _secure_write_json(path, cfg.to_dict())
    return path


def load_jobs() -> list[dict]:
    path = get_jobs_path()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_jobs(jobs: list[dict]) -> None:
    _secure_write_json(get_jobs_path(), jobs)


def register_job(root: Path, action_count: int, retention_days: int, has_redo: bool = False) -> None:
    """Record a completed DysFunc job so users can always find & undo/redo it during retention window."""
    jobs = load_jobs()
    now = datetime.now()
    expires_at = (now + timedelta(days=retention_days)).isoformat(timespec="seconds") if retention_days > 0 else ""
    root_str = str(root.resolve())
    # Deduplicate same root entry with latest timestamp
    jobs = [j for j in jobs if j.get("root") != root_str]
    jobs.append({
        "root": root_str,
        "manifest": str(root.resolve() / ".dysfunc-undo.json"),
        "redo_manifest": str(root.resolve() / ".dysfunc-redo.json"),
        "history_dir": str(root.resolve() / ".dysfunc-history"),
        "has_redo": has_redo,
        "actions": action_count,
        "created_at": now.isoformat(timespec="seconds"),
        "retention_days": retention_days,
        "expires_at": expires_at,
    })
    save_jobs(jobs)


def prune_expired_jobs(now_dt: datetime | None = None) -> int:
    """
    Remove expired `.dysfunc-undo.json`, `.dysfunc-redo.json`, and `.dysfunc-history/`
    receipts once their configured retention window (default 3 days, 1-5 typical, 0 = forever) passes.
    Note: never deletes actual user files!
    """
    import shutil
    now = now_dt or datetime.now()
    jobs = load_jobs()
    if not jobs:
        return 0
    kept: list[dict] = []
    removed = 0
    for job in jobs:
        expires_raw = job.get("expires_at") or ""
        if not expires_raw:
            kept.append(job)
            continue
        try:
            exp = datetime.fromisoformat(expires_raw)
        except ValueError:
            kept.append(job)
            continue
        if now >= exp:
            for key in ("manifest", "redo_manifest"):
                raw_p = job.get(key, "")
                if raw_p:
                    manifest = Path(raw_p)
                    if manifest.exists():
                        try:
                            manifest.unlink()
                        except OSError:
                            pass
            hist_raw = job.get("history_dir", "")
            if hist_raw:
                hdir = Path(hist_raw)
                if hdir.exists() and hdir.is_dir():
                    shutil.rmtree(hdir, ignore_errors=True)
            removed += 1
        else:
            kept.append(job)
    if removed:
        save_jobs(kept)
    return removed
