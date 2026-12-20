"""Pure-Python utilities: natural sorting, ID3 parsing, corruption checks, sanitizing."""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path


AUDIO_EXTENSIONS = frozenset({
    ".mp3", ".flac", ".ogg", ".opus", ".m4a", ".wav", ".aac", ".wma", ".aiff", ".alac"
})

IMAGE_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff", ".tif", ".svg", ".heic", ".avif", ".ico"
})

VIDEO_EXTENSIONS = frozenset({
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg", ".3gp"
})

DOCUMENT_EXTENSIONS = frozenset({
    ".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".xls", ".xlsx", ".ods",
    ".csv", ".ppt", ".pptx", ".odp", ".epub", ".pages", ".numbers", ".key"
})

ARCHIVE_EXTENSIONS = frozenset({
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar", ".zst", ".tgz"
})

CODE_EXTENSIONS = frozenset({
    ".py", ".sh", ".bash", ".zsh", ".js", ".ts", ".jsx", ".tsx", ".c", ".cpp", ".h",
    ".rs", ".go", ".java", ".kt", ".rb", ".php", ".html", ".css", ".json", ".yaml",
    ".yml", ".toml", ".xml", ".sql", ".ini", ".cfg"
})

CATEGORY_MAP: dict[str, str] = {}
for _ext in AUDIO_EXTENSIONS:
    CATEGORY_MAP[_ext] = "Music"
for _ext in IMAGE_EXTENSIONS:
    CATEGORY_MAP[_ext] = "Photos"
for _ext in VIDEO_EXTENSIONS:
    CATEGORY_MAP[_ext] = "Videos"
for _ext in DOCUMENT_EXTENSIONS:
    CATEGORY_MAP[_ext] = "Documents"
for _ext in ARCHIVE_EXTENSIONS:
    CATEGORY_MAP[_ext] = "Archives"
for _ext in CODE_EXTENSIONS:
    CATEGORY_MAP[_ext] = "Code"

# Junk files commonly left behind by OSes, file managers, and MP3 players.
JUNK_FILENAMES = frozenset({
    ".ds_store",
    "thumbs.db",
    "ehthumbs.db",
    "desktop.ini",
    "icon\r",
    ".spotlight-v100",
    ".trashes",
    ".fseventsd",
})

# Legitimate zero-byte marker files that should NOT be flagged as corrupted.
ALLOWED_EMPTY_NAMES = frozenset({
    ".gitkeep",
    ".keep",
    ".nomedia",
    "__init__.py",
    ".placeholder",
    ".env",
    "py.typed",
})

# Copy suffixes users/browsers commonly create: "song (1).mp3", "song - copy.mp3", "song copy 2.mp3"
_COPY_SUFFIX_RE = re.compile(
    r"(?:\s*\(\d+\)|\s*-\s*copy(?:\s+\d+)?|\s+copy(?:\s+\d+)?|_copy(?:\d+)?|\s*\[\d+\])+$",
    re.IGNORECASE,
)

# Leading track/index numbers: "001 - Mood fr", "01_Track", "1. Title", "2) Intro"
_LEADING_NUM_RE = re.compile(r"^\s*(\d+)\s*(?:([-._)\]]+)\s*|\s+)(.*)$")

# Any number chunk for natural sorting
_NATURAL_SPLIT_RE = re.compile(r"(\d+)")

# Characters unsafe on FAT32/exFAT/USB/MP3 players
_FAT32_BAD_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# Double extensions like ".mp3.mp3" or ".jpg.jpg"
_DOUBLE_EXT_RE = re.compile(r"(\.[a-z0-9]{2,5})\1+$", re.IGNORECASE)

_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(b|kb|k|mb|m|gb|g|tb|t)?\s*$", re.IGNORECASE)
_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(s|sec|m|min|h|hr|d|day|w|wk)?\s*$", re.IGNORECASE)


def format_bytes(num_bytes: int) -> str:
    """Format byte counts into concise IEC-style units (B, KB, MB, GB, TB)."""
    if num_bytes < 0:
        return "0 B"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if value < 1024.0 or unit == "PB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def parse_size(raw: str) -> int:
    """Parse human sizes like '500K', '12.5MB', '1G', or '4096' into bytes."""
    m = _SIZE_RE.match(raw)
    if not m:
        raise ValueError(f"Invalid size '{raw}' (try e.g. 512K, 25M, 1.5G, 0B)")
    num = float(m.group(1))
    unit = (m.group(2) or "b").lower()
    factors = {
        "b": 1,
        "k": 1024,
        "kb": 1024,
        "m": 1024 ** 2,
        "mb": 1024 ** 2,
        "g": 1024 ** 3,
        "gb": 1024 ** 3,
        "t": 1024 ** 4,
        "tb": 1024 ** 4,
    }
    return int(round(num * factors[unit]))


def parse_duration_seconds(raw: str) -> float:
    """Parse duration like '30d', '12h', '2w', '45m' into seconds."""
    m = _DURATION_RE.match(raw)
    if not m:
        raise ValueError(f"Invalid duration '{raw}' (try e.g. 24h, 7d, 4w)")
    num = float(m.group(1))
    unit = (m.group(2) or "d").lower()
    factors = {
        "s": 1,
        "sec": 1,
        "m": 60,
        "min": 60,
        "h": 3600,
        "hr": 3600,
        "d": 86400,
        "day": 86400,
        "w": 7 * 86400,
        "wk": 7 * 86400,
    }
    return num * factors[unit]


def natural_sort_key(text: str) -> list[tuple[int, int | str]]:
    """
    Natural radix sort key so '2' precedes '10',
    and '001 - Mood fr.mp3' sorts by numeric token 1 before '002' and '010'.
    """
    parts = _NATURAL_SPLIT_RE.split(text.casefold())
    key: list[tuple[int, int | str]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part))
    return key


def parse_numeric_prefix(name: str) -> tuple[int | None, str, str]:
    """
    Extract leading numeric prefix preserving raw digit string and remainder.
    Returns (int_value, raw_digits, remainder).
    Example: '001 - Mood fr' -> (1, '001', 'Mood fr')
    """
    match = _LEADING_NUM_RE.match(name)
    if not match:
        # Handle pure-number names like "001" or "12"
        stripped = name.strip()
        if stripped.isdigit():
            return int(stripped), stripped, ""
        return None, "", name
    raw_digits = match.group(1)
    rest = match.group(3).strip()
    return int(raw_digits), raw_digits, rest


def split_leading_number(name: str) -> tuple[int | None, str]:
    """Return (leading_number, remainder) if name starts with a number, else (None, name)."""
    num, _raw, rest = parse_numeric_prefix(name)
    if num is None:
        return None, name
    return num, rest


def detect_format_label(path: Path) -> str:
    """Fast magic-byte/MIME format label without loading full file contents."""
    if path.is_symlink():
        return "symlink→ok" if path.exists() else "symlink→broken"
    ext = path.suffix.lower()
    try:
        st = path.stat()
        if st.st_size == 0:
            return "empty (0B)"
        with path.open("rb") as fh:
            head = fh.read(32)
    except OSError:
        return "unreadable"

    if head.startswith(b"ID3"):
        ver = f"v2.{head[3]}" if len(head) > 3 else "v2"
        return f"MP3/ID3{ver}"
    if head.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "GIF"
    if head.startswith(b"%PDF-"):
        return "PDF"
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "ZIP/OOXML" if ext in (".docx", ".xlsx", ".pptx", ".epub", ".odt") else "ZIP"
    if head.startswith(b"fLaC"):
        return "FLAC"
    if head.startswith(b"OggS"):
        return "OGG/OPUS"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "WAV"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "WebP"
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return ext.lstrip(".").upper() or "ISO-BMFF"
    if ext == ".mp3" and _has_mp3_frame_sync(head):
        return "MP3/raw"
    return ext.lstrip(".").upper() if ext else "binary/text"


def normalize_duplicate_stem(filename: str) -> str:
    """
    Normalize a filename for duplicate detection within the same folder:
    - lowercased (catches Song.mp3 vs song.mp3 on Linux/FAT32)
    - strips common copy suffixes like ' (1)', ' - copy', ' copy 2'
    """
    path = Path(filename)
    suffixes = "".join(path.suffixes).lower()
    # For single-dot audio/docs, keep the final extension and strip copy markers from stem
    ext = path.suffix.lower()
    stem = path.stem if ext else filename
    # Handle double suffixes like .tar.gz carefully
    if filename.lower().endswith(".tar.gz"):
        ext = ".tar.gz"
        stem = filename[: -len(ext)]
    cleaned_stem = _COPY_SUFFIX_RE.sub("", stem).strip().casefold()
    # Collapse internal whitespace
    cleaned_stem = re.sub(r"\s+", " ", cleaned_stem)
    if not cleaned_stem:
        cleaned_stem = stem.casefold()
    _ = suffixes
    return f"{cleaned_stem}{ext}"


def is_copy_variant_name(filename: str) -> bool:
    """Return True if filename looks like a browser/OS duplicate copy ('(1)', 'copy', etc.)."""
    path = Path(filename)
    if filename.lower().endswith(".tar.gz"):
        stem = filename[:-7]
    else:
        stem = path.stem if path.suffix else filename
    return bool(_COPY_SUFFIX_RE.search(stem))


def is_junk_file(filename: str) -> bool:
    lower = filename.lower()
    if lower in JUNK_FILENAMES:
        return True
    if lower.startswith("._") and len(lower) > 2:
        return True
    if lower.endswith((".tmp", ".bak", ".part", ".crdownload")):
        return True
    return False


def categorize_extension(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return CATEGORY_MAP.get(ext, "Other")


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA-256 hex digest lazily in chunks (safe for large files)."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def sanitize_filename(name: str, is_dir: bool = False) -> str:
    """
    Clean up ugly or MP3-player/FAT32-hostile filenames while preserving extensions.
    """
    raw = name
    # Decode URL-encoded spaces and common tokens
    replacements = {
        "%20": " ",
        "%26": "&",
        "%28": "(",
        "%29": ")",
        "%2C": ",",
        "%2c": ",",
        "%5B": "[",
        "%5D": "]",
    }
    for old, new in replacements.items():
        raw = raw.replace(old, new)

    # Collapse weird unicode non-breaking spaces
    raw = raw.replace("\u00a0", " ")

    if is_dir:
        stem, ext = raw, ""
    else:
        # Collapse double extensions like song.mp3.mp3
        raw = _DOUBLE_EXT_RE.sub(r"\1", raw)
        p = Path(raw)
        # Keep leading dotfiles (e.g. .bashrc) intact
        if raw.startswith(".") and raw.count(".") == 1:
            stem, ext = raw, ""
        else:
            stem, ext = p.stem, p.suffix

    # Strip FAT32-unsafe characters
    stem = _FAT32_BAD_CHARS_RE.sub(" ", stem)
    # Collapse repeated spaces or underscores around separators
    stem = re.sub(r"_{2,}", "_", stem)
    stem = re.sub(r"\s+", " ", stem)
    # Strip spaces around hyphens only when doubled
    stem = re.sub(r"\s+-\s+", " - ", stem)
    stem = stem.strip(" .")

    if not stem:
        stem = "unnamed"

    # Protect Windows reserved device names (CON, PRN, AUX, NUL, COM1-9, LPT1-9)
    _win_reserved = {
        "con", "prn", "aux", "nul",
        "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
        "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
    }
    if stem.lower() in _win_reserved:
        stem = f"{stem}_file"

    if ext:
        ext = _FAT32_BAD_CHARS_RE.sub("", ext).strip()
    cleaned = f"{stem}{ext}"
    # Enforce FAT32/Windows-safe trailing chars
    cleaned = cleaned.rstrip(" .")
    return cleaned or "unnamed"


def make_unique_path(target: Path, reserved: set[Path] | None = None) -> Path:
    """
    Return a non-colliding path by appending ' (2)', ' (3)', etc. if needed.
    Optionally tracks already-planned destinations in `reserved`.
    """
    def _taken(candidate: Path) -> bool:
        if reserved is not None and candidate in reserved:
            return True
        return candidate.exists() or candidate.is_symlink()

    if not _taken(target):
        return target

    parent = target.parent
    stem = target.stem
    suffix = target.suffix
    counter = 2
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if not _taken(candidate):
            return candidate
        counter += 1


@dataclass
class AudioTag:
    track: int | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None


def _decode_id3_text(data: bytes, encoding_byte: int) -> str:
    if not data:
        return ""
    try:
        if encoding_byte == 0:  # ISO-8859-1
            text = data.decode("latin-1", errors="ignore")
        elif encoding_byte == 1:  # UTF-16 with BOM
            text = data.decode("utf-16", errors="ignore")
        elif encoding_byte == 2:  # UTF-16BE without BOM
            text = data.decode("utf-16-be", errors="ignore")
        elif encoding_byte == 3:  # UTF-8
            text = data.decode("utf-8", errors="ignore")
        else:
            text = data.decode("utf-8", errors="ignore")
    except UnicodeError:
        text = data.decode("latin-1", errors="ignore")
    return text.replace("\x00", "").strip()


def _parse_track_str(raw: str) -> int | None:
    if not raw:
        return None
    first = raw.split("/")[0].strip()
    match = re.match(r"^(\d+)", first)
    if match:
        val = int(match.group(1))
        if 0 < val < 10000:
            return val
    return None


def _syncsafe_to_int(b: bytes) -> int:
    return ((b[0] & 0x7F) << 21) | ((b[1] & 0x7F) << 14) | ((b[2] & 0x7F) << 7) | (b[3] & 0x7F)


def read_audio_tag(path: Path) -> AudioTag:
    """
    Lightweight pure-Python ID3v2 / ID3v1 reader for MP3 files.
    Zero external dependencies and fast (only reads header/trailer bytes).
    """
    tag = AudioTag()
    if path.suffix.lower() != ".mp3":
        return tag

    try:
        file_size = path.stat().st_size
        with path.open("rb") as fh:
            header = fh.read(10)
            if len(header) == 10 and header[:3] == b"ID3":
                major = header[3]
                flags = header[5]
                tag_size = _syncsafe_to_int(header[6:10])
                # Cap reads to 512 KB so weird huge cover art doesn't stall scanning
                read_len = min(tag_size, 512 * 1024)
                body = fh.read(read_len)
                pos = 0

                # Skip extended header if present
                if flags & 0x40 and len(body) >= 4:
                    if major == 4:
                        ext_size = _syncsafe_to_int(body[:4])
                        pos = max(4, ext_size)
                    elif major == 3:
                        ext_size = struct.unpack(">I", body[:4])[0]
                        pos = 4 + ext_size

                if major in (3, 4):
                    while pos + 10 <= len(body):
                        frame_id = body[pos : pos + 4]
                        if frame_id == b"\x00\x00\x00\x00":
                            break
                        try:
                            frame_id_str = frame_id.decode("ascii")
                        except UnicodeDecodeError:
                            break
                        if major == 4:
                            frame_size = _syncsafe_to_int(body[pos + 4 : pos + 8])
                        else:
                            frame_size = struct.unpack(">I", body[pos + 4 : pos + 8])[0]
                        pos += 10
                        if frame_size <= 0 or pos + frame_size > len(body):
                            break
                        payload = body[pos : pos + frame_size]
                        pos += frame_size
                        if frame_id_str in ("TRCK", "TIT2", "TPE1", "TALB") and len(payload) > 1:
                            value = _decode_id3_text(payload[1:], payload[0])
                            if frame_id_str == "TRCK" and tag.track is None:
                                tag.track = _parse_track_str(value)
                            elif frame_id_str == "TIT2" and not tag.title:
                                tag.title = value
                            elif frame_id_str == "TPE1" and not tag.artist:
                                tag.artist = value
                            elif frame_id_str == "TALB" and not tag.album:
                                tag.album = value
                elif major == 2:
                    while pos + 6 <= len(body):
                        frame_id = body[pos : pos + 3]
                        if frame_id == b"\x00\x00\x00":
                            break
                        try:
                            frame_id_str = frame_id.decode("ascii")
                        except UnicodeDecodeError:
                            break
                        frame_size = (body[pos + 3] << 16) | (body[pos + 4] << 8) | body[pos + 5]
                        pos += 6
                        if frame_size <= 0 or pos + frame_size > len(body):
                            break
                        payload = body[pos : pos + frame_size]
                        pos += frame_size
                        if frame_id_str in ("TRK", "TT2", "TP1", "TAL") and len(payload) > 1:
                            value = _decode_id3_text(payload[1:], payload[0])
                            if frame_id_str == "TRK" and tag.track is None:
                                tag.track = _parse_track_str(value)
                            elif frame_id_str == "TT2" and not tag.title:
                                tag.title = value
                            elif frame_id_str == "TP1" and not tag.artist:
                                tag.artist = value
                            elif frame_id_str == "TAL" and not tag.album:
                                tag.album = value

            # Fallback to ID3v1 trailer if still missing fields
            if file_size >= 128 and (tag.track is None or not tag.title or not tag.artist):
                fh.seek(-128, os.SEEK_END)
                trailer = fh.read(128)
                if len(trailer) == 128 and trailer[:3] == b"TAG":
                    if not tag.title:
                        tag.title = trailer[3:33].decode("latin-1", errors="ignore").rstrip("\x00 ").strip() or None
                    if not tag.artist:
                        tag.artist = trailer[33:63].decode("latin-1", errors="ignore").rstrip("\x00 ").strip() or None
                    if not tag.album:
                        tag.album = trailer[63:93].decode("latin-1", errors="ignore").rstrip("\x00 ").strip() or None
                    # ID3v1.1 stores track number at byte 126 when byte 125 is 0
                    if tag.track is None and trailer[125] == 0 and trailer[126] != 0:
                        tag.track = trailer[126]
    except OSError:
        return tag

    return tag


def _has_mp3_frame_sync(data: bytes) -> bool:
    """Return True if data contains a plausible MPEG audio frame sync header."""
    for i in range(len(data) - 1):
        if data[i] == 0xFF and (data[i + 1] & 0xE0) == 0xE0:
            # Verify layer bits != 00 and version bits != 01
            version = (data[i + 1] >> 3) & 0x03
            layer = (data[i + 1] >> 1) & 0x03
            if version != 1 and layer != 0:
                return True
    return False


def check_file_corruption(path: Path) -> str | None:
    """
    Quickly check whether a file looks broken or corrupted.
    Returns a human-readable reason string if corrupted, or None if it looks fine.
    """
    # Broken symlink check first
    if path.is_symlink():
        try:
            if not path.exists():
                return "broken symlink (target no longer exists)"
        except OSError:
            return "broken symlink (cannot resolve target)"
        return None

    try:
        st = path.stat()
    except PermissionError:
        return None  # Don't mark permission-protected files as corrupt
    except OSError as exc:
        return f"unreadable entry ({exc.strerror or exc})"

    name_lower = path.name.lower()
    if st.st_size == 0:
        if name_lower in ALLOWED_EMPTY_NAMES:
            return None
        return "empty file (0 bytes)"

    ext = path.suffix.lower()

    try:
        with path.open("rb") as fh:
            head = fh.read(4096)
    except PermissionError:
        return None
    except OSError as exc:
        return f"cannot read file ({exc.strerror or exc})"

    if not head:
        return "empty file (0 bytes)"

    # Image formats
    if ext in (".jpg", ".jpeg"):
        if not head.startswith(b"\xff\xd8\xff"):
            return "corrupted JPEG header"
        if st.st_size < 16:
            return "truncated JPEG file"
    elif ext == ".png":
        if not head.startswith(b"\x89PNG\r\n\x1a\n"):
            return "corrupted PNG header"
    elif ext == ".gif":
        if not (head.startswith(b"GIF87a") or head.startswith(b"GIF89a")):
            return "corrupted GIF header"
    elif ext == ".bmp":
        if not head.startswith(b"BM"):
            return "corrupted BMP header"
    elif ext == ".webp":
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WEBP":
            return "corrupted WebP header"

    # Documents & archives
    elif ext == ".pdf":
        if b"%PDF-" not in head[:1024]:
            return "corrupted PDF header"
    elif ext in (".zip", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".epub"):
        if not head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
            return f"corrupted {ext.lstrip('.').upper()} archive header"
        try:
            with zipfile.ZipFile(path, "r") as zf:
                zf.infolist()
        except (zipfile.BadZipFile, OSError, ValueError):
            return f"damaged {ext.lstrip('.').upper()} archive structure"
    elif ext == ".json" and st.st_size <= 2 * 1024 * 1024:
        try:
            with path.open("r", encoding="utf-8") as fh:
                json.load(fh)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return "invalid/corrupted JSON"

    # Audio & video formats
    elif ext == ".flac":
        if not head.startswith(b"fLaC"):
            return "corrupted FLAC header"
    elif ext == ".ogg" or ext == ".opus":
        if not head.startswith(b"OggS"):
            return f"corrupted {ext.lstrip('.').upper()} audio header"
    elif ext == ".wav":
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return "corrupted WAV header"
    elif ext == ".mp3":
        if not head.startswith(b"ID3") and not _has_mp3_frame_sync(head):
            return "corrupted MP3 (missing audio header/frames)"
    elif ext in (".mp4", ".m4a", ".mov", ".m4v"):
        if len(head) < 12 or head[4:8] != b"ftyp":
            return f"corrupted {ext.lstrip('.').upper()} media header"

    return None
