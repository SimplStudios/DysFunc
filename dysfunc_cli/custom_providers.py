"""Markdown-configured custom OpenAI-compatible AI providers (~/.config/dysfunc/PROVIDERS.md)."""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from .platform_check import get_real_user_info, is_macos, is_windows


PROVIDERS_MD_FILENAME = "PROVIDERS.md"

DEFAULT_PROVIDERS_MD = """# DysFunc Custom AI Providers

Add any **OpenAI-compatible** provider below — no coding required.
DysFunc automatically loads every `## provider-id` section and fetches live models from `{base_url}/models`.

> Tip: For local servers like Ollama or LM Studio, set `auth_required: false` so you don't need an API key.
> For API key rotation, paste multiple comma-separated keys in the env var (e.g. `export MISTRAL_API_KEY="k1,k2"`)
> or add multiple keys inside `dysfunc settings` / `/keys`.

<!-- Uncomment any block below by removing the opening and closing HTML comment markers, or add your own `## my-provider` section.

## ollama
name: Ollama (Local)
base_url: http://localhost:11434/v1
env_key: OLLAMA_API_KEY
default_model:
auth_required: false
notes: Local models via Ollama (`ollama serve`). No key needed.

## lmstudio
name: LM Studio (Local)
base_url: http://localhost:1234/v1
env_key: LMSTUDIO_API_KEY
default_model:
auth_required: false
notes: Local server running inside LM Studio.

## mistral
name: Mistral AI
base_url: https://api.mistral.ai/v1
env_key: MISTRAL_API_KEY
default_model:
auth_required: true
notes: Live models fetched from https://api.mistral.ai/v1/models.

## together
name: Together AI
base_url: https://api.together.xyz/v1
env_key: TOGETHER_API_KEY
default_model:
auth_required: true
notes: Open-weight cloud models.

## deepseek
name: DeepSeek
base_url: https://api.deepseek.com/v1
env_key: DEEPSEEK_API_KEY
default_model:
auth_required: true
notes: DeepSeek OpenAI-compatible API.
-->
"""


@dataclass
class CustomProvider:
    id: str
    name: str
    base_url: str
    env_key: str = ""
    default_model: str = ""
    auth_required: bool = True
    notes: str = ""

    @property
    def normalized_base_url(self) -> str:
        return self.base_url.strip().rstrip("/")

    @property
    def chat_url(self) -> str:
        base = self.normalized_base_url
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    @property
    def models_url(self) -> str:
        base = self.normalized_base_url
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")].rstrip("/")
        if base.endswith("/models"):
            return base
        return f"{base}/models"


def _get_config_dir() -> Path:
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


def get_providers_md_path() -> Path:
    return _get_config_dir() / PROVIDERS_MD_FILENAME


def _chown_if_sudo(path: Path) -> None:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        _user, _home, uid = get_real_user_info()
        if uid is not None and uid != 0:
            try:
                import pwd

                gid = pwd.getpwuid(uid).pw_gid
                os.chown(path.parent, uid, gid)
                os.chown(path, uid, gid)
            except (ImportError, OSError, KeyError):
                pass


def ensure_providers_md() -> Path:
    """Create starter ~/.config/dysfunc/PROVIDERS.md if it doesn't exist yet."""
    path = get_providers_md_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_PROVIDERS_MD, encoding="utf-8")
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        _chown_if_sudo(path)
    return path


def _strip_html_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)


def _slugify_id(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw.strip().lower()).strip("-_")
    return slug or "custom-provider"


def _parse_bool(raw: str, default: bool = True) -> bool:
    val = raw.strip().lower()
    if val in ("false", "no", "0", "off", "none"):
        return False
    if val in ("true", "yes", "1", "on"):
        return True
    return default


def parse_providers_md(text: str) -> dict[str, CustomProvider]:
    """Parse `## provider-id` sections containing `key: value` lines from PROVIDERS.md."""
    cleaned = _strip_html_comments(text)
    providers: dict[str, CustomProvider] = {}
    current_id: str | None = None
    fields: dict[str, str] = {}

    def _flush() -> None:
        if not current_id:
            return
        base_url = fields.get("base_url", "").strip()
        if not base_url:
            return
        slug = _slugify_id(current_id)
        name = fields.get("name", "").strip() or current_id.strip()
        providers[slug] = CustomProvider(
            id=slug,
            name=name,
            base_url=base_url.rstrip("/"),
            env_key=fields.get("env_key", "").strip(),
            default_model=fields.get("default_model", "").strip(),
            auth_required=_parse_bool(fields.get("auth_required", "true"), default=True),
            notes=fields.get("notes", "").strip(),
        )

    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("## "):
            _flush()
            current_id = line[3:].strip()
            fields = {}
            continue
        if current_id is None:
            continue
        # Strip optional leading list bullet `- ` or `* `
        if line.startswith(("- ", "* ")):
            line = line[2:].strip()
        if ":" in line:
            key, val = line.split(":", 1)
            k = key.strip().lower().replace(" ", "_").replace("-", "_")
            if k in ("name", "base_url", "env_key", "default_model", "auth_required", "notes"):
                fields[k] = val.strip()
    _flush()
    return providers


_CUSTOM_PROVIDERS_CACHE: dict[str, tuple[int, int, dict[str, CustomProvider]]] = {}


def load_custom_providers() -> dict[str, CustomProvider]:
    """Load custom providers from ~/.config/dysfunc/PROVIDERS.md (cached by mtime+size)."""
    path = ensure_providers_md()
    key = str(path)
    try:
        st = path.stat()
    except OSError:
        _CUSTOM_PROVIDERS_CACHE.pop(key, None)
        return {}
    cached = _CUSTOM_PROVIDERS_CACHE.get(key)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return dict(cached[2])
    try:
        parsed = parse_providers_md(path.read_text(encoding="utf-8"))
    except OSError:
        return {}
    _CUSTOM_PROVIDERS_CACHE[key] = (st.st_mtime_ns, st.st_size, parsed)
    return dict(parsed)


def _format_provider_block(provider: CustomProvider) -> str:
    slug = _slugify_id(provider.id)
    lines = [
        f"## {slug}",
        f"name: {provider.name or slug}",
        f"base_url: {provider.normalized_base_url}",
        f"env_key: {provider.env_key}",
        f"default_model: {provider.default_model}",
        f"auth_required: {'true' if provider.auth_required else 'false'}",
    ]
    if provider.notes:
        lines.append(f"notes: {provider.notes}")
    return "\n".join(lines) + "\n"


def save_custom_provider(provider: CustomProvider) -> Path:
    """Append or replace a custom provider section inside ~/.config/dysfunc/PROVIDERS.md."""
    path = ensure_providers_md()
    slug = _slugify_id(provider.id)
    provider = CustomProvider(
        id=slug,
        name=provider.name.strip() or slug,
        base_url=provider.normalized_base_url,
        env_key=provider.env_key.strip(),
        default_model=provider.default_model.strip(),
        auth_required=provider.auth_required,
        notes=provider.notes.strip(),
    )
    text = path.read_text(encoding="utf-8") if path.exists() else DEFAULT_PROVIDERS_MD
    block = _format_provider_block(provider)

    # Only replace outside HTML comments by checking parsed keys
    existing = parse_providers_md(text)
    if slug in existing:
        # Remove comment blocks temporarily isn't safe if we want to keep comments; do line scan
        out_lines: list[str] = []
        in_comment = False
        skipping = False
        replaced = False
        for line in text.splitlines(keepends=True):
            if "<!--" in line:
                in_comment = True
            if in_comment:
                out_lines.append(line)
                if "-->" in line:
                    in_comment = False
                continue
            stripped = line.strip()
            if stripped.startswith("## "):
                sec_slug = _slugify_id(stripped[3:])
                if sec_slug == slug:
                    skipping = True
                    if not replaced:
                        out_lines.append(block + "\n")
                        replaced = True
                    continue
                if skipping:
                    skipping = False
            if skipping:
                continue
            out_lines.append(line)
        new_text = "".join(out_lines)
        if not replaced:
            new_text = text.rstrip() + "\n\n" + block
    else:
        new_text = text.rstrip() + "\n\n" + block

    path.write_text(new_text, encoding="utf-8")
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    _chown_if_sudo(path)
    return path
