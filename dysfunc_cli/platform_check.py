"""Linux-only safety checks and sudo/user environment helpers."""

from __future__ import annotations

import os
import platform
import pwd
import sys
from pathlib import Path


# Directories that DysFunc will refuse to reorganize or clean directly.
PROTECTED_SYSTEM_PATHS = frozenset({
    "/",
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/lib",
    "/lib32",
    "/lib64",
    "/libx32",
    "/opt",
    "/proc",
    "/root",
    "/run",
    "/sbin",
    "/snap",
    "/srv",
    "/sys",
    "/usr",
    "/var",
})


def is_linux() -> bool:
    """Return True strictly on Linux."""
    return sys.platform.startswith("linux") and platform.system().lower() == "linux"


def require_linux() -> None:
    """Exit with a clear, friendly message if someone runs this outside Linux."""
    if not is_linux():
        detected = platform.system() or sys.platform
        print(
            f"\nHey there! DysFunc is built exclusively for Linux.\n"
            f"It looks like you're running on {detected}, so I'm sitting this one out.\n"
            f"Hop onto a Linux machine (or WSL? nope, native Linux drives work best!) and try again.\n",
            file=sys.stderr,
        )
        raise SystemExit(1)


def is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def get_real_user_info() -> tuple[str, Path, int | None]:
    """
    Resolve the actual human user even when invoked via `sudo dysfunc`.
    Returns (username, home_path, uid).
    """
    sudo_user = os.environ.get("SUDO_USER")
    if is_root() and sudo_user and sudo_user != "root":
        try:
            entry = pwd.getpwnam(sudo_user)
            return entry.pw_name, Path(entry.pw_dir), entry.pw_uid
        except KeyError:
            pass
    try:
        uid = os.getuid()
        entry = pwd.getpwuid(uid)
        return entry.pw_name, Path(entry.pw_dir), uid
    except (KeyError, AttributeError):
        home = Path(os.path.expanduser("~"))
        return os.environ.get("USER", "user"), home, None


def is_protected_path(path: Path) -> bool:
    """Guard against accidentally wiping Linux system directories."""
    try:
        resolved = str(path.resolve())
    except OSError:
        resolved = str(path)
    normalized = resolved.rstrip("/") or "/"
    if normalized in PROTECTED_SYSTEM_PATHS:
        return True
    # Protect direct system subtrees (like /usr/bin, /etc/ssh, /proc/1)
    for prefix in ("/proc/", "/sys/", "/dev/", "/boot/", "/usr/", "/etc/", "/bin/", "/sbin/", "/lib/", "/lib64/", "/var/lib/"):
        if normalized.startswith(prefix):
            return True
    return False
