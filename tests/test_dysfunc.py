"""Comprehensive unit & integration test suite for DysFunc (pure Python stdlib)."""

from __future__ import annotations

import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

# Allow running via `python3 -m unittest discover -s tests` from repo root
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dysfunc_cli.ascii_art import Style, render_goodbye, render_welcome
from dysfunc_cli.declutter import DeclutterOptions, analyze_declutter, apply_declutter
from dysfunc_cli.organizer import (
    apply_organize,
    plan_music_order,
    plan_number_fix,
    plan_sort_alphabetical,
    plan_sort_by_date,
    plan_sort_by_type,
)
from dysfunc_cli.platform_check import is_linux, is_protected_path
from dysfunc_cli.polish import (
    apply_rename_doctor,
    build_storage_snapshot,
    find_empty_folders,
    find_music_folders,
    find_ugly_names,
    generate_m3u_playlists,
    sweep_empty_folders,
    write_summary_report,
)
from dysfunc_cli.scanner import fast_scan
from dysfunc_cli.undo import UNDO_FILENAME, UndoLog, rollback_last_run
from dysfunc_cli.utils import (
    check_file_corruption,
    format_bytes,
    natural_sort_key,
    normalize_duplicate_stem,
    read_audio_tag,
    sanitize_filename,
    split_leading_number,
)


def _int_to_syncsafe(n: int) -> bytes:
    return bytes([
        (n >> 21) & 0x7F,
        (n >> 14) & 0x7F,
        (n >> 7) & 0x7F,
        n & 0x7F,
    ])


def _make_id3v23_mp3(path: Path, track: str = "", title: str = "", artist: str = "") -> None:
    """Build a minimal valid MP3 file with an ID3v2.3 header + fake MPEG frame sync."""
    frames = b""
    for frame_id, value in (("TRCK", track), ("TIT2", title), ("TPE1", artist)):
        if value:
            payload = b"\x03" + value.encode("utf-8")  # UTF-8 text frame
            frames += frame_id.encode("ascii") + struct.pack(">I", len(payload)) + b"\x00\x00" + payload
    header = b"ID3\x03\x00\x00" + _int_to_syncsafe(len(frames))
    # Append valid MPEG-1 Layer III frame sync bytes so it passes MP3 health check
    fake_audio = b"\xff\xfb\x90\x00" + b"\x00" * 64
    path.write_bytes(header + frames + fake_audio)


def _make_id3v1_mp3(path: Path, track: int, title: str, artist: str) -> None:
    """Build a minimal valid MP3 file with an ID3v1.1 trailer."""
    fake_audio = b"\xff\xfb\x90\x00" + b"\x00" * 64
    trailer = (
        b"TAG"
        + title.encode("latin-1")[:30].ljust(30, b"\x00")
        + artist.encode("latin-1")[:30].ljust(30, b"\x00")
        + b"".ljust(30, b"\x00")
        + b"".ljust(4, b"\x00")
        + b"".ljust(28, b"\x00")
        + b"\x00"
        + bytes([track])
        + b"\x00"
    )
    assert len(trailer) == 128
    path.write_bytes(fake_audio + trailer)


def _make_valid_jpg(path: Path) -> None:
    path.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9")


def _make_valid_png(path: Path) -> None:
    path.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 16)


def _make_valid_pdf(path: Path) -> None:
    path.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF\n")


def _make_valid_zip(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("hello.txt", "hello world")


class DysFuncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="dysfunc_test_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_linux_platform_and_safety_guards(self) -> None:
        self.assertTrue(is_linux())
        self.assertTrue(is_protected_path(Path("/")))
        self.assertTrue(is_protected_path(Path("/etc")))
        self.assertTrue(is_protected_path(Path("/usr/bin")))
        self.assertFalse(is_protected_path(self.tmp))

    def test_ascii_banner_and_goodbye(self) -> None:
        style = Style(enabled=False)
        welcome = render_welcome(style)
        self.assertIn("Welcome to DysFunc!", welcome)
        self.assertIn("Organize your digital life", welcome)
        bye = render_goodbye(style)
        self.assertIn("wonderful day", bye)

    def test_utils_sorting_and_sanitizing(self) -> None:
        names = ["10 - Ten", "2 - Two", "1 - One", "20 - Twenty"]
        names.sort(key=natural_sort_key)
        self.assertEqual(names, ["1 - One", "2 - Two", "10 - Ten", "20 - Twenty"])

        self.assertEqual(split_leading_number("3. Track Name"), (3, "Track Name"))
        self.assertEqual(split_leading_number("01_Intro"), (1, "Intro"))
        self.assertEqual(split_leading_number("NoNumber"), (None, "NoNumber"))

        self.assertEqual(normalize_duplicate_stem("Song (1).mp3"), "song.mp3")
        self.assertEqual(normalize_duplicate_stem("Song - copy.mp3"), "song.mp3")
        self.assertEqual(normalize_duplicate_stem("song.mp3"), "song.mp3")
        self.assertEqual(normalize_duplicate_stem("archive (2).tar.gz"), "archive.tar.gz")

        self.assertEqual(sanitize_filename("My%20Song:  Best?.mp3.mp3"), "My Song Best.mp3")
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(1536), "1.5 KB")

    def test_id3_v2_and_v1_tag_parsing(self) -> None:
        v2 = self.tmp / "v2.mp3"
        _make_id3v23_mp3(v2, track="3/12", title="Neon Rain", artist="Synth Kid")
        tag2 = read_audio_tag(v2)
        self.assertEqual(tag2.track, 3)
        self.assertEqual(tag2.title, "Neon Rain")
        self.assertEqual(tag2.artist, "Synth Kid")

        v1 = self.tmp / "v1.mp3"
        _make_id3v1_mp3(v1, track=7, title="Night Drive", artist="Analog")
        tag1 = read_audio_tag(v1)
        self.assertEqual(tag1.track, 7)
        self.assertEqual(tag1.title, "Night Drive")
        self.assertEqual(tag1.artist, "Analog")

    def test_corruption_detection_no_false_positives(self) -> None:
        # Valid files should pass
        valid_jpg = self.tmp / "ok.jpg"
        valid_png = self.tmp / "ok.png"
        valid_pdf = self.tmp / "ok.pdf"
        valid_zip = self.tmp / "ok.zip"
        valid_mp3 = self.tmp / "ok.mp3"
        valid_json = self.tmp / "ok.json"
        gitkeep = self.tmp / ".gitkeep"
        _make_valid_jpg(valid_jpg)
        _make_valid_png(valid_png)
        _make_valid_pdf(valid_pdf)
        _make_valid_zip(valid_zip)
        _make_id3v23_mp3(valid_mp3, track="1", title="Good")
        valid_json.write_text('{"ok": true}', encoding="utf-8")
        gitkeep.write_bytes(b"")

        for p in (valid_jpg, valid_png, valid_pdf, valid_zip, valid_mp3, valid_json, gitkeep):
            self.assertIsNone(check_file_corruption(p), f"Unexpected false positive for {p.name}")

        # Corrupt / broken files should be flagged
        zero = self.tmp / "empty.txt"
        zero.write_bytes(b"")
        bad_jpg = self.tmp / "bad.jpg"
        bad_jpg.write_bytes(b"NOT A REAL JPEG")
        bad_zip = self.tmp / "bad.zip"
        bad_zip.write_bytes(b"PK\x03\x04broken")
        bad_pdf = self.tmp / "bad.pdf"
        bad_pdf.write_bytes(b"corrupt pdf bytes")
        bad_json = self.tmp / "bad.json"
        bad_json.write_text("{oops", encoding="utf-8")
        bad_mp3 = self.tmp / "bad.mp3"
        bad_mp3.write_bytes(b"hello not an mp3 at all")
        broken_link = self.tmp / "dangling"
        os.symlink(self.tmp / "nonexistent_target", broken_link)

        for p in (zero, bad_jpg, bad_zip, bad_pdf, bad_json, bad_mp3, broken_link):
            self.assertIsNotNone(check_file_corruption(p), f"Expected corruption flag for {p.name}")

    def test_declutter_folder_scoped_vs_cross_folder_vs_hash(self) -> None:
        a = self.tmp / "FolderA"
        b = self.tmp / "FolderB"
        a.mkdir()
        b.mkdir()

        # Same-folder duplicates (case collision + copy suffix)
        (a / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"A" * 100)
        (a / "Photo.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"A" * 100)
        (a / "photo (1).jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"A" * 100)

        # Same name in DIFFERENT folder (must NOT be flagged under default folder-only rule!)
        (b / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"B" * 100)

        # Different name, IDENTICAL content in FolderA
        (a / "twin_copy.bin").write_bytes(b"IDENTICAL_BYTES" * 20)
        (a / "original.bin").write_bytes(b"IDENTICAL_BYTES" * 20)

        # Corrupt file + junk file
        (a / "broken.png").write_bytes(b"nope")
        (a / ".DS_Store").write_bytes(b"junk")

        index = fast_scan(self.tmp)

        # Mode 1: Default (same-folder only, corrupted on, junk off, hash off)
        plan1 = analyze_declutter(index, DeclutterOptions())
        flagged_names = {i.entry.path.relative_to(self.tmp).as_posix() for i in plan1.items}
        self.assertIn("FolderA/Photo.jpg", flagged_names)
        self.assertIn("FolderA/photo (1).jpg", flagged_names)
        self.assertIn("FolderA/broken.png", flagged_names)
        self.assertNotIn("FolderA/photo.jpg", flagged_names)  # Original preserved!
        self.assertNotIn("FolderB/photo.jpg", flagged_names)  # Different folder preserved!
        self.assertNotIn("FolderA/twin_copy.bin", flagged_names)  # Hash mode off
        self.assertNotIn("FolderA/.DS_Store", flagged_names)  # Junk off

        # Mode 2: Cross-folder + hash + junk enabled
        plan2 = analyze_declutter(
            index,
            DeclutterOptions(
                same_folder_duplicates=True,
                cross_folder_duplicates=True,
                content_hash_duplicates=True,
                detect_corrupted=True,
                include_junk=True,
            ),
        )
        flagged2 = {i.entry.path.relative_to(self.tmp).as_posix() for i in plan2.items}
        self.assertIn("FolderB/photo.jpg", flagged2)
        self.assertIn("FolderA/.DS_Store", flagged2)
        # Exactly one of original.bin / twin_copy.bin flagged
        self.assertEqual(
            int("FolderA/original.bin" in flagged2) + int("FolderA/twin_copy.bin" in flagged2),
            1,
        )

        # Execute safe quarantine + verify rollback restores everything!
        undo_log = UndoLog(root=self.tmp)
        res = apply_declutter(self.tmp, plan1, safe_quarantine=True, undo_log=undo_log)
        self.assertEqual(res.quarantined, 3)
        self.assertFalse((a / "Photo.jpg").exists())
        self.assertTrue((a / "photo.jpg").exists())
        undo_log.save()
        self.assertTrue((self.tmp / UNDO_FILENAME).exists())

        rb = rollback_last_run(self.tmp)
        self.assertEqual(rb.restored, 3)
        self.assertTrue((a / "Photo.jpg").exists())
        self.assertTrue((a / "broken.png").exists())

    def test_organize_number_fix_and_bottom_up_safety(self) -> None:
        (self.tmp / "1 - First").mkdir()
        (self.tmp / "2 - Second").mkdir()
        (self.tmp / "10 - Tenth").mkdir()
        (self.tmp / "2 - Second" / "1. note.txt").write_text("hi", encoding="utf-8")
        (self.tmp / "2 - Second" / "10. note.txt").write_text("yo", encoding="utf-8")

        plan = plan_number_fix(self.tmp, include_folders=True, include_files=True, recursive=True)
        undo = UndoLog(root=self.tmp)
        res = apply_organize(plan, undo_log=undo)
        self.assertGreaterEqual(res.applied, 4)

        self.assertTrue((self.tmp / "01 - First").is_dir())
        self.assertTrue((self.tmp / "02 - Second").is_dir())
        self.assertTrue((self.tmp / "10 - Tenth").is_dir())
        self.assertTrue((self.tmp / "02 - Second" / "01 - note.txt").exists())
        self.assertTrue((self.tmp / "02 - Second" / "10 - note.txt").exists())

        # Undo must cleanly restore original nested folder & file names
        undo.save()
        rb = rollback_last_run(self.tmp)
        self.assertEqual(rb.restored, res.applied)
        self.assertTrue((self.tmp / "2 - Second" / "1. note.txt").exists())

    def test_organize_music_track_order_with_id3(self) -> None:
        album = self.tmp / "Album"
        album.mkdir()
        _make_id3v23_mp3(album / "Zebra Song.mp3", track="1", title="Opening", artist="Echo")
        _make_id3v23_mp3(album / "Alpha Song.mp3", track="3", title="Finale", artist="Echo")
        _make_id3v1_mp3(album / "Middle Song.mp3", track=2, title="Bridge", artist="Echo")

        plan = plan_music_order(self.tmp, recursive=True, include_artist=True)
        res = apply_organize(plan)
        self.assertEqual(res.applied, 3)

        self.assertTrue((album / "01 - Echo - Opening.mp3").exists())
        self.assertTrue((album / "02 - Echo - Bridge.mp3").exists())
        self.assertTrue((album / "03 - Echo - Finale.mp3").exists())

    def test_organize_type_date_and_alpha(self) -> None:
        tdir = self.tmp / "by_type"
        tdir.mkdir()
        (tdir / "pic.jpg").write_bytes(b"img")
        (tdir / "doc.pdf").write_bytes(b"pdf")
        (tdir / "song.mp3").write_bytes(b"mp3")
        res1 = apply_organize(plan_sort_by_type(tdir))
        self.assertEqual(res1.applied, 3)
        self.assertTrue((tdir / "Photos" / "pic.jpg").exists())
        self.assertTrue((tdir / "Documents" / "doc.pdf").exists())
        self.assertTrue((tdir / "Music" / "song.mp3").exists())

        ddir = self.tmp / "by_date"
        ddir.mkdir()
        f = ddir / "note.txt"
        f.write_text("date", encoding="utf-8")
        os.utime(f, (1704067200, 1704067200))  # 2024-01-01 UTC
        res2 = apply_organize(plan_sort_by_date(ddir))
        self.assertEqual(res2.applied, 1)
        moved = list(ddir.rglob("note.txt"))
        self.assertEqual(len(moved), 1)

        adir = self.tmp / "alpha"
        adir.mkdir()
        (adir / "banana.txt").write_text("b", encoding="utf-8")
        (adir / "99bottles.txt").write_text("9", encoding="utf-8")
        res3 = apply_organize(plan_sort_alphabetical(adir))
        self.assertEqual(res3.applied, 2)
        self.assertTrue((adir / "B" / "banana.txt").exists())
        self.assertTrue((adir / "#" / "99bottles.txt").exists())

    def test_phase3_aftercare_full_suite(self) -> None:
        # Nested empty dirs
        (self.tmp / "empty1" / "empty2").mkdir(parents=True)
        # Ugly FAT32 / MP3 player filenames
        (self.tmp / "Track%20One  ?.mp3.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 32)
        (self.tmp / "02 - Clean.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 128)

        empties = find_empty_folders(self.tmp)
        self.assertEqual(len(empties), 2)
        swept, errs = sweep_empty_folders(empties)
        self.assertEqual(swept, 2)
        self.assertEqual(errs, [])
        self.assertTrue(self.tmp.exists())

        ugly = find_ugly_names(self.tmp)
        self.assertEqual(len(ugly), 1)
        polished, errs2 = apply_rename_doctor(ugly)
        self.assertEqual(polished, 1)
        self.assertEqual(errs2, [])
        self.assertTrue((self.tmp / "Track One.mp3").exists())

        music_dirs = find_music_folders(self.tmp)
        self.assertEqual(len(music_dirs), 1)
        created, errs3 = generate_m3u_playlists(music_dirs)
        self.assertEqual(created, 1)
        self.assertEqual(errs3, [])
        m3u = (self.tmp / "playlist.m3u").read_text(encoding="utf-8")
        self.assertIn("#EXTM3U", m3u)
        self.assertIn("02 - Clean.mp3", m3u)
        self.assertIn("Track One.mp3", m3u)

        idx = fast_scan(self.tmp)
        cats, big = build_storage_snapshot(idx)
        self.assertTrue(cats)
        self.assertTrue(big)
        report = write_summary_report(self.tmp, ["Test line"], cats, big)
        self.assertIsNotNone(report)
        self.assertTrue(report.exists())


if __name__ == "__main__":
    unittest.main()
