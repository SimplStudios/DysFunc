"""Persistent DysFunc configuration, multi-key rotation, live model cache, permissions & job registry."""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .custom_providers import CustomProvider, load_custom_providers
from .platform_check import get_real_user_info, is_macos, is_windows


BUILTIN_PROVIDERS: dict[str, dict[str, Any]] = {
    "cohere": {
        "name": "Cohere",
        "dialect": "cohere",
        "base_url": "https://api.cohere.com/v2",
        "chat_url": "https://api.cohere.com/v2/chat",
        "models_url": "https://api.cohere.com/v1/models?endpoint=chat",
        "env_key": "COHERE_API_KEY",
        "auth_required": True,
        "key_hint": "https://dashboard.cohere.com/api-keys",
        "badge": "COHERE",
    },
    "gemini": {
        "name": "Google Gemini",
        "dialect": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "models_url": "https://generativelanguage.googleapis.com/v1beta/models",
        "env_key": "GEMINI_API_KEY",
        "auth_required": True,
        "key_hint": "https://aistudio.google.com/apikey",
        "badge": "GEMINI",
    },
    "groq": {
        "name": "Groq",
        "dialect": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "chat_url": "https://api.groq.com/openai/v1/chat/completions",
        "models_url": "https://api.groq.com/openai/v1/models",
        "env_key": "GROQ_API_KEY",
        "auth_required": True,
        "key_hint": "https://console.groq.com/keys",
        "badge": "GROQ",
    },
    "openrouter": {
        "name": "OpenRouter",
        "dialect": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "chat_url": "https://openrouter.ai/api/v1/chat/completions",
        "models_url": "https://openrouter.ai/api/v1/models",
        "env_key": "OPENROUTER_API_KEY",
        "auth_required": True,
        "key_hint": "https://openrouter.ai/keys",
        "badge": "ROUTER",
    },
    "cloudflare": {
        "name": "Cloudflare Workers AI",
        "dialect": "openai",
        "base_url": "https://api.cloudflare.com/client/v4",
        "env_key": "CLOUDFLARE_API_TOKEN",
        "auth_required": True,
        "key_hint": "https://dash.cloudflare.com/?to=/:account/ai/workers-ai",
        "badge": "CF",
    },
}

DEFAULT_PROVIDER_ORDER: tuple[str, ...] = ("cohere", "gemini", "groq", "openrouter", "cloudflare")

RETENTION_PRESETS: list[tuple[int, str]] = [
    (1, "1 day"),
    (2, "2 days"),
    (3, "3 days (default)"),
    (4, "4 days"),
    (5, "5 days"),
    (0, "Keep forever (manual cleanup only)"),
]

THINKING_MODES: list[tuple[str, str]] = [
    ("compact", "One-line toggle (▸ thought #1 · 2.1s — clean & uncluttered)"),
    ("stream", "Speed-reader stream (single live line that replaces old thought text)"),
    ("expanded", "Always shown (full thinking text expanded inline)"),
    ("off", "Off (no thinking shown & skips reasoning tokens when supported)"),
]


def get_config_dir() -> Path:
    """Resolve user-owned config dir cleanly across Linux, macOS, and Windows."""
    override = os.environ.get("DYSFUNC_CONFIG_DIR")
    if override:
        return Path(override)
    _user, home, _uid = get_real_user_info()
    if is_windows():
        appdata = os.environ.get("APPDATA", "").strip()
        return (Path(appdata) if appdata else home / "AppData" / "Roaming") / "dysfunc"
    if is_macos():
        legacy = home / ".config" / "dysfunc"
        if legacy.exists():
            return legacy
        return home / "Library" / "Application Support" / "dysfunc"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and (not hasattr(os, "geteuid") or os.geteuid() != 0):
        return Path(xdg) / "dysfunc"
    return home / ".config" / "dysfunc"


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def get_jobs_path() -> Path:
    return get_config_dir() / "jobs.json"


def get_skills_dir() -> Path:
    return get_config_dir() / "skills"


def get_models_cache_path() -> Path:
    return get_config_dir() / "models_cache.json"


def get_search_cache_path() -> Path:
    return get_config_dir() / "search_cache.json"


def _get_config_fallback_dirs() -> list[Path]:
    """Candidate config dirs (primary first) so settings survive sudo/XDG/macOS changes."""
    override = os.environ.get("DYSFUNC_CONFIG_DIR")
    if override:
        return [Path(override)]
    _user, home, _uid = get_real_user_info()
    primary = get_config_dir()
    cands: list[Path] = [primary]
    if is_windows():
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            cands.append(Path(appdata) / "dysfunc")
        cands.append(home / "AppData" / "Roaming" / "dysfunc")
    elif is_macos():
        cands.append(home / "Library" / "Application Support" / "dysfunc")
        cands.append(home / ".config" / "dysfunc")
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        if xdg:
            cands.append(Path(xdg) / "dysfunc")
        cands.append(home / ".config" / "dysfunc")
    cands.append(home / ".dysfunc")
    deduped: list[Path] = []
    seen: set[str] = set()
    for d in cands:
        key = str(d)
        if key not in seen:
            seen.add(key)
            deduped.append(d)
    return deduped


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_CF_TOKEN_PREFIXES = ("cfut_", "cfat_", "cfk_")
_CF_ACCOUNT_ID_RE = re.compile(r"^[0-9a-fA-F]{32}$")

PROVIDER_ENV_ALIASES: dict[str, tuple[str, ...]] = {
    "cloudflare": ("CLOUDFLARE_API_TOKEN", "CF_API_TOKEN", "CLOUDFLARE_TOKEN", "CLOUDFLARE_AI_TOKEN"),
}
CLOUDFLARE_ACCOUNT_ENV_VARS: tuple[str, ...] = ("CLOUDFLARE_ACCOUNT_ID", "CF_ACCOUNT_ID")
CLOUDFLARE_GATEWAY_ENV_VARS: tuple[str, ...] = ("CLOUDFLARE_GATEWAY_ID", "CF_GATEWAY_ID", "CLOUDFLARE_AI_GATEWAY_ID")


def clean_config_value(raw: str) -> str:
    """Strip ANSI escape codes, control characters, surrounding quotes, and whitespace."""
    cleaned = _ANSI_ESCAPE_RE.sub("", str(raw or ""))
    cleaned = _CTRL_CHARS_RE.sub("", cleaned).strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def clean_api_key_token(raw: str) -> str:
    """Clean pasted API key/token (strips ANSI, control chars, quotes, and leading 'Bearer ')."""
    cleaned = clean_config_value(raw)
    if cleaned.lower().startswith("bearer "):
        cleaned = cleaned[7:].strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def is_cloudflare_global_key(value: str) -> bool:
    """Return True if value uses Cloudflare's Global/User API Key prefix (`cfk_`)."""
    return clean_api_key_token(value).lower().startswith("cfk_")


def looks_like_cloudflare_token(value: str) -> bool:
    """Detect when a user pastes a Cloudflare API token or Global Key instead of an Account/Gateway ID."""
    v = clean_config_value(value)
    if not v:
        return False
    low = v.lower()
    if low.startswith("bearer "):
        return True
    if low.startswith(_CF_TOKEN_PREFIXES):
        return True
    # Cloudflare Account IDs are always 32 hex chars; tokens are typically 38+ mixed chars
    if len(v) >= 36 and not _CF_ACCOUNT_ID_RE.match(v) and " " not in v:
        return True
    return False


def _first_env_value(names: tuple[str, ...]) -> str:
    for env_name in names:
        val = clean_config_value(os.environ.get(env_name, ""))
        if val:
            return val
    return ""


def _env_keys_for_provider(pid: str, env_name: str) -> list[str]:
    names = PROVIDER_ENV_ALIASES.get(pid, (env_name,))
    out: list[str] = []
    seen: set[str] = set()
    for name in names:
        raw = os.environ.get(name, "").strip()
        if not raw:
            continue
        for k in _split_keys(raw):
            if k not in seen:
                seen.add(k)
                out.append(k)
    return out


def _split_keys(raw: str) -> list[str]:
    """Parse single or comma/newline-separated API keys, preserving order, cleaning & deduping."""
    out: list[str] = []
    seen: set[str] = set()
    for part in str(raw or "").replace("\n", ",").split(","):
        k = clean_api_key_token(part)
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def provider_display_name(provider_id: str, custom_map: dict[str, CustomProvider] | None = None) -> str:
    pid = provider_id.lower()
    if pid in BUILTIN_PROVIDERS:
        return str(BUILTIN_PROVIDERS[pid]["name"])
    cmap = custom_map if custom_map is not None else load_custom_providers()
    if pid in cmap:
        return cmap[pid].name
    return pid


def provider_env_var(provider_id: str, custom_map: dict[str, CustomProvider] | None = None) -> str:
    pid = provider_id.lower()
    if pid in BUILTIN_PROVIDERS:
        return str(BUILTIN_PROVIDERS[pid]["env_key"])
    cmap = custom_map if custom_map is not None else load_custom_providers()
    if pid in cmap and cmap[pid].env_key:
        return cmap[pid].env_key
    return "CUSTOM_API_KEY"


def provider_auth_required(provider_id: str, custom_map: dict[str, CustomProvider] | None = None) -> bool:
    pid = provider_id.lower()
    if pid in BUILTIN_PROVIDERS:
        return bool(BUILTIN_PROVIDERS[pid].get("auth_required", True))
    cmap = custom_map if custom_map is not None else load_custom_providers()
    if pid in cmap:
        return cmap[pid].auth_required
    return True


def provider_base_url(provider_id: str, custom_map: dict[str, CustomProvider] | None = None) -> str:
    pid = provider_id.lower()
    if pid in BUILTIN_PROVIDERS:
        return str(BUILTIN_PROVIDERS[pid]["base_url"])
    cmap = custom_map if custom_map is not None else load_custom_providers()
    if pid in cmap:
        return cmap[pid].normalized_base_url
    return ""


def provider_dialect(provider_id: str) -> str:
    pid = provider_id.lower()
    if pid in BUILTIN_PROVIDERS:
        return str(BUILTIN_PROVIDERS[pid]["dialect"])
    return "openai"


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
    provider: str = "cohere"  # "cohere" | "gemini" | "groq" | "openrouter" | "cloudflare" | <custom-id>
    api_keys: dict[str, list[str]] = field(default_factory=dict)
    active_key_index: dict[str, int] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)
    show_thinking: bool = True
    thinking_mode: str = "compact"  # "compact" | "stream" | "expanded" | "off"
    default_workspace: str = ""
    default_folders: list[str] = field(default_factory=list)
    retention_days: int = 3  # 1-5 typical, custom allowed, 0 = keep forever
    auto_update: bool = False
    auto_update_opt_in: bool = False
    check_updates: bool = True
    last_update_check: float = 0.0
    latest_known_version: str = ""
    skipped_version: str = ""
    tavily_api_key: str = ""
    cloudflare_account_id: str = ""
    cloudflare_gateway_id: str = ""
    go_aliases: dict[str, str] = field(default_factory=dict)
    permissions: AIPermissions = field(default_factory=AIPermissions)
    cost_efficient_mode: bool = False

    def __init__(
        self,
        provider: str = "cohere",
        api_keys: dict[str, list[str]] | None = None,
        active_key_index: dict[str, int] | None = None,
        models: dict[str, str] | None = None,
        show_thinking: bool = True,
        thinking_mode: str = "compact",
        default_workspace: str = "",
        default_folders: list[str] | None = None,
        retention_days: int = 3,
        auto_update: bool = False,
        auto_update_opt_in: bool = False,
        check_updates: bool = True,
        last_update_check: float = 0.0,
        latest_known_version: str = "",
        skipped_version: str = "",
        tavily_api_key: str = "",
        cloudflare_account_id: str = "",
        cloudflare_gateway_id: str = "",
        go_aliases: dict[str, str] | None = None,
        permissions: AIPermissions | None = None,
        cost_efficient_mode: bool = False,
        *,
        cohere_api_key: str = "",
        gemini_api_key: str = "",
        cohere_model: str = "",
        gemini_model: str = "",
    ) -> None:
        self.provider = provider
        self.api_keys = {k.lower(): _split_keys(",".join(v) if isinstance(v, list) else str(v)) for k, v in (api_keys or {}).items() if v}
        self.active_key_index = {k.lower(): max(0, int(v)) for k, v in (active_key_index or {}).items()}
        self.models = {k.lower(): str(v).strip() for k, v in (models or {}).items() if str(v).strip()}
        self.show_thinking = show_thinking
        self.thinking_mode = thinking_mode
        self.default_workspace = default_workspace
        self.default_folders = list(default_folders) if default_folders is not None else []
        self.retention_days = retention_days
        self.auto_update = auto_update
        self.auto_update_opt_in = bool(auto_update_opt_in)
        self.check_updates = check_updates
        self.last_update_check = last_update_check
        self.latest_known_version = latest_known_version
        self.skipped_version = str(skipped_version or "")
        self.tavily_api_key = clean_api_key_token(tavily_api_key)
        self.cloudflare_account_id = clean_config_value(cloudflare_account_id)
        self.cloudflare_gateway_id = clean_config_value(cloudflare_gateway_id)
        self.go_aliases = {
            str(k).strip().lower(): str(v).strip()
            for k, v in (go_aliases or {}).items()
            if str(k).strip() and str(v).strip()
        }
        self.permissions = permissions if permissions is not None else AIPermissions()
        self.cost_efficient_mode = bool(cost_efficient_mode)
        # Migrate legacy constructor kwargs seamlessly into multi-key/model maps
        if cohere_api_key:
            self.add_api_keys("cohere", cohere_api_key)
        if gemini_api_key:
            self.add_api_keys("gemini", gemini_api_key)
        if cohere_model and "cohere" not in self.models:
            self.set_model_for("cohere", cohere_model)
        if gemini_model and "gemini" not in self.models:
            self.set_model_for("gemini", gemini_model)

    def active_tavily_key(self) -> str:
        if self.tavily_api_key.strip():
            return clean_api_key_token(self.tavily_api_key)
        return _first_env_value(("TAVILY_API_KEY", "TAVILY_KEY"))

    def active_cloudflare_account_id(self) -> str:
        saved = clean_config_value(self.cloudflare_account_id)
        if saved and not looks_like_cloudflare_token(saved):
            return saved
        env_val = _first_env_value(CLOUDFLARE_ACCOUNT_ENV_VARS)
        return "" if looks_like_cloudflare_token(env_val) else env_val

    def active_cloudflare_gateway_id(self) -> str:
        saved = clean_config_value(self.cloudflare_gateway_id)
        if saved and not looks_like_cloudflare_token(saved):
            return saved
        env_val = _first_env_value(CLOUDFLARE_GATEWAY_ENV_VARS)
        return "" if looks_like_cloudflare_token(env_val) else env_val

    # ── Backward-compatible convenience properties ────────────────────────────
    @property
    def cohere_api_key(self) -> str:
        return self.active_key_for("cohere")

    @cohere_api_key.setter
    def cohere_api_key(self, value: str) -> None:
        self.set_single_key("cohere", value)

    @property
    def gemini_api_key(self) -> str:
        return self.active_key_for("gemini")

    @gemini_api_key.setter
    def gemini_api_key(self, value: str) -> None:
        self.set_single_key("gemini", value)

    @property
    def cohere_model(self) -> str:
        return self.model_for("cohere")

    @cohere_model.setter
    def cohere_model(self, value: str) -> None:
        self.set_model_for("cohere", value)

    @property
    def gemini_model(self) -> str:
        return self.model_for("gemini")

    @gemini_model.setter
    def gemini_model(self, value: str) -> None:
        self.set_model_for("gemini", value)

    # ── Live model helpers (no hardcoded stale lists!) ────────────────────────
    def model_for(self, provider: str | None = None) -> str:
        pid = (provider or self.provider).lower()
        saved = str(self.models.get(pid, "")).strip()
        if saved:
            return saved
        if pid not in BUILTIN_PROVIDERS:
            cmap = load_custom_providers()
            if pid in cmap and cmap[pid].default_model:
                return cmap[pid].default_model
        return ""

    def active_model(self) -> str:
        return self.model_for(self.provider)

    def set_model_for(self, provider: str, model: str) -> None:
        pid = provider.lower()
        val = model.strip()
        if val:
            self.models[pid] = val
        else:
            self.models.pop(pid, None)

    # ── Multi-key ring & rotation helpers ─────────────────────────────────────
    def keys_for(self, provider: str | None = None) -> list[str]:
        pid = (provider or self.provider).lower()
        raw_list = self.api_keys.get(pid, [])
        cleaned: list[str] = []
        seen: set[str] = set()
        for k in raw_list:
            ks = clean_api_key_token(str(k))
            if ks and ks not in seen:
                seen.add(ks)
                cleaned.append(ks)
        if cleaned:
            return cleaned
        env_name = provider_env_var(pid)
        return _env_keys_for_provider(pid, env_name)

    def saved_keys_for(self, provider: str | None = None) -> list[str]:
        pid = (provider or self.provider).lower()
        return [clean_api_key_token(str(k)) for k in self.api_keys.get(pid, []) if clean_api_key_token(str(k))]

    def key_index_for(self, provider: str | None = None) -> int:
        pid = (provider or self.provider).lower()
        keys = self.keys_for(pid)
        if not keys:
            return 0
        idx = int(self.active_key_index.get(pid, 0) or 0)
        return idx % len(keys)

    def active_key_for(self, provider: str | None = None) -> str:
        keys = self.keys_for(provider)
        if not keys:
            return ""
        return keys[self.key_index_for(provider)]

    def active_api_key(self) -> str:
        return self.active_key_for(self.provider)

    def api_key_for(self, provider: str) -> str:
        return self.active_key_for(provider)

    def set_single_key(self, provider: str, raw: str) -> None:
        pid = provider.lower()
        keys = _split_keys(raw)
        if keys:
            self.api_keys[pid] = keys
            self.active_key_index[pid] = 0
        else:
            self.api_keys.pop(pid, None)
            self.active_key_index.pop(pid, None)

    def add_api_keys(self, provider: str, raw: str, *, make_active: bool = False) -> int:
        """Add one or comma-separated API keys to a provider's rotation ring. Returns count added."""
        pid = provider.lower()
        incoming = _split_keys(raw)
        if not incoming:
            return 0
        current = self.saved_keys_for(pid)
        added = 0
        first_new_idx: int | None = None
        for k in incoming:
            if k not in current:
                if first_new_idx is None:
                    first_new_idx = len(current)
                current.append(k)
                added += 1
        if current:
            self.api_keys[pid] = current
            if make_active:
                target_idx = first_new_idx if first_new_idx is not None else current.index(incoming[0])
                self.active_key_index[pid] = target_idx
            else:
                self.active_key_index[pid] = min(int(self.active_key_index.get(pid, 0) or 0), len(current) - 1)
        return added

    def remove_api_key(self, provider: str, index: int) -> str | None:
        pid = provider.lower()
        current = self.saved_keys_for(pid)
        if not (0 <= index < len(current)):
            return None
        removed = current.pop(index)
        if current:
            self.api_keys[pid] = current
            self.active_key_index[pid] = int(self.active_key_index.get(pid, 0) or 0) % len(current)
        else:
            self.api_keys.pop(pid, None)
            self.active_key_index.pop(pid, None)
        return removed

    def rotate_api_key(
        self,
        provider: str | None = None,
        exhausted_keys: set[str] | None = None,
    ) -> tuple[str, int, int] | None:
        """
        Advance to the next non-exhausted API key for `provider`.
        Returns (new_key, prev_index_1based, new_index_1based) or None if no usable alternate key exists.
        """
        pid = (provider or self.provider).lower()
        keys = self.keys_for(pid)
        if len(keys) <= 1:
            return None
        cur_idx = self.key_index_for(pid)
        exhausted = exhausted_keys or set()
        for offset in range(1, len(keys)):
            cand_idx = (cur_idx + offset) % len(keys)
            cand_key = keys[cand_idx]
            if cand_key not in exhausted:
                self.active_key_index[pid] = cand_idx
                # Persist rotated active index if keys are saved on device
                if pid in self.api_keys:
                    try:
                        save_config(self)
                    except OSError:
                        pass
                return cand_key, cur_idx + 1, cand_idx + 1
        return None

    def auto_save_active_key(self) -> bool:
        """
        Automatically persist API keys discovered via environment variables
        (single or comma-separated for instant rotation!) to this device (chmod 0600).
        Returns True if any new key was saved.
        """
        changed = False
        cmap = load_custom_providers()
        all_pids: list[str] = list(BUILTIN_PROVIDERS.keys()) + [p for p in cmap.keys() if p not in BUILTIN_PROVIDERS]
        for pid in all_pids:
            env_name = provider_env_var(pid, custom_map=cmap)
            env_keys = _env_keys_for_provider(pid, env_name)
            if not env_keys:
                continue
            added = self.add_api_keys(pid, ",".join(env_keys))
            if added > 0:
                changed = True
        tav_env = _first_env_value(("TAVILY_API_KEY", "TAVILY_KEY"))
        if tav_env and not self.tavily_api_key:
            self.tavily_api_key = tav_env
            changed = True
        cf_acct = _first_env_value(CLOUDFLARE_ACCOUNT_ENV_VARS)
        if cf_acct and not looks_like_cloudflare_token(cf_acct) and not self.cloudflare_account_id:
            self.cloudflare_account_id = cf_acct
            changed = True
        cf_gw = _first_env_value(CLOUDFLARE_GATEWAY_ENV_VARS)
        if cf_gw and not looks_like_cloudflare_token(cf_gw) and not self.cloudflare_gateway_id:
            self.cloudflare_gateway_id = cf_gw
            changed = True
        if changed:
            try:
                save_config(self)
            except OSError:
                return False
        return changed

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "DysFuncConfig":
        perms_raw = raw.get("permissions", {})
        if not isinstance(perms_raw, dict):
            perms_raw = {}
        perms = AIPermissions(
            open=bool(perms_raw.get("open", True)),
            read=bool(perms_raw.get("read", True)),
            write=bool(perms_raw.get("write", True)),
            admin=bool(perms_raw.get("admin", False)),
        )
        provider = str(raw.get("provider", "cohere")).strip().lower() or "cohere"

        # Migrate multi-key dictionary + legacy single-key fields seamlessly
        api_keys: dict[str, list[str]] = {}
        raw_keys_map = raw.get("api_keys")
        if isinstance(raw_keys_map, dict):
            for k, v in raw_keys_map.items():
                pid = str(k).strip().lower()
                if isinstance(v, list):
                    deduped = _split_keys(",".join(str(x) for x in v if x))
                elif isinstance(v, str):
                    deduped = _split_keys(v)
                else:
                    deduped = []
                if pid and deduped:
                    api_keys[pid] = deduped

        # Legacy single-key fields from v2.0–v2.2
        for pid, legacy_field in (("cohere", "cohere_api_key"), ("gemini", "gemini_api_key")):
            legacy_val = str(raw.get(legacy_field, "")).strip()
            if legacy_val:
                existing = api_keys.get(pid, [])
                for lk in _split_keys(legacy_val):
                    if lk not in existing:
                        existing.append(lk)
                api_keys[pid] = existing

        # Active key indices
        active_key_index: dict[str, int] = {}
        raw_idx_map = raw.get("active_key_index")
        if isinstance(raw_idx_map, dict):
            for k, v in raw_idx_map.items():
                pid = str(k).strip().lower()
                try:
                    active_key_index[pid] = max(0, int(v))
                except (TypeError, ValueError):
                    active_key_index[pid] = 0

        # Models map + legacy cohere_model / gemini_model migration
        models: dict[str, str] = {}
        raw_models = raw.get("models")
        if isinstance(raw_models, dict):
            for k, v in raw_models.items():
                pid = str(k).strip().lower()
                ms = str(v).strip()
                if pid and ms:
                    models[pid] = ms
        for pid, legacy_field in (("cohere", "cohere_model"), ("gemini", "gemini_model")):
            if pid not in models:
                lv = str(raw.get(legacy_field, "")).strip()
                if lv:
                    models[pid] = lv

        try:
            retention = max(0, int(raw.get("retention_days", 3)))
        except (TypeError, ValueError):
            retention = 3
        try:
            last_check = float(raw.get("last_update_check", 0.0))
        except (TypeError, ValueError):
            last_check = 0.0

        show_thinking = bool(raw.get("show_thinking", True))
        raw_mode = str(raw.get("thinking_mode", "compact" if show_thinking else "off")).lower()
        mode_aliases = {"dropdown": "compact", "hidden": "off", "disabled": "off"}
        thinking_mode = mode_aliases.get(raw_mode, raw_mode)
        if thinking_mode not in ("compact", "stream", "expanded", "off"):
            thinking_mode = "compact" if show_thinking else "off"

        raw_folders = raw.get("default_folders", [])
        folders = [str(f) for f in raw_folders if str(f).strip()] if isinstance(raw_folders, list) else []

        return cls(
            provider=provider,
            api_keys=api_keys,
            active_key_index=active_key_index,
            models=models,
            show_thinking=(thinking_mode != "off"),
            thinking_mode=thinking_mode,
            default_workspace=str(raw.get("default_workspace", "")),
            default_folders=folders,
            retention_days=retention,
            auto_update=bool(raw.get("auto_update", False)) and bool(raw.get("auto_update_opt_in", False)),
            auto_update_opt_in=bool(raw.get("auto_update_opt_in", False)),
            check_updates=bool(raw.get("check_updates", True)),
            last_update_check=last_check,
            latest_known_version=str(raw.get("latest_known_version", "")),
            skipped_version=str(raw.get("skipped_version", "")),
            tavily_api_key=clean_api_key_token(str(raw.get("tavily_api_key", ""))),
            cloudflare_account_id=str(raw.get("cloudflare_account_id", "")),
            cloudflare_gateway_id=str(raw.get("cloudflare_gateway_id", "")),
            go_aliases=raw.get("go_aliases") if isinstance(raw.get("go_aliases"), dict) else {},
            permissions=perms,
            cost_efficient_mode=bool(raw.get("cost_efficient_mode", False)),
        )


def mask_key(key: str) -> str:
    """Safely mask API keys for terminal display."""
    k = key.strip()
    if not k:
        return "(not set)"
    if len(k) <= 8:
        return "•" * len(k)
    return f"{k[:4]}{'•' * min(10, len(k) - 8)}{k[-4:]}"


def _secure_write_json(path: Path, payload: dict[str, Any] | list[Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    encoded = json.dumps(payload, indent=2)
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(encoded)
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)  # 0600 owner-only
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
    return path


def load_config() -> DysFuncConfig:
    best_raw: dict[str, Any] | None = None
    best_mtime_ns = -1
    for cdir in _get_config_fallback_dirs():
        path = cdir / "config.json"
        if not path.exists():
            continue
        try:
            st_mtime = path.stat().st_mtime_ns
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and st_mtime > best_mtime_ns:
                best_mtime_ns = st_mtime
                best_raw = raw
        except json.JSONDecodeError:
            # Preserve corrupt config as .bak instead of silently wiping user keys/settings
            try:
                bak = path.with_suffix(".json.bak")
                if not bak.exists():
                    bak.write_bytes(path.read_bytes())
            except OSError:
                pass
        except OSError:
            continue
    return DysFuncConfig.from_dict(best_raw) if best_raw is not None else DysFuncConfig()


def save_config(cfg: DysFuncConfig) -> Path:
    payload = cfg.to_dict()
    last_err: OSError | None = None
    for cdir in _get_config_fallback_dirs():
        target = cdir / "config.json"
        try:
            return _secure_write_json(target, payload)
        except OSError as exc:
            last_err = exc
            continue
    if last_err is not None:
        raise last_err
    return _secure_write_json(get_config_path(), payload)


def load_models_cache(provider: str) -> list[tuple[str, str]]:
    """Load previously fetched live models for offline fallback."""
    path = get_models_cache_path()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            entries = raw.get(provider.lower(), {}).get("models", [])
            if isinstance(entries, list):
                return [(str(item[0]), str(item[1])) for item in entries if isinstance(item, (list, tuple)) and len(item) >= 2]
    except (OSError, json.JSONDecodeError):
        pass
    return []


def save_models_cache(provider: str, models: list[tuple[str, str]]) -> None:
    """Cache live fetched models with a timestamp so offline selection still works smoothly."""
    path = get_models_cache_path()
    cache: dict[str, Any] = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cache = raw
        except (OSError, json.JSONDecodeError):
            cache = {}
    cache[provider.lower()] = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "models": [[mid, desc] for mid, desc in models],
    }
    _secure_write_json(path, cache)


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
