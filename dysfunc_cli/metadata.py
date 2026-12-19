"""Pure-stdlib file & MP3 ID3v2.3 metadata editor for DysFunc."""

from __future__ import annotations

import os
import struct
from datetime import datetime
from pathlib import Path
from typing import Any

from .utils import AUDIO_EXTENSIONS, read_audio_tag


def _int_to_syncsafe(n: int) -> bytes:
    return bytes([
        (n >> 21) & 0x7F,
        (n >> 14) & 0x7F,
        (n >> 7) & 0x7F,
        n & 0x7F,
    ])


def _syncsafe_to_int(b: bytes) -> int:
    return ((b[0] & 0x7F) << 21) | ((b[1] & 0x7F) << 14) | ((b[2] & 0x7F) << 7) | (b[3] & 0x7F)


def _strip_id3v2_header(data: bytes) -> bytes:
    """Return raw audio bytes with any leading ID3v2 tag removed."""
    if len(data) >= 10 and data[:3] == b"ID3":
        tag_size = _syncsafe_to_int(data[6:10])
        flags = data[5]
        footer = 10 if (flags & 0x10) else 0
        end = 10 + tag_size + footer
        if end <= len(data):
            return data[end:]
    return data


def _encode_id3v23_frame(frame_id: str, value: str) -> bytes:
    payload = b"\x03" + value.encode("utf-8")  # UTF-8 text encoding byte
    return frame_id.encode("ascii") + struct.pack(">I", len(payload)) + b"\x00\x00" + payload


def build_id3v23_bytes(
    title: str = "",
    artist: str = "",
    album: str = "",
    track: str = "",
    year: str = "",
    genre: str = "",
) -> bytes:
    """Build a valid ID3v2.3 header block from provided metadata fields."""
    frames = b""
    mapping = (
        ("TIT2", title),
        ("TPE1", artist),
        ("TALB", album),
        ("TRCK", track),
        ("TYER", year),
        ("TCON", genre),
    )
    for fid, val in mapping:
        s = str(val).strip()
        if s:
            frames += _encode_id3v23_frame(fid, s)
    if not frames:
        return b""
    return b"ID3\x03\x00\x00" + _int_to_syncsafe(len(frames)) + frames


def read_full_metadata(path: Path) -> dict[str, Any]:
    """Read normalized filesystem + optional ID3 metadata snapshot for a path."""
    st = os.lstat(path)
    snap: dict[str, Any] = {
        "size": st.st_size,
        "mtime": st.st_mtime,
        "mtime_iso": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        "atime": st.st_atime,
        "mode": oct(st.st_mode & 0o7777),
    }
    if path.is_file() and not path.is_symlink() and path.suffix.lower() in AUDIO_EXTENSIONS:
        tag = read_audio_tag(path)
        snap["id3"] = {
            "title": tag.title or "",
            "artist": tag.artist or "",
            "album": tag.album or "",
            "track": str(tag.track) if tag.track is not None else "",
        }
    return snap


def parse_timestamp(value: str | float | int) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    raw = str(value).strip()
    try:
        return float(raw)
    except ValueError:
        pass
    norm = raw.replace("Z", "+00:00")
    dt = datetime.fromisoformat(norm)
    return dt.timestamp()


def parse_mode(value: str | int) -> int:
    if isinstance(value, int):
        return value & 0o7777
    raw = str(value).strip().lower()
    if raw.startswith("0o"):
        raw = raw[2:]
    return int(raw, 8) & 0o7777


def apply_file_metadata(
    path: Path,
    mtime: str | float | int | None = None,
    atime: str | float | int | None = None,
    mode: str | int | None = None,
    id3: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Apply metadata edits (timestamps, POSIX mode, MP3 ID3v2.3 tags) cleanly.
    Returns before/after snapshots and raw bytes (only when MP3 ID3 bytes changed)
    so Undo/Redo receipts can restore everything accurately.
    """
    before = read_full_metadata(path)
    prev_size = before["size"]
    prev_bytes: bytes | None = None
    new_bytes: bytes | None = None
    changed: list[str] = []

    if id3 and path.is_file() and path.suffix.lower() == ".mp3":
        old_raw = path.read_bytes()
        existing = read_audio_tag(path)
        merged_title = str(id3["title"]) if "title" in id3 and id3["title"] is not None else (existing.title or "")
        merged_artist = str(id3["artist"]) if "artist" in id3 and id3["artist"] is not None else (existing.artist or "")
        merged_album = str(id3["album"]) if "album" in id3 and id3["album"] is not None else (existing.album or "")
        merged_track = str(id3["track"]) if "track" in id3 and id3["track"] is not None else (
            str(existing.track) if existing.track is not None else ""
        )
        merged_year = str(id3.get("year", "") or "")
        merged_genre = str(id3.get("genre", "") or "")

        header = build_id3v23_bytes(
            title=merged_title,
            artist=merged_artist,
            album=merged_album,
            track=merged_track,
            year=merged_year,
            genre=merged_genre,
        )
        audio_body = _strip_id3v2_header(old_raw)
        updated_raw = header + audio_body
        if updated_raw != old_raw:
            prev_bytes = old_raw
            new_bytes = updated_raw
            path.write_bytes(updated_raw)
            changed.append("id3")
    elif id3 and path.suffix.lower() != ".mp3":
        raise ValueError(f"ID3 tag writing currently supports .mp3 files (got '{path.suffix or 'no ext'}').")

    if mode is not None:
        octal_mode = parse_mode(mode)
        os.chmod(path, octal_mode)
        changed.append(f"mode={oct(octal_mode)}")

    if mtime is not None or atime is not None:
        cur_st = os.stat(path)
        new_atime = parse_timestamp(atime) if atime is not None else cur_st.st_atime
        new_mtime = parse_timestamp(mtime) if mtime is not None else cur_st.st_mtime
        os.utime(path, (new_atime, new_mtime))
        changed.append("timestamps")

    after = read_full_metadata(path)
    return {
        "before": before,
        "after": after,
        "prev_size": prev_size,
        "new_size": after["size"],
        "prev_bytes": prev_bytes,
        "new_bytes": new_bytes,
        "changed": changed,
    }
