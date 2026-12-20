"""Semantic version checker and safe auto-updater for DysFunction (SimplStudios/DysFunc on GitHub)."""

from __future__ import annotations

import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import __repo_branch__, __repo_name__, __repo_owner__, __version__
from .ascii_art import Style
from .config import DysFuncConfig, save_config


UPDATE_CHECK_INTERVAL_SEC = 12 * 3600  # Check at most every 12h automatically
REMOTE_INIT_URL = (
    f"https://raw.githubusercontent.com/{__repo_owner__}/{__repo_name__}/"
    f"{__repo_branch__}/dysfunc_cli/__init__.py"
)
REMOTE_INSTALL_URL = (
    f"https://raw.githubusercontent.com/{__repo_owner__}/{__repo_name__}/"
    f"{__repo_branch__}/install.sh"
)
_VERSION_RE = re.compile(r'__version__\s*=\s*["\']([^"\']+)["\']')


def parse_semver(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in version.strip().lstrip("v").split("."):
        m = re.match(r"^(\d+)", chunk)
        parts.append(int(m.group(1)) if m else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def is_newer_version(remote: str, current: str = __version__) -> bool:
    if not remote:
        return False
    return parse_semver(remote) > parse_semver(current)


@dataclass
class UpdateCheckResult:
    checked: bool
    current_version: str
    latest_version: str = ""
    update_available: bool = False
    error: str = ""


def check_for_update(
    cfg: DysFuncConfig,
    force: bool = False,
    timeout: float = 2.5,
    fetch_url: str | None = None,
) -> UpdateCheckResult:
    """
    Check GitHub for a newer DysFunc release (cached for 12h unless force=True).
    Never raises or hangs offline.
    """
    now = time.time()
    if not force and (now - cfg.last_update_check) < UPDATE_CHECK_INTERVAL_SEC:
        latest = cfg.latest_known_version
        return UpdateCheckResult(
            checked=False,
            current_version=__version__,
            latest_version=latest,
            update_available=is_newer_version(latest, __version__),
        )

    url = fetch_url or REMOTE_INIT_URL
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"DysFunction/{__version__}"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(4096).decode("utf-8", errors="ignore")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return UpdateCheckResult(checked=False, current_version=__version__, error=str(exc))

    match = _VERSION_RE.search(body)
    if not match:
        return UpdateCheckResult(checked=False, current_version=__version__, error="Could not parse remote version.")

    latest = match.group(1).strip()
    cfg.last_update_check = now
    cfg.latest_known_version = latest
    try:
        save_config(cfg)
    except OSError:
        pass

    return UpdateCheckResult(
        checked=True,
        current_version=__version__,
        latest_version=latest,
        update_available=is_newer_version(latest, __version__),
    )


def perform_update(style: Style) -> tuple[bool, str]:
    """
    Download and run the official installer from SimplStudios/DysFunc.
    Uses install.ps1 on Windows, install.sh on Linux & macOS.
    """
    from .platform_check import is_windows

    if is_windows():
        ps_url = f"https://raw.githubusercontent.com/{__repo_owner__}/{__repo_name__}/{__repo_branch__}/install.ps1"
        ps_exe = "powershell"
        try:
            proc = subprocess.run(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"irm '{ps_url}' | iex"],
                check=False,
            )
        except (FileNotFoundError, OSError) as exc:
            return False, f"Failed to run PowerShell updater: {exc}"
        if proc.returncode != 0:
            return False, f"Windows updater exited with status {proc.returncode}."
        return True, "Updated cleanly! Re-run `dysfunc` to use the latest version."

    script_path = os.path.realpath(__file__)
    is_user_install = "/.local/" in script_path
    try:
        req = urllib.request.Request(REMOTE_INSTALL_URL, headers={"User-Agent": f"DysFunction/{__version__}"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            installer = resp.read().decode("utf-8")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, f"Couldn't fetch installer: {exc}"

    if is_user_install:
        cmd = ["sh", "-s", "--", "--user"]
    elif hasattr(os, "geteuid") and os.geteuid() == 0:
        cmd = ["sh"]
    else:
        cmd = ["sudo", "sh"]

    try:
        proc = subprocess.run(cmd, input=installer, text=True, capture_output=False, check=False)
    except (FileNotFoundError, OSError) as exc:
        return False, f"Failed to run updater: {exc}"

    if proc.returncode != 0:
        return False, f"Updater exited with status {proc.returncode}."
    return True, "Updated cleanly! Re-run `dysfunc` to use the latest version."


def maybe_auto_update_on_start(cfg: DysFuncConfig, style: Style) -> bool:
    """
    Quick update check on launch; auto-updates if enabled.
    Returns True if a new version was just installed (caller should exit so
    Python doesn't mix stale in-memory modules with freshly written files).
    """
    if not cfg.check_updates:
        return False
    if os.environ.get("DYSFUNC_NO_UPDATE_CHECK"):
        return False
    res = check_for_update(cfg, force=False, timeout=2.0)
    if not res.update_available:
        return False
    print(f"\n  {style.bright_yellow('Update available:')} v{res.current_version} → {style.bright_green(f'v{res.latest_version}')}")
    if cfg.auto_update:
        print(f"  {style.dim('Grabbing the latest version from GitHub...')}")
        ok, msg = perform_update(style)
        if ok:
            print(f"  {style.bright_green('✓')} {msg}\n")
            return True
        print(f"  {style.yellow('!')} {msg} You can try `dysfunc update` later.\n")
        return False
    print(f"  {style.dim('Run `dysfunc update` whenever you want to update.')}\n")
    return False
