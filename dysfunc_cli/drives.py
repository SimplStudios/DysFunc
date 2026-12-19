"""Linux folder & external drive discovery (USB, SD card, MP3 players, MTP phones)."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .platform_check import get_real_user_info, is_protected_path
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
    """Return a short free/total space label if accessible."""
    try:
        st = os.statvfs(str(path))
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        if total > 0:
            return f"{format_bytes(free)} free / {format_bytes(total)}"
    except OSError:
        pass
    return ""


def _parse_lsblk_mounts() -> list[LocationChoice]:
    """Query `lsblk -J` for mounted removable drives (USB, SD, MP3 players)."""
    found: list[LocationChoice] = []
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


def _scan_mount_roots(username: str, uid: int | None) -> list[LocationChoice]:
    """Check standard Linux mount points for USB sticks, SD cards, MP3 players, and phones."""
    found: list[LocationChoice] = []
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
            # Skip empty /media/<user> wrapper if it is literally the username container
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
        "Documents",
        "Desktop",
    ]
    seen: set[Path] = set()
    for name in preferred:
        p = home / name
        if p.exists() and p.is_dir():
            found.append(LocationChoice(label=name, path=p, kind="folder", detail=str(p)))
            seen.add(p)

    # Include Home itself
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

    # Include extra visible non-hidden folders inside Home so "Show more" actually shines
    try:
        extras = sorted(home.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        extras = []
    for entry in extras:
        if entry.name.startswith(".") or entry in seen:
            continue
        if entry.is_dir() and not entry.is_symlink():
            found.append(LocationChoice(label=entry.name, path=entry, kind="folder", detail=str(entry)))
            seen.add(entry)

    return found


def discover_locations() -> list[LocationChoice]:
    """
    Return a deduplicated list of external drives, mounted phones, and user folders.
    External drives appear first so MP3 players/USB drives are immediately easy to spot.
    """
    username, home, uid = get_real_user_info()
    combined: list[LocationChoice] = []
    seen_paths: set[str] = set()

    def _add(item: LocationChoice) -> None:
        try:
            key = str(item.path.resolve())
        except OSError:
            key = str(item.path)
        if key in seen_paths:
            return
        seen_paths.add(key)
        combined.append(item)

    # External drives and phones first
    for item in _parse_lsblk_mounts():
        _add(item)
    for item in _scan_mount_roots(username, uid):
        _add(item)

    # Current working directory if not home/system
    cwd = Path.cwd()
    if cwd.exists() and cwd.is_dir() and not is_protected_path(cwd) and cwd != home:
        _add(LocationChoice(label=f"Current Folder ({cwd.name})", path=cwd, kind="folder", detail=str(cwd)))

    # User folders
    for item in _scan_user_folders(home):
        _add(item)

    return combined
