"""Cross-platform OS detection, safety guards, and sudo/user environment helpers (Linux, macOS, Windows)."""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

try:
    import pwd
except ImportError:  # Windows has no pwd module
    pwd = None  # type: ignore[assignment]


# Directories that DysFunction refuses to reorganize or clean without Admin permission.
PROTECTED_LINUX_PATHS = frozenset({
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

PROTECTED_MACOS_PATHS = frozenset({
    "/",
    "/System",
    "/Library",
    "/Applications",
    "/bin",
    "/sbin",
    "/usr",
    "/etc",
    "/var",
    "/dev",
    "/private/etc",
    "/private/var",
    "/cores",
})

PROTECTED_LINUX_PREFIXES = (
    "/proc/",
    "/sys/",
    "/dev/",
    "/boot/",
    "/usr/",
    "/etc/",
    "/bin/",
    "/sbin/",
    "/lib/",
    "/lib64/",
    "/var/lib/",
)

PROTECTED_MACOS_PREFIXES = (
    "/System/",
    "/Library/",
    "/Applications/",
    "/usr/",
    "/bin/",
    "/sbin/",
    "/private/etc/",
    "/private/var/db/",
)

PROTECTED_WINDOWS_NAMES = frozenset({
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "system volume information",
    "$recycle.bin",
    "recovery",
})


def get_os_name() -> str:
    """Return normalized OS name: 'linux', 'macos', or 'windows'."""
    sys_name = platform.system().lower()
    if sys_name == "darwin" or sys.platform == "darwin":
        return "macos"
    if sys_name == "windows" or sys.platform.startswith("win"):
        return "windows"
    if sys_name == "linux" or sys.platform.startswith("linux"):
        return "linux"
    return sys_name or sys.platform


def get_os_display_name() -> str:
    name = get_os_name()
    return {"linux": "Linux", "macos": "macOS", "windows": "Windows"}.get(name, name.title())


def is_linux() -> bool:
    return get_os_name() == "linux"


def is_macos() -> bool:
    return get_os_name() == "macos"


def is_windows() -> bool:
    return get_os_name() == "windows"


def is_posix() -> bool:
    return os.name == "posix"


def is_supported_os() -> bool:
    return get_os_name() in ("linux", "macos", "windows")


def require_supported_os() -> None:
    """Verify running on Linux, macOS, or Windows."""
    if not is_supported_os():
        detected = platform.system() or sys.platform
        print(
            f"\nHey there! DysFunction supports Linux, macOS, and Windows.\n"
            f"It looks like you're running on {detected}, which isn't supported yet.\n",
            file=sys.stderr,
        )
        raise SystemExit(1)


# Backward-compatible alias for older imports
def require_linux() -> None:
    require_supported_os()


def is_root() -> bool:
    if hasattr(os, "geteuid"):
        try:
            return os.geteuid() == 0
        except OSError:
            return False
    if is_windows():
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except Exception:
            return False
    return False


def get_real_user_info() -> tuple[str, Path, int | None]:
    """
    Resolve the actual human user even when invoked via `sudo dysfunc`.
    Returns (username, home_path, uid_or_None). Works on Linux, macOS, and Windows.
    """
    if pwd is not None:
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
            pass

    home = Path(os.path.expanduser("~"))
    user = os.environ.get("USERNAME") or os.environ.get("USER") or home.name or "user"
    return user, home, None


def enable_windows_ansi() -> bool:
    """
    Enable VT100 ANSI colors & UTF-8 console output on Windows 10/11.
    Safe no-op on Linux/macOS. Returns True if ANSI is ready.
    """
    if not is_windows():
        return True
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        ok = False
        for std_id in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            handle = kernel32.GetStdHandle(std_id)
            if handle in (0, -1):
                continue
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                if kernel32.SetConsoleMode(handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING):
                    ok = True
        return ok
    except Exception:
        return False


def get_os_profile() -> dict[str, str]:
    """Return OS-specific optimization metadata for Linux, macOS, and Windows."""
    name = get_os_name()
    if name == "macos":
        return {
            "os": "macos",
            "display": "macOS",
            "pkg_manager": "brew",
            "backup_tool": "Time Machine",
            "backup_note": (
                "System files cannot be rolled back by DysFunction Undo. "
                "For macOS system-level protection, enable Time Machine (or APFS local snapshots)."
            ),
            "trash_label": "~/.Trash",
            "elevated_hint": "sudo dysfunc",
            "python_install": "brew install python3",
            "install_cmd": "curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sudo sh",
        }
    if name == "windows":
        return {
            "os": "windows",
            "display": "Windows",
            "pkg_manager": "winget",
            "backup_tool": "File History / System Restore",
            "backup_note": (
                "System files cannot be rolled back by DysFunction Undo. "
                "For Windows system-level protection, enable File History or System Restore."
            ),
            "trash_label": "Recycle Bin (C:\\$Recycle.Bin)",
            "elevated_hint": "Run PowerShell as Administrator → dysfunc",
            "python_install": "winget install Python.Python.3.12",
            "install_cmd": "irm https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.ps1 | iex",
        }
    return {
        "os": "linux",
        "display": "Linux",
        "pkg_manager": "apt/dnf/pacman",
        "backup_tool": "Timeshift",
        "backup_note": (
            "System files cannot be rolled back by DysFunction Undo. "
            "For Linux system-level protection, install and use Timeshift (or Btrfs/ZFS snapshots)."
        ),
        "trash_label": "~/.local/share/Trash",
        "elevated_hint": "sudo dysfunc",
        "python_install": "sudo apt install python3",
        "install_cmd": "curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sudo sh",
    }


def backup_tool_note(os_name: str | None = None) -> str:
    """Return an OS-appropriate backup/snapshot reminder."""
    if os_name is None:
        return get_os_profile()["backup_note"]
    n = os_name.lower()
    if n in ("macos", "darwin"):
        return "System files cannot be rolled back by DysFunction Undo. Use Time Machine (or APFS snapshots)."
    if n in ("windows", "win32"):
        return "System files cannot be rolled back by DysFunction Undo. Use File History or System Restore."
    return "System files cannot be rolled back by DysFunction Undo. For Linux system-level protection, install and use Timeshift (or Btrfs/ZFS snapshots)."


def is_protected_path(path: Path | str) -> bool:
    """Guard against accidentally wiping critical Linux, macOS, or Windows system directories."""
    raw = str(path)
    # Windows path check (works both on Windows and in cross-platform unit tests)
    if len(raw) >= 2 and raw[1] == ":" and (len(raw) == 2 or raw[2] in ("\\", "/")):
        norm_win = raw.replace("/", "\\").rstrip("\\")
        if len(norm_win) == 2:  # Drive root like C:\
            return True
        parts = [p.lower() for p in norm_win.split("\\") if p]
        if len(parts) >= 2 and parts[1] in PROTECTED_WINDOWS_NAMES:
            return True
        return False

    path_obj = Path(raw)
    try:
        resolved = str(path_obj.resolve()) if path_obj.exists() else raw
    except OSError:
        resolved = raw

    normalized = resolved.rstrip("/") or "/"

    if is_macos():
        if normalized in PROTECTED_MACOS_PATHS:
            return True
        for prefix in PROTECTED_MACOS_PREFIXES:
            if normalized.startswith(prefix):
                return True
        return False

    if normalized in PROTECTED_LINUX_PATHS or normalized in PROTECTED_MACOS_PATHS:
        return True
    for prefix in PROTECTED_LINUX_PREFIXES:
        if normalized.startswith(prefix):
            return True
    if normalized.startswith("/System/") or normalized.startswith("/private/etc/"):
        return True
    return False
