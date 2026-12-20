"""Cross-platform folder & external drive discovery (Linux, macOS, Windows)."""

from __future__ import annotations

import json
import os
import shutil
import string
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .platform_check import get_real_user_info, is_macos, is_protected_path, is_windows
from .utils import format_bytes


@dataclass(frozen=True)
class LocationChoice:
    label: str
    path: Path
    kind: str  # "folder", "external", "phone", "home"
    detail: str = ""

    @property
    def display_tag(self) -> str:
        tags = {
            "external": "DRIVE",
            "phone": "PHONE/MTP",
            "home": "HOME",
            "folder": "FOLDER",
        }
        return tags.get(self.kind, "DIR")


def _fs_space_label(path: Path) -> str:
    """Return a short free/total space label across Linux, macOS, and Windows."""
    try:
        usage = shutil.disk_usage(str(path))
        if usage.total > 0:
            return f"{format_bytes(usage.free)} free / {format_bytes(usage.total)}"
    except OSError:
        pass
    return ""


def _parse_lsblk_mounts() -> list[LocationChoice]:
    """Query `lsblk -J` on Linux for mounted removable drives (USB, SD, MP3 players)."""
    found: list[LocationChoice] = []
    if is_windows() or is_macos():
        return found
    try:
        proc = subprocess.run(
            ["lsblk", "-J", "-o", "NAME,LABEL,MOUNTPOINT,TRAN,RM,SIZE,FSTYPE,TYPE"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return found
        data = json.loads(proc.stdout)
    except (FileNotFoundError, subprocess.SubprocessError, json.JSONDecodeError, OSError):
        return found

    def _walk(nodes: list[dict]) -> None:
        for node in nodes:
            mount = node.get("mountpoint")
            if isinstance(mount, str) and mount and mount not in ("/", "/boot", "/boot/efi", "[SWAP]"):
                mp = Path(mount)
                if not is_protected_path(mp) and mp.exists():
                    tran = (node.get("tran") or "").lower()
                    removable = bool(node.get("rm"))
                    label = node.get("label") or mp.name or node.get("name") or "Drive"
                    size = node.get("size") or ""
                    fstype = (node.get("fstype") or "").upper()
                    is_ext = (
                        removable
                        or tran in ("usb", "mmc")
                        or mount.startswith(("/media/", "/run/media/", "/mnt/"))
                    )
                    if is_ext:
                        parts = [p for p in (size, fstype, _fs_space_label(mp)) if p]
                        found.append(
                            LocationChoice(
                                label=str(label),
                                path=mp,
                                kind="external",
                                detail=" · ".join(parts[:2]),
                            )
                        )
            children = node.get("children")
            if isinstance(children, list):
                _walk(children)

    devices = data.get("blockdevices")
    if isinstance(devices, list):
        _walk(devices)
    return found


def _windows_drive_meta(drive_str: str) -> tuple[str, str]:
    """Return (kind_label, volume_name) for a Windows drive using kernel32 when available."""
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        dtype = int(kernel32.GetDriveTypeW(drive_str))
        kind_map = {2: "REMOVABLE", 3: "LOCAL", 4: "NETWORK", 5: "DISC"}
        kind_lbl = kind_map.get(dtype, "DRIVE")
        vol_buf = ctypes.create_unicode_buffer(256)
        ok = kernel32.GetVolumeInformationW(drive_str, vol_buf, 256, None, None, None, None, 0)
        vol_name = vol_buf.value.strip() if ok else ""
        return kind_lbl, vol_name
    except Exception:
        return "DRIVE", ""


_MACOS_SKIP_VOLUMES = frozenset({
    "Preboot",
    "Recovery",
    "VM",
    "Update",
    "xarts",
    "iSCPreboot",
    "Hardware",
})


def _scan_mount_roots(username: str, uid: int | None) -> list[LocationChoice]:
    """Check standard removable drive mount points on Linux, macOS, and Windows."""
    found: list[LocationChoice] = []

    if is_windows():
        sys_drive = os.environ.get("SystemDrive", "C:").upper()
        for letter in string.ascii_uppercase:
            drive_str = f"{letter}:\\"
            if f"{letter}:" == sys_drive:
                continue
            dp = Path(drive_str)
            if dp.exists():
                kind_lbl, vol_name = _windows_drive_meta(drive_str)
                if kind_lbl == "DISC":
                    continue
                label = f"{vol_name} ({letter}:)" if vol_name else f"Drive {letter}:"
                space = _fs_space_label(dp)
                detail = " · ".join(p for p in (kind_lbl, space) if p)
                found.append(
                    LocationChoice(
                        label=label,
                        path=dp,
                        kind="external",
                        detail=detail,
                    )
                )
        return found

    if is_macos():
        vols = Path("/Volumes")
        if vols.exists() and vols.is_dir():
            try:
                for entry in sorted(vols.iterdir(), key=lambda p: p.name.casefold()):
                    if not entry.is_dir() or entry.is_symlink():
                        continue
                    if entry.name in _MACOS_SKIP_VOLUMES or entry.name.startswith("com.apple."):
                        continue
                    # Skip the main root disk symlink (often "Macintosh HD")
                    try:
                        if entry.resolve() == Path("/"):
                            continue
                    except OSError:
                        pass
                    found.append(
                        LocationChoice(
                            label=entry.name,
                            path=entry,
                            kind="external",
                            detail=_fs_space_label(entry),
                        )
                    )
            except OSError:
                pass
        return found

    candidates: list[tuple[Path, str]] = [
        (Path("/media") / username, "external"),
        (Path("/run/media") / username, "external"),
        (Path("/media"), "external"),
        (Path("/mnt"), "external"),
    ]
    if uid is not None:
        candidates.append((Path(f"/run/user/{uid}/gvfs"), "phone"))

    for base, kind in candidates:
        if not base.exists() or not base.is_dir():
            continue
        try:
            entries = sorted(base.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir():
                continue
            if base == Path("/media") and entry.name == username:
                continue
            if is_protected_path(entry):
                continue
            label = entry.name
            if kind == "phone" and "mtp" in label.lower():
                label = f"Phone ({label.split(':')[-1][:28]})"
            found.append(
                LocationChoice(
                    label=label,
                    path=entry,
                    kind=kind,
                    detail=_fs_space_label(entry),
                )
            )
    return found


def _scan_user_folders(home: Path) -> list[LocationChoice]:
    """Gather common user folders plus extra top-level folders in Home."""
    found: list[LocationChoice] = []
    preferred = [
        "Downloads",
        "Music",
        "Pictures",
        "Videos",
        "Movies",
        "Documents",
        "Desktop",
    ]
    seen: set[Path] = set()
    for name in preferred:
        p = home / name
        if p.exists() and p.is_dir():
            found.append(LocationChoice(label=name, path=p, kind="folder", detail=str(p)))
            seen.add(p)

    if home.exists() and home.is_dir():
        found.append(
            LocationChoice(
                label=f"Home ({home.name})",
                path=home,
                kind="home",
                detail=_fs_space_label(home),
            )
        )
        seen.add(home)

    try:
        extras = sorted(home.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        extras = []
    for entry in extras:
        if entry in seen or not entry.is_dir() or entry.name.startswith("."):
            continue
        if len(found) >= 18:
            break
        found.append(LocationChoice(label=entry.name, path=entry, kind="folder", detail=str(entry)))
    return found


def discover_locations() -> list[LocationChoice]:
    """Return deduplicated removable drives first, followed by common user folders."""
    username, home, uid = get_real_user_info()
    all_choices: list[LocationChoice] = []
    seen_paths: set[str] = set()

    for choice in _parse_lsblk_mounts() + _scan_mount_roots(username, uid) + _scan_user_folders(home):
        try:
            key = str(choice.path.resolve())
        except OSError:
            key = str(choice.path)
        if key in seen_paths:
            continue
        seen_paths.add(key)
        all_choices.append(choice)

    return all_choices
