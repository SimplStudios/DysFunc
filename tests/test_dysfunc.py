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
        self.assertIn("Welcome to DysFunction", welcome)
        self.assertIn("Organize your digital life", welcome)
        import re as _re
        self.assertIsNone(_re.search(r"\bdysfunc\b", welcome, _re.I))
        bye = render_goodbye(style)
        self.assertIn("wonderful day", bye)
        self.assertNotIn("status 0", bye.lower())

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
        self.assertEqual(report.parent.name, "dysfunc-data")
        # Scanner ignores dysfunc-data so reports are never reorganized or deleted
        rescanned = fast_scan(self.tmp)
        self.assertFalse(any("dysfunc-data" in str(f.path) for f in rescanned.files))

    def test_smart_sequence_preserves_001_and_handles_mixed_mp3(self) -> None:
        from dysfunc_cli.organizer import analyze_sequence, plan_smart_sequence

        # Case A: Already clean 3-digit zero-padded sequence ("001 - Mood fr.mp3")
        clean_dir = self.tmp / "clean_mp3"
        clean_dir.mkdir()
        (clean_dir / "001 - Mood fr.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 32)
        (clean_dir / "002 - Chill.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 32)
        (clean_dir / "003 - Drive.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 32)

        rep = analyze_sequence(clean_dir)
        self.assertTrue(rep.is_clean)
        self.assertEqual(rep.detected_width, 3)
        self.assertTrue(rep.is_audio_folder)
        plan_clean = plan_smart_sequence(clean_dir, mode="append", sort_by="mtime_asc", recursive=False)
        self.assertEqual(plan_clean.ops, [])  # MUST NOT shrink 001 -> 01!

        # Case B: Mixed pre-numbered + unnumbered ordered by mtime
        mixed = self.tmp / "mixed_mp3"
        mixed.mkdir()
        (mixed / "001 - Mood fr.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 32)
        (mixed / "002 - Late Night.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 32)
        older = mixed / "Z_Older_Track.mp3"
        newer = mixed / "A_Newer_Track.mp3"
        older.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 32)
        newer.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 32)
        os.utime(older, (1700000000, 1700000000))
        os.utime(newer, (1700009000, 1700009000))

        rep_m = analyze_sequence(mixed)
        self.assertTrue(rep_m.is_mixed)
        self.assertEqual(rep_m.detected_width, 3)
        plan_append = plan_smart_sequence(mixed, mode="append", sort_by="mtime_asc", recursive=False)
        apply_organize(plan_append)
        # Originals untouched!
        self.assertTrue((mixed / "001 - Mood fr.mp3").exists())
        self.assertTrue((mixed / "002 - Late Night.mp3").exists())
        # Older unnumbered becomes 003, newer becomes 004!
        self.assertTrue((mixed / "003 - Z_Older_Track.mp3").exists())
        self.assertTrue((mixed / "004 - A_Newer_Track.mp3").exists())

        # Case C: Gaps + inconsistent pad width
        gappy = self.tmp / "gappy"
        gappy.mkdir()
        (gappy / "1 - Alpha.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 16)
        (gappy / "003 - Gamma.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 16)
        rep_g = analyze_sequence(gappy)
        self.assertEqual(rep_g.gaps, [2])
        self.assertTrue(rep_g.inconsistent_widths)
        apply_organize(plan_smart_sequence(gappy, mode="gaps_only", recursive=False))
        self.assertTrue((gappy / "001 - Alpha.mp3").exists())
        self.assertTrue((gappy / "002 - Gamma.mp3").exists())

    def test_parsers_and_filter_engine(self) -> None:
        from dysfunc_cli.commands import filter_entries
        from dysfunc_cli.utils import detect_format_label, parse_duration_seconds, parse_size

        self.assertEqual(parse_size("512K"), 512 * 1024)
        self.assertEqual(parse_size("2MB"), 2 * 1024 * 1024)
        self.assertEqual(parse_duration_seconds("7d"), 7 * 86400)
        self.assertEqual(parse_duration_seconds("12h"), 12 * 3600)

        jpg = self.tmp / "pic.jpg"
        _make_valid_jpg(jpg)
        self.assertEqual(detect_format_label(jpg), "JPEG")

        (self.tmp / "a.tmp").write_bytes(b"x" * 10)
        (self.tmp / "b.log").write_bytes(b"y" * 2048)
        (self.tmp / "zero.txt").write_bytes(b"")
        idx = fast_scan(self.tmp)
        self.assertEqual(len(filter_entries(idx.files, pattern="*.tmp")), 1)
        self.assertEqual(len(filter_entries(idx.files, exts={".log"})), 1)
        self.assertEqual(len(filter_entries(idx.files, larger_bytes=1024)), 1)
        self.assertEqual(len(filter_entries(idx.files, empty_only=True)), 1)

    def test_cli_subcommands_help_rm_music_info_trash(self) -> None:
        import io
        from contextlib import redirect_stdout
        from dysfunc_cli.cli import main

        def run_cli(args: list[str]) -> tuple[int, str]:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main(["--no-color", *args])
            return rc, buf.getvalue()

        # dysfunc help & dysfunc help rm
        rc, out = run_cli(["help"])
        self.assertEqual(rc, 0)
        self.assertIn("dysfunc rm", out)
        self.assertIn("dysfunc music", out)
        rc, out = run_cli(["help", "rm"])
        self.assertEqual(rc, 0)
        self.assertIn("--pattern", out)

        # Populate test dir
        d = self.tmp / "cli_sub"
        d.mkdir()
        f1 = d / "single.tmp"
        f2 = d / "bulk1.log"
        f3 = d / "bulk2.log"
        f4 = d / "001 - Mood fr.mp3"
        f1.write_bytes(b"111")
        f2.write_bytes(b"222")
        f3.write_bytes(b"333")
        _make_id3v23_mp3(f4, track="1", title="Mood fr", artist="Artist")

        # dysfunc info & stats & find & music inspect
        self.assertEqual(run_cli(["info", str(f4)])[0], 0)
        rc, s_out = run_cli(["stats", str(d)])
        self.assertEqual(rc, 0)
        self.assertIn("Storage Stats", s_out)
        rc, f_out = run_cli(["find", str(d), "--ext", ".log"])
        self.assertEqual(rc, 0)
        self.assertIn("bulk1.log", f_out)
        rc, m_out = run_cli(["music", str(d)])
        self.assertEqual(rc, 0)
        self.assertIn("3-digit pad, 001–001", m_out)
        self.assertIn("3 unnumbered alongside 1 numbered", m_out)

        # dysfunc rm single file (quarantine)
        self.assertEqual(run_cli(["rm", str(f1), "-y"])[0], 0)
        self.assertFalse(f1.exists())
        # dysfunc trash --list & --restore
        rc, t_out = run_cli(["trash", str(d)])
        self.assertEqual(rc, 0)
        self.assertIn("single.tmp", t_out)
        self.assertEqual(run_cli(["trash", str(d), "--restore", "-y"])[0], 0)
        self.assertTrue(f1.exists())

        # dysfunc rm bulk by extension
        self.assertEqual(run_cli(["rm", "-p", str(d), "--ext", ".log", "-y"])[0], 0)
        self.assertFalse(f2.exists())
        self.assertFalse(f3.exists())
        self.assertTrue(f4.exists())

        # dysfunc rm --all --permanent
        self.assertEqual(run_cli(["rm", "-p", str(d), "--all", "--permanent", "-y"])[0], 0)
        self.assertFalse(f1.exists())
        self.assertFalse(f4.exists())

    def test_config_security_and_job_retention(self) -> None:
        import stat
        from datetime import datetime, timedelta
        from dysfunc_cli.config import (
            AIPermissions,
            DysFuncConfig,
            get_config_path,
            load_config,
            load_jobs,
            mask_key,
            prune_expired_jobs,
            register_job,
            save_config,
        )

        cfg_dir = self.tmp / "cfg"
        old_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(cfg_dir)
        try:
            cfg = DysFuncConfig(
                provider="gemini",
                cohere_api_key="co_supersecret_key_1234",
                cohere_model="command-a-reasoning-08-2025",
                gemini_api_key="AIza_test_secret_5678",
                gemini_model="gemini-4-neon",
                retention_days=3,
                permissions=AIPermissions(open=True, read=True, write=False, admin=False),
            )
            saved_path = save_config(cfg)
            self.assertEqual(saved_path, get_config_path())
            mode = stat.S_IMODE(saved_path.stat().st_mode)
            self.assertEqual(mode, 0o600)

            loaded = load_config()
            self.assertEqual(loaded.provider, "gemini")
            self.assertEqual(loaded.gemini_model, "gemini-4-neon")
            self.assertEqual(loaded.cohere_model, "command-a-reasoning-08-2025")
            self.assertFalse(loaded.permissions.write)
            self.assertFalse(loaded.permissions.admin)

            self.assertEqual(mask_key(""), "(not set)")
            self.assertEqual(mask_key("short"), "•••••")
            self.assertTrue(mask_key("co_supersecret_key_1234").startswith("co_s"))
            self.assertTrue(mask_key("co_supersecret_key_1234").endswith("1234"))
            self.assertNotIn("supersecret", mask_key("co_supersecret_key_1234"))

            # Job retention: expired manifest deleted, user file untouched
            job_dir = self.tmp / "job_exp"
            job_dir.mkdir()
            user_file = job_dir / "keep_me.txt"
            user_file.write_text("safe", encoding="utf-8")
            manifest = job_dir / UNDO_FILENAME
            manifest.write_text("{}", encoding="utf-8")
            register_job(job_dir, action_count=2, retention_days=2)

            # Forever job (retention_days=0) must never expire
            forever_dir = self.tmp / "job_forever"
            forever_dir.mkdir()
            forever_manifest = forever_dir / UNDO_FILENAME
            forever_manifest.write_text("{}", encoding="utf-8")
            register_job(forever_dir, action_count=1, retention_days=0)

            self.assertEqual(len(load_jobs()), 2)
            # Not expired after 1 day
            self.assertEqual(prune_expired_jobs(datetime.now() + timedelta(days=1)), 0)
            self.assertTrue(manifest.exists())
            # Expired after 3 days
            self.assertEqual(prune_expired_jobs(datetime.now() + timedelta(days=3)), 1)
            self.assertFalse(manifest.exists())
            self.assertTrue(user_file.exists())
            self.assertTrue(forever_manifest.exists())
            self.assertEqual(len(load_jobs()), 1)
        finally:
            if old_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_env

    def test_ai_tools_permissions_and_execution(self) -> None:
        from dysfunc_cli.ai_tools import execute_tool, format_permissions_summary, format_tool_call_preview
        from dysfunc_cli.config import AIPermissions, DysFuncConfig

        cfg_dir = self.tmp / "cfg_tools"
        old_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(cfg_dir)
        try:
            work = self.tmp / "ai_work"
            work.mkdir()
            mp3 = work / "001 - Mood fr.mp3"
            _make_id3v23_mp3(mp3, track="1", title="Mood fr", artist="Echo")
            note = work / "note.txt"
            note.write_text("hello world\n", encoding="utf-8")

            # Strict permission denials
            no_open = DysFuncConfig(permissions=AIPermissions(open=False, read=True, write=True, admin=False))
            res, _ = execute_tool("list_directory", {"path": str(work)}, no_open)
            self.assertFalse(res["ok"])
            self.assertIn("OPEN", res["error"])

            no_read = DysFuncConfig(permissions=AIPermissions(open=True, read=False, write=True, admin=False))
            res, _ = execute_tool("read_file", {"path": str(note)}, no_read)
            self.assertFalse(res["ok"])
            self.assertIn("READ", res["error"])

            no_write = DysFuncConfig(permissions=AIPermissions(open=True, read=True, write=False, admin=False))
            res, _ = execute_tool("write_file", {"path": str(work / "x.txt"), "content": "hi"}, no_write)
            self.assertFalse(res["ok"])
            self.assertIn("WRITE", res["error"])

            default_cfg = DysFuncConfig()  # Admin OFF by default
            self.assertIn("Admin=OFF", format_permissions_summary(default_cfg.permissions))
            res, _ = execute_tool("run_shell_command", {"command": "echo hi"}, default_cfg)
            self.assertFalse(res["ok"])
            self.assertIn("ADMIN", res["error"])

            # Protected paths blocked when Admin=False
            for tool, args in (
                ("read_file", {"path": "/etc/passwd"}),
                ("write_file", {"path": "/etc/dysfunc_nope", "content": "no"}),
                ("inspect_trash", {"path": "/etc"}),
                ("restore_undo", {"path": "/etc"}),
            ):
                res, _ = execute_tool(tool, args, default_cfg)
                self.assertFalse(res["ok"], f"{tool} should be blocked on protected path")
                self.assertIn("ADMIN", res["error"])

            # Open tools work
            r_drv, _ = execute_tool("discover_drives", {}, default_cfg)
            self.assertTrue(r_drv["ok"])
            r_ls, _ = execute_tool("list_directory", {"path": str(work)}, default_cfg)
            self.assertTrue(r_ls["ok"])
            self.assertEqual(r_ls["count"], 2)
            r_sc, _ = execute_tool("scan_directory", {"path": str(work)}, default_cfg)
            self.assertTrue(r_sc["ok"])
            r_ma, _ = execute_tool("music_audit", {"path": str(work)}, default_cfg)
            self.assertTrue(r_ma["ok"])

            # Read tools work on user files
            r_rd, _ = execute_tool("read_file", {"path": str(note)}, default_cfg)
            self.assertTrue(r_rd["ok"])
            self.assertIn("hello world", r_rd["content"])

            # Write tools: create, edit, organize (preserving 001), delete (quarantine) + undo
            new_file = work / "created.txt"
            r_wr, _ = execute_tool("write_file", {"path": str(new_file), "content": "alpha beta"}, default_cfg)
            self.assertTrue(r_wr["ok"])
            r_ed, _ = execute_tool("edit_file", {"path": str(new_file), "old_text": "beta", "new_text": "gamma"}, default_cfg)
            self.assertTrue(r_ed["ok"])
            self.assertEqual(new_file.read_text(encoding="utf-8"), "alpha gamma")

            r_org, _ = execute_tool("organize_files", {"path": str(work), "strategy": "number", "mode": "append", "dry_run": True}, default_cfg)
            self.assertTrue(r_org["ok"])
            self.assertTrue(mp3.exists())  # 001 preserved!

            r_del, _ = execute_tool("delete_files", {"paths": [str(new_file)], "root": str(work), "permanent": False}, default_cfg)
            self.assertTrue(r_del["ok"])
            self.assertEqual(r_del["handled"], 1)
            self.assertFalse(new_file.exists())

            r_tr, _ = execute_tool("inspect_trash", {"path": str(work)}, default_cfg)
            self.assertTrue(r_tr["ok"])
            self.assertEqual(r_tr["count"], 1)

            r_un, _ = execute_tool("restore_undo", {"path": str(work)}, default_cfg)
            self.assertTrue(r_un["ok"])
            self.assertEqual(r_un["restored"], 1)
            self.assertTrue(new_file.exists())

            # Admin shell tool works when explicitly enabled
            admin_cfg = DysFuncConfig(permissions=AIPermissions(open=True, read=True, write=True, admin=True))
            r_sh, _ = execute_tool("run_shell_command", {"command": "echo dysfunc_admin_ok"}, admin_cfg)
            self.assertTrue(r_sh["ok"])
            self.assertIn("dysfunc_admin_ok", r_sh["stdout"])

            # end_conversation sets should_end=True
            r_end, should_end = execute_tool("end_conversation", {"farewell": "Catch you later!"}, default_cfg)
            self.assertTrue(r_end["ok"])
            self.assertTrue(should_end)
            self.assertEqual(r_end["farewell"], "Catch you later!")

            preview = format_tool_call_preview("read_file", {"path": str(note)})
            self.assertIn("read_file(", preview)
        finally:
            if old_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_env

    def test_ai_providers_and_agent_loop_mocked(self) -> None:
        import io
        from contextlib import redirect_stdout
        from dysfunc_cli.ai_agent import build_system_prompt, run_ai_turn
        from dysfunc_cli.ai_providers import call_cohere, call_gemini
        from dysfunc_cli.config import AIPermissions, DysFuncConfig

        work = self.tmp / "agent_work"
        work.mkdir()
        (work / "song.mp3").write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 16)

        co_cfg = DysFuncConfig(
            provider="cohere",
            cohere_api_key="test-cohere",
            cohere_model="command-a-reasoning-08-2025",
            permissions=AIPermissions(open=True, read=True, write=False, admin=False),
        )
        prompt = build_system_prompt(co_cfg, work)
        self.assertIn("Write=OFF", prompt)
        self.assertIn("Admin=OFF", prompt)
        self.assertIn("cooperative", prompt.lower())
        self.assertIn("end_conversation", prompt)

        # Mock Cohere 2-round tool loop (thinking + tool_plan + tool_call -> final reply)
        co_calls: list[dict] = []

        def mock_cohere_http(url: str, headers: dict, payload: dict, timeout: float) -> dict:
            co_calls.append({"url": url, "headers": headers, "payload": payload})
            if len(co_calls) == 1:
                return {
                    "message": {
                        "tool_plan": "I should list the directory first.",
                        "content": [
                            {"type": "thinking", "thinking": "Inspecting folder contents."},
                        ],
                        "tool_calls": [
                            {
                                "id": "tc_1",
                                "type": "function",
                                "function": {"name": "list_directory", "arguments": f'{{"path": "{work.as_posix()}"}}'},
                            }
                        ],
                    }
                }
            return {
                "message": {
                    "content": [{"type": "text", "text": "Found song.mp3 in your folder!"}],
                }
            }

        # Direct provider parse check
        resp1 = call_cohere("test-cohere", "command-a-reasoning-08-2025", [{"role": "user", "content": "hi"}], http_post=mock_cohere_http)
        self.assertIn("Inspecting folder contents.", resp1.thinking)
        self.assertIn("I should list the directory first.", resp1.thinking)
        self.assertEqual(resp1.tool_calls[0].name, "list_directory")
        self.assertEqual(co_calls[0]["payload"].get("thinking"), {"type": "enabled"})

        # Agent loop check for Cohere
        co_calls.clear()
        buf = io.StringIO()
        with redirect_stdout(buf):
            reply, ended = run_ai_turn(co_cfg, work, "What's in here?", [], [], Style(enabled=False), http_post=mock_cohere_http)
        self.assertEqual(reply, "Found song.mp3 in your folder!")
        self.assertFalse(ended)
        self.assertEqual(len(co_calls), 2)
        self.assertIn("thought", buf.getvalue().lower())
        self.assertIn("/think", buf.getvalue())
        self.assertIn("list_directory", buf.getvalue())

        # Mock Gemini 2-round tool loop (thought + functionCall -> end_conversation)
        ge_cfg = DysFuncConfig(
            provider="gemini",
            gemini_api_key="test-gemini",
            gemini_model="gemini-helium",
        )
        ge_calls: list[dict] = []

        def mock_gemini_http(url: str, headers: dict, payload: dict, timeout: float) -> dict:
            ge_calls.append({"url": url, "headers": headers, "payload": payload})
            if len(ge_calls) == 1:
                return {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"thought": True, "text": "User confirmed goodbye."},
                                    {"functionCall": {"name": "end_conversation", "args": {"farewell": "Have a great day!"}}},
                                ]
                            }
                        }
                    ]
                }
            return {"candidates": [{"content": {"parts": [{"text": "Done"}]}}]}

        resp_g = call_gemini("test-gemini", "gemini-helium", "sys", [{"role": "user", "parts": [{"text": "yes bye"}]}], http_post=mock_gemini_http)
        self.assertIn("User confirmed goodbye.", resp_g.thinking)
        self.assertEqual(resp_g.tool_calls[0].name, "end_conversation")
        self.assertEqual(ge_calls[0]["headers"]["x-goog-api-key"], "test-gemini")

        ge_calls.clear()
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            reply_g, ended_g = run_ai_turn(ge_cfg, work, "yes bye", [], [], Style(enabled=False), http_post=mock_gemini_http)
        self.assertTrue(ended_g)
        self.assertEqual(reply_g, "Have a great day!")

    def test_updater_spinner_and_new_cli_help_commands(self) -> None:
        import io
        from contextlib import redirect_stdout
        from dysfunc_cli.cli import main
        from dysfunc_cli.config import DysFuncConfig
        from dysfunc_cli.spinner import Spinner
        from dysfunc_cli.updater import check_for_update, is_newer_version, parse_semver

        # Semver checks
        self.assertEqual(parse_semver("v2.1.3"), (2, 1, 3))
        self.assertTrue(is_newer_version("2.1.0", "2.0.0"))
        self.assertFalse(is_newer_version("2.0.0", "2.0.0"))
        self.assertFalse(is_newer_version("1.9.9", "2.0.0"))

        # Mock remote __init__.py via file:// URL
        mock_init = self.tmp / "mock_init.py"
        mock_init.write_text('__version__ = "9.9.9"\n', encoding="utf-8")
        cfg_dir = self.tmp / "cfg_upd"
        old_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(cfg_dir)
        try:
            cfg = DysFuncConfig()
            res = check_for_update(cfg, force=True, fetch_url=mock_init.as_uri())
            self.assertTrue(res.checked)
            self.assertTrue(res.update_available)
            self.assertEqual(res.latest_version, "9.9.9")

            # Spinner safe no-op when non-TTY / disabled style
            with Spinner("Working...", style=Style(enabled=False)) as sp:
                sp.update("Still working...")

            # New CLI help topics & jobs command
            for topic in ("ai", "settings", "update", "jobs"):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = main(["--no-color", "help", topic])
                self.assertEqual(rc, 0, f"help {topic} failed")
                self.assertTrue(buf.getvalue().strip())

            buf_j = io.StringIO()
            with redirect_stdout(buf_j):
                rc_j = main(["--no-color", "jobs"])
            self.assertEqual(rc_j, 0)
            self.assertIn("Job", buf_j.getvalue())

            buf_v = io.StringIO()
            with redirect_stdout(buf_v):
                with self.assertRaises(SystemExit) as cm:
                    main(["--version"])
            self.assertEqual(cm.exception.code, 0)
            self.assertIn("4.0.3", buf_v.getvalue())
        finally:
            if old_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_env

    def test_v21_any_file_metadata_redo_sizes_and_timeshift_guard(self) -> None:
        import base64
        import io
        import stat
        from contextlib import redirect_stdout
        from datetime import datetime, timedelta
        from dysfunc_cli.ai_tools import execute_tool
        from dysfunc_cli.cli import main
        from dysfunc_cli.config import DysFuncConfig, load_config, prune_expired_jobs
        from dysfunc_cli.undo import (
            HISTORY_DIRNAME,
            REDO_FILENAME,
            TIMESHIFT_NOTE,
            UNDO_FILENAME,
            UndoLog,
            load_receipt,
            redo_last_undo,
            rollback_last_run,
        )

        cfg_dir = self.tmp / "cfg_v21"
        ws = self.tmp / "coding_ws"
        old_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(cfg_dir)
        try:
            cfg = DysFuncConfig(retention_days=2)

            # 1. Default coding folders config tool
            r_ws, _ = execute_tool("configure_default_folders", {"action": "set_workspace", "path": str(ws)}, cfg)
            self.assertTrue(r_ws["ok"])
            self.assertTrue(ws.is_dir())
            self.assertEqual(load_config().default_workspace, str(ws.resolve()))

            extra = self.tmp / "other_proj"
            extra.mkdir()
            execute_tool("configure_default_folders", {"action": "add", "path": str(extra)}, cfg)
            self.assertEqual(len(load_config().default_folders), 2)
            execute_tool("configure_default_folders", {"action": "remove", "path": str(extra)}, cfg)
            self.assertEqual(len(load_config().default_folders), 1)

            # 2. Create ANY file type: executable script + binary PNG via base64 + relative path inside default_workspace!
            r_sh, _ = execute_tool(
                "write_file",
                {"path": "hello.sh", "content": "#!/bin/sh\necho hi\n", "executable": True, "receipt_root": str(ws)},
                cfg,
            )
            self.assertTrue(r_sh["ok"])
            self.assertIsNone(r_sh["prev_size"])
            self.assertGreater(r_sh["new_size"], 0)
            self.assertIn("new →", r_sh["size_summary"])
            sh_path = ws / "hello.sh"
            self.assertTrue(sh_path.exists())
            self.assertTrue(bool(sh_path.stat().st_mode & stat.S_IXUSR))

            # Undo create -> writes .dysfunc-redo.json -> redo restores exact file!
            ub = rollback_last_run(ws)
            self.assertEqual(ub.restored, 1)
            self.assertTrue(ub.redo_saved)
            self.assertFalse(sh_path.exists())
            self.assertTrue((ws / REDO_FILENAME).exists())

            rd = redo_last_undo(ws)
            self.assertEqual(rd.restored, 1)
            self.assertTrue(sh_path.exists())
            self.assertTrue((ws / UNDO_FILENAME).exists())

            # Binary file creation via base64
            raw_bin = b"\x89PNG\r\n\x1a\n" + b"\x00\x01\x02\x03" * 4
            r_bin, _ = execute_tool(
                "write_file",
                {
                    "path": str(ws / "pixel.png"),
                    "content_base64": base64.b64encode(raw_bin).decode("ascii"),
                    "receipt_root": str(ws),
                },
                cfg,
            )
            self.assertTrue(r_bin["ok"])
            self.assertEqual((ws / "pixel.png").read_bytes(), raw_bin)

            # 3. Batch scaffold in one receipt
            r_dir, _ = execute_tool("create_directory", {"path": str(ws / "src"), "receipt_root": str(ws)}, cfg)
            self.assertTrue(r_dir["ok"])
            r_bat, _ = execute_tool(
                "batch_create_files",
                {
                    "root": str(ws),
                    "files": [
                        {"path": "src/app.py", "content": "print('v1')\n"},
                        {"path": "README.md", "content": "# Demo\n"},
                    ],
                },
                cfg,
            )
            self.assertTrue(r_bat["ok"])
            self.assertEqual(r_bat["count"], 2)

            # 4. Patch file (line range + replace + append) + Undo/Redo exact bytes & sizes
            app_py = ws / "src" / "app.py"
            orig_size = app_py.stat().st_size
            r_pt, _ = execute_tool(
                "patch_file",
                {
                    "path": str(app_py),
                    "replacements": [{"old_text": "v1", "new_text": "v2 - bigger message"}],
                    "append": "print('bye')\n",
                    "receipt_root": str(ws),
                },
                cfg,
            )
            self.assertTrue(r_pt["ok"])
            self.assertEqual(r_pt["prev_size"], orig_size)
            self.assertGreater(r_pt["new_size"], orig_size)
            edited_bytes = app_py.read_bytes()

            rec = load_receipt(ws, "undo")
            self.assertIsNotNone(rec)
            self.assertEqual(rec["actions"][0]["prev_size"], orig_size)
            self.assertEqual(rec["actions"][0]["new_size"], len(edited_bytes))

            # Undo edit -> back to exact original bytes
            rollback_last_run(ws)
            self.assertEqual(app_py.read_text(encoding="utf-8"), "print('v1')\n")
            # Redo edit -> back to exact edited bytes
            redo_last_undo(ws)
            self.assertEqual(app_py.read_bytes(), edited_bytes)

            # 5. Metadata editing: MP3 ID3v2.3 tags, chmod mode, and mtime + Undo/Redo!
            mp3 = ws / "track.mp3"
            _make_id3v23_mp3(mp3, track="1", title="Old Title", artist="Old Artist")
            orig_mp3_bytes = mp3.read_bytes()
            orig_mtime = mp3.stat().st_mtime
            r_md, _ = execute_tool(
                "edit_metadata",
                {
                    "path": str(mp3),
                    "mode": "0750",
                    "mtime": "2024-06-15T10:30:00",
                    "id3": {"title": "New Shiny Title", "artist": "New Artist", "album": "LP1", "track": "5"},
                    "receipt_root": str(ws),
                },
                cfg,
            )
            self.assertTrue(r_md["ok"])
            tag_after = read_audio_tag(mp3)
            self.assertEqual(tag_after.title, "New Shiny Title")
            self.assertEqual(tag_after.artist, "New Artist")
            self.assertEqual(tag_after.track, 5)
            self.assertEqual(stat.S_IMODE(mp3.stat().st_mode), 0o750)

            # Undo metadata restores original MP3 bytes (old ID3) & mtime!
            rollback_last_run(ws)
            self.assertEqual(mp3.read_bytes(), orig_mp3_bytes)
            self.assertAlmostEqual(mp3.stat().st_mtime, orig_mtime, delta=2.0)
            # Redo metadata re-applies new ID3 & mode!
            redo_last_undo(ws)
            self.assertEqual(read_audio_tag(mp3).title, "New Shiny Title")
            self.assertEqual(stat.S_IMODE(mp3.stat().st_mode), 0o750)

            # 6. inspect_receipt & CLI redo/help
            r_ins, _ = execute_tool("inspect_receipt", {"path": str(ws), "which": "undo"}, cfg)
            self.assertTrue(r_ins["ok"])
            self.assertIn("→", r_ins["actions"][0]["size_summary"])

            buf_h = io.StringIO()
            with redirect_stdout(buf_h):
                self.assertEqual(main(["--no-color", "help", "redo"]), 0)
            self.assertIn(".dysfunc-redo.json", buf_h.getvalue())

            buf_u = io.StringIO()
            with redirect_stdout(buf_u):
                self.assertEqual(main(["--no-color", "undo", str(ws), "-y"]), 0)
            self.assertIn("Saved .dysfunc-redo.json", buf_u.getvalue())

            buf_r = io.StringIO()
            with redirect_stdout(buf_r):
                self.assertEqual(main(["--no-color", "redo", str(ws), "-y"]), 0)
            self.assertIn("Re-applied", buf_r.getvalue())

            # 7. Timeshift warning on protected Linux system paths
            sys_log = UndoLog(root=ws)
            sys_log.record_create(Path("/etc/fake_dysfunc_file"), 42)
            self.assertEqual(sys_log.actions, [])
            self.assertTrue(sys_log.system_warnings)
            self.assertIn("Timeshift", sys_log.system_warnings[0])
            self.assertIn("Timeshift", TIMESHIFT_NOTE)

            # 8. Retention pruning deletes undo, redo, and .dysfunc-history (never user files!)
            (ws / REDO_FILENAME).write_text("{}", encoding="utf-8")
            self.assertTrue((ws / HISTORY_DIRNAME).is_dir())
            pruned = prune_expired_jobs(datetime.now() + timedelta(days=5))
            self.assertEqual(pruned, 1)
            self.assertFalse((ws / UNDO_FILENAME).exists())
            self.assertFalse((ws / REDO_FILENAME).exists())
            self.assertFalse((ws / HISTORY_DIRNAME).exists())
            self.assertTrue(mp3.exists())  # User file untouched!
        finally:
            if old_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_env

    def test_v21_skills_and_thinking_dropdown(self) -> None:
        import io
        from contextlib import redirect_stdout
        from dysfunc_cli.ai_agent import build_system_prompt, open_thinking_dropdown, render_thinking_block
        from dysfunc_cli.ai_tools import execute_tool
        from dysfunc_cli.config import DysFuncConfig, get_skills_dir

        cfg_dir = self.tmp / "cfg_skills"
        old_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(cfg_dir)
        try:
            # Add a custom user skill
            sdir = get_skills_dir()
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / "rust-helper.md").write_text("# Rust Cargo scaffolding helper\nUse cargo check.\n", encoding="utf-8")

            cfg = DysFuncConfig(thinking_mode="dropdown", default_workspace=str(self.tmp))
            r_sk, _ = execute_tool("list_skills", {}, cfg)
            self.assertTrue(r_sk["ok"])
            names = [s["name"] for s in r_sk["skills"]]
            self.assertIn("create-any-file", names)
            self.assertIn("metadata-editor", names)
            self.assertIn("safe-rollback", names)
            self.assertIn("rust-helper", names)

            sys_prompt = build_system_prompt(cfg, self.tmp)
            self.assertNotIn("Timeshift", sys_prompt)
            self.assertIn("apologize", sys_prompt.lower())
            self.assertIn("rust-helper", sys_prompt)
            self.assertIn("EXTREME care", sys_prompt)
            self.assertIn("unprompted legal warnings", sys_prompt.lower())

            # Auto-save API key from env to device (0600)
            import stat as _stat
            from dysfunc_cli.config import get_config_path, load_config
            old_co = os.environ.get("COHERE_API_KEY")
            os.environ["COHERE_API_KEY"] = "co_auto_saved_test_9999"
            try:
                auto_cfg = DysFuncConfig(provider="cohere")
                self.assertTrue(auto_cfg.auto_save_active_key())
                self.assertEqual(load_config().cohere_api_key, "co_auto_saved_test_9999")
                self.assertEqual(_stat.S_IMODE(get_config_path().stat().st_mode), 0o600)
                # Second call is a no-op
                self.assertFalse(auto_cfg.auto_save_active_key())
            finally:
                if old_co is None:
                    os.environ.pop("COHERE_API_KEY", None)
                else:
                    os.environ["COHERE_API_KEY"] = old_co

            # Thinking modes: compact (one-line, zero box clutter), stream, expanded, off
            secret_thought = "Line one secret thought\nLine two detail"
            b_drop = io.StringIO()
            with redirect_stdout(b_drop):
                render_thinking_block(secret_thought, Style(enabled=False), mode="compact", duration_sec=1.2, thought_index=1)
            self.assertIn("▸ thought #1", b_drop.getvalue())
            self.assertNotIn("╭─", b_drop.getvalue())
            self.assertIn("/think", b_drop.getvalue())
            self.assertNotIn("Line one secret thought", b_drop.getvalue())

            b_stream = io.StringIO()
            with redirect_stdout(b_stream):
                render_thinking_block(secret_thought, Style(enabled=False), mode="stream", duration_sec=1.2, thought_index=2)
            # Speed-reader non-TTY fallback shows only the single latest line (no wall of text!)
            self.assertIn("Line two detail", b_stream.getvalue())
            self.assertNotIn("Line one secret thought", b_stream.getvalue())

            b_exp = io.StringIO()
            with redirect_stdout(b_exp):
                render_thinking_block(secret_thought, Style(enabled=False), mode="expanded", duration_sec=1.2, thought_index=1)
            self.assertIn("THOUGHT #1", b_exp.getvalue())
            self.assertIn("Line one secret thought", b_exp.getvalue())

            b_hid = io.StringIO()
            with redirect_stdout(b_hid):
                render_thinking_block(secret_thought, Style(enabled=False), mode="off", duration_sec=1.2, thought_index=1)
            self.assertEqual(b_hid.getvalue(), "")

            # Interactive toggle helper expands thought #1 then collapses it
            history = [{"index": 1, "duration": 0.9, "model": "test", "text": secret_thought, "expanded": False}]
            b_tog = io.StringIO()
            with redirect_stdout(b_tog):
                open_thinking_dropdown(history, Style(enabled=False), arg="1")
            self.assertTrue(history[0]["expanded"])
            self.assertIn("THOUGHT #1", b_tog.getvalue())
            with redirect_stdout(io.StringIO()):
                open_thinking_dropdown(history, Style(enabled=False), arg="1")
            self.assertFalse(history[0]["expanded"])
        finally:
            if old_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_env

    def test_v22_markdown_memory_preferences_thinking_off_and_limits(self) -> None:
        from dysfunc_cli.ai_agent import build_system_prompt
        from dysfunc_cli.ai_providers import (
            QuotaExhaustedError,
            RateLimitError,
            _classify_http_error,
            call_cohere,
            call_gemini,
        )
        from dysfunc_cli.ai_tools import execute_tool
        from dysfunc_cli.config import DysFuncConfig
        from dysfunc_cli.markdown_render import render_markdown

        # 1. Real ANSI Markdown rendering (**bold**, *italic*, `code`, headings, code block)
        styled = "\n".join(render_markdown(
            "# Title\nHere is **bold** and *italic* and `**literal**`\n```py\nx = 1\n```",
            Style(enabled=True),
            indent="",
        ))
        self.assertIn("\033[1mbold\033[22m", styled)
        self.assertIn("\033[3mitalic\033[23m", styled)
        self.assertIn("**literal**", styled)  # ** inside inline code stays literal!
        self.assertIn("x = 1", styled)

        # 2. Persistent MEMORY.md (global + workspace) & PREFERENCES.md tools
        cfg_dir = self.tmp / "cfg_v22"
        ws = self.tmp / "ws_v22"
        ws.mkdir()
        old_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(cfg_dir)
        try:
            cfg = DysFuncConfig(default_workspace=str(ws), thinking_mode="off")
            r_m, _ = execute_tool("update_memory", {"content": "- User runs Linux Mint 22.3 (Zena)."}, cfg)
            self.assertTrue(r_m["ok"])
            r_wm, _ = execute_tool(
                "update_memory",
                {"scope": "workspace", "workspace": str(ws), "content": "- Keep MP3 width 3 digits."},
                cfg,
            )
            self.assertTrue(r_wm["ok"])
            r_p, _ = execute_tool("update_preferences", {"content": "- Be witty and drop customer-service tone."}, cfg)
            self.assertTrue(r_p["ok"])

            self.assertIn("Linux Mint 22.3", execute_tool("read_memory", {}, cfg)[0]["content"])
            self.assertIn("witty", execute_tool("read_preferences", {}, cfg)[0]["content"])

            sp = build_system_prompt(cfg, ws)
            self.assertIn("Linux Mint 22.3", sp)
            self.assertIn("Keep MP3 width 3 digits.", sp)
            self.assertIn("witty", sp)
            self.assertIn("alternative to Claude Code", sp)

            # 3. thinking_enabled=False disables thinking on Cohere & Gemini payloads
            seen_co: list[dict] = []
            call_cohere(
                "k",
                "command-a-reasoning-08-2025",
                [{"role": "user", "content": "hi"}],
                http_post=lambda u, h, p, t: (seen_co.append(p) or {"message": {"content": [{"type": "text", "text": "ok"}]}}),
                thinking_enabled=False,
            )
            self.assertEqual(seen_co[0]["thinking"], {"type": "disabled"})

            seen_ge: list[dict] = []
            call_gemini(
                "k",
                "gemini-helium",
                "sys",
                [{"role": "user", "parts": [{"text": "hi"}]}],
                http_post=lambda u, h, p, t: (seen_ge.append(p) or {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}),
                thinking_enabled=False,
            )
            self.assertFalse(seen_ge[0]["generationConfig"]["thinkingConfig"]["includeThoughts"])

            # 4. Rate-limit & quota error classification
            self.assertIsInstance(_classify_http_error(429, "too many requests", ""), RateLimitError)
            self.assertIsInstance(_classify_http_error(402, "insufficient credits", ""), QuotaExhaustedError)
            self.assertIsInstance(_classify_http_error(403, "Quota exceeded for token limit", ""), QuotaExhaustedError)
        finally:
            if old_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_env

    def test_v232_custom_providers_key_rotation_and_live_models(self) -> None:
        import io
        import json
        import stat as _stat
        from contextlib import redirect_stdout
        from dysfunc_cli.ai_agent import run_ai_turn
        from dysfunc_cli.ai_providers import (
            RateLimitError,
            call_custom,
            call_groq,
            call_openrouter,
            fetch_models,
        )
        from dysfunc_cli.config import (
            DysFuncConfig,
            get_config_path,
            load_config,
            load_models_cache,
            save_models_cache,
        )
        from dysfunc_cli.custom_providers import (
            CustomProvider,
            ensure_providers_md,
            get_providers_md_path,
            load_custom_providers,
            save_custom_provider,
        )

        cfg_dir = self.tmp / "cfg_v232"
        old_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        old_groq = os.environ.get("GROQ_API_KEY")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(cfg_dir)
        try:
            # 1. Starter PROVIDERS.md created with commented examples (zero active until uncommented)
            md_path = ensure_providers_md()
            self.assertTrue(md_path.exists())
            self.assertEqual(load_custom_providers(), {})

            # Save two custom providers & verify round-trip + overwrite update
            save_custom_provider(CustomProvider(
                id="ollama",
                name="Ollama Local",
                base_url="http://localhost:11434/v1/",
                auth_required=False,
            ))
            save_custom_provider(CustomProvider(
                id="mistral",
                name="Mistral Cloud",
                base_url="https://api.mistral.ai/v1",
                env_key="MISTRAL_API_KEY",
                default_model="mistral-small-latest",
                auth_required=True,
            ))
            save_custom_provider(CustomProvider(
                id="ollama",
                name="Ollama Updated",
                base_url="http://127.0.0.1:11434/v1",
                auth_required=False,
            ))
            loaded = load_custom_providers()
            self.assertIn("ollama", loaded)
            self.assertIn("mistral", loaded)
            self.assertEqual(loaded["ollama"].name, "Ollama Updated")
            self.assertEqual(loaded["ollama"].normalized_base_url, "http://127.0.0.1:11434/v1")
            self.assertFalse(loaded["ollama"].auth_required)
            self.assertEqual(get_providers_md_path(), md_path)

            # 2. Legacy single-key migration + multi-key ring + comma-separated env auto-save
            legacy = DysFuncConfig.from_dict({
                "provider": "cohere",
                "cohere_api_key": "legacy_co_1",
                "cohere_model": "command-a-03-2025",
                "gemini_api_key": "legacy_ge_1",
                "gemini_model": "gemini-helium",
            })
            self.assertEqual(legacy.keys_for("cohere"), ["legacy_co_1"])
            self.assertEqual(legacy.model_for("cohere"), "command-a-03-2025")
            self.assertEqual(legacy.keys_for("gemini"), ["legacy_ge_1"])
            self.assertEqual(legacy.model_for("gemini"), "gemini-helium")

            os.environ["GROQ_API_KEY"] = "gsk_env_1, gsk_env_2, gsk_env_3"
            self.assertTrue(legacy.auto_save_active_key())
            reloaded = load_config()
            self.assertEqual(reloaded.keys_for("groq"), ["gsk_env_1", "gsk_env_2", "gsk_env_3"])
            self.assertEqual(_stat.S_IMODE(get_config_path().stat().st_mode), 0o600)
            self.assertEqual(reloaded.remove_api_key("groq", 2), "gsk_env_3")
            self.assertEqual(len(reloaded.saved_keys_for("groq")), 2)

            # Models cache round-trip
            save_models_cache("groq", [("llama-3.3-70b-versatile", "Meta · 128k ctx")])
            self.assertEqual(load_models_cache("groq"), [("llama-3.3-70b-versatile", "Meta · 128k ctx")])

            # 3. Live fetch_models across ALL 5 providers
            def _mock_get(url: str, headers: dict, timeout: float) -> dict:
                if "cohere.com" in url:
                    return {"models": [{"name": "command-live-1", "context_length": 128000, "features": ["tools", "reasoning"]}]}
                if "generativelanguage.googleapis.com" in url:
                    return {"models": [
                        {"name": "models/gemini-live-1", "displayName": "Gemini Live", "inputTokenLimit": 1000000, "supportedGenerationMethods": ["generateContent"]},
                        {"name": "models/embed-only", "supportedGenerationMethods": ["embedContent"]},
                    ]}
                if "groq.com" in url:
                    return {"data": [{"id": "groq-live-1", "owned_by": "Groq", "context_window": 131072}]}
                if "openrouter.ai" in url:
                    return {"data": [
                        {"id": "paid/model-a", "name": "Paid A", "context_length": 64000, "pricing": {"prompt": "0.001", "completion": "0.002"}},
                        {"id": "free/model-z", "name": "Free Z", "context_length": 128000, "pricing": {"prompt": "0", "completion": "0"}},
                    ]}
                return {"data": [{"id": "qwen2.5-coder:7b", "owned_by": "ollama"}]}

            co_m = fetch_models("cohere", api_key="k", http_get=_mock_get)
            self.assertEqual(co_m[0][0], "command-live-1")
            self.assertIn("reasoning", co_m[0][1])

            ge_m = fetch_models("gemini", api_key="k", http_get=_mock_get)
            self.assertEqual([m[0] for m in ge_m], ["gemini-live-1"])

            gr_m = fetch_models("groq", api_key="k", http_get=_mock_get)
            self.assertEqual(gr_m[0][0], "groq-live-1")

            or_m = fetch_models("openrouter", http_get=_mock_get)
            # Free model bubbled to the top!
            self.assertEqual(or_m[0][0], "free/model-z")
            self.assertTrue(or_m[0][1].startswith("FREE"))

            cu_m = fetch_models("ollama", base_url="http://localhost:11434/v1", http_get=_mock_get)
            self.assertEqual(cu_m[0][0], "qwen2.5-coder:7b")

            # 4. OpenAI-compatible chat calls (Groq, OpenRouter, Custom w/ reasoning_content & tool_calls)
            seen_headers: list[dict] = []

            def _mock_oai_post(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                seen_headers.append({"url": url, "headers": headers})
                return {
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "reasoning_content": "Let me inspect quickly.",
                            "content": "Done!",
                            "tool_calls": [{
                                "id": "tc_1",
                                "type": "function",
                                "function": {"name": "system_snapshot", "arguments": json.dumps({})},
                            }],
                        }
                    }]
                }

            r_gr = call_groq("gk", "groq-live-1", [{"role": "user", "content": "hi"}], http_post=_mock_oai_post)
            self.assertEqual(r_gr.thinking, "Let me inspect quickly.")
            self.assertEqual(r_gr.tool_calls[0].name, "system_snapshot")
            self.assertEqual(seen_headers[-1]["url"], "https://api.groq.com/openai/v1/chat/completions")

            r_or = call_openrouter("ok", "free/model-z", [{"role": "user", "content": "hi"}], http_post=_mock_oai_post)
            self.assertEqual(r_or.text, "Done!")
            self.assertEqual(seen_headers[-1]["headers"].get("X-Title"), "DysFunction")

            r_cu = call_custom("http://localhost:11434/v1", "", "qwen2.5-coder:7b", [{"role": "user", "content": "hi"}], http_post=_mock_oai_post, auth_required=False)
            self.assertEqual(r_cu.text, "Done!")
            self.assertNotIn("Authorization", seen_headers[-1]["headers"])

            # 5. Automatic API key rotation inside run_ai_turn
            rot_cfg = DysFuncConfig(
                provider="groq",
                api_keys={"groq": ["bad_key_1", "good_key_2"]},
                active_key_index={"groq": 0},
                models={"groq": "groq-live-1"},
                thinking_mode="off",
            )
            used_auths: list[str] = []

            def _rotating_post(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                auth = headers.get("Authorization", "")
                used_auths.append(auth)
                if "bad_key_1" in auth:
                    raise RateLimitError("HTTP 429: tokens per minute exceeded")
                return {"choices": [{"message": {"role": "assistant", "content": "Rotated cleanly!"}}]}

            buf_rot = io.StringIO()
            with redirect_stdout(buf_rot):
                reply, should_exit = run_ai_turn(
                    rot_cfg,
                    self.tmp,
                    "hello",
                    [],
                    [],
                    Style(enabled=False),
                    http_post=_rotating_post,
                    openai_messages=[],
                )
            self.assertFalse(should_exit)
            self.assertEqual(reply, "Rotated cleanly!")
            self.assertEqual(used_auths, ["Bearer bad_key_1", "Bearer good_key_2"])
            self.assertIn("switched to Key #2", buf_rot.getvalue())

            # All keys exhausted raises RateLimitError cleanly
            def _all_limited(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                raise RateLimitError("HTTP 429: limit")

            with self.assertRaises(RateLimitError):
                with redirect_stdout(io.StringIO()):
                    run_ai_turn(rot_cfg, self.tmp, "again", [], [], Style(enabled=False), http_post=_all_limited, openai_messages=[])
        finally:
            if old_groq is None:
                os.environ.pop("GROQ_API_KEY", None)
            else:
                os.environ["GROQ_API_KEY"] = old_groq
            if old_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_env

    def test_v232_nine_new_ai_tools(self) -> None:
        from dysfunc_cli.ai_tools import execute_tool
        from dysfunc_cli.config import DysFuncConfig
        from dysfunc_cli.undo import redo_last_undo, rollback_last_run

        ws = self.tmp / "ws_tools_v232"
        dir_a = ws / "dir_a"
        dir_b = ws / "dir_b"
        (dir_a / "sub").mkdir(parents=True)
        dir_b.mkdir(parents=True)
        (dir_a / "same.txt").write_text("hello world\n", encoding="utf-8")
        (dir_b / "same.txt").write_text("hello world\n", encoding="utf-8")
        (dir_a / "only_a.py").write_text("print('old_token')\n", encoding="utf-8")
        (dir_a / "sub" / "nested.md").write_text("old_token here\n", encoding="utf-8")
        (dir_b / "only_b.txt").write_text("extra\n", encoding="utf-8")
        (dir_a / "diff.txt").write_text("line 1\nline 2\n", encoding="utf-8")
        (dir_b / "diff.txt").write_text("line 1\nline two\n", encoding="utf-8")
        os.symlink(dir_a / "missing_file.txt", dir_a / "broken_link")

        cfg_dir = self.tmp / "cfg_tools_v232"
        old_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(cfg_dir)
        try:
            cfg = DysFuncConfig(default_workspace=str(ws))

            # 1. folder_tree
            r_tree, _ = execute_tool("folder_tree", {"path": str(dir_a), "max_depth": 3}, cfg)
            self.assertTrue(r_tree["ok"])
            self.assertIn("sub/", r_tree["tree"])
            self.assertIn("nested.md", r_tree["tree"])

            # 2. compare_folders
            r_cmp, _ = execute_tool("compare_folders", {"path_a": str(dir_a), "path_b": str(dir_b), "recursive": False}, cfg)
            self.assertTrue(r_cmp["ok"])
            self.assertIn("only_a.py", r_cmp["only_in_a"])
            self.assertIn("only_b.txt", r_cmp["only_in_b"])
            self.assertEqual(r_cmp["different_sizes"][0]["rel"], "diff.txt")

            # 3. symlink_info
            r_sym, _ = execute_tool("symlink_info", {"path": str(dir_a), "broken_only": True}, cfg)
            self.assertTrue(r_sym["ok"])
            self.assertEqual(r_sym["broken_count"], 1)

            # 4. system_snapshot
            r_sys, _ = execute_tool("system_snapshot", {"path": str(ws)}, cfg)
            self.assertTrue(r_sys["ok"])
            self.assertGreaterEqual(r_sys["cpu_count"], 1)
            self.assertIn("disk_free", r_sys)

            # 5. diff_files
            r_dif, _ = execute_tool("diff_files", {"path_a": str(dir_a / "diff.txt"), "path_b": str(dir_b / "diff.txt")}, cfg)
            self.assertTrue(r_dif["ok"])
            self.assertFalse(r_dif["identical"])
            self.assertIn("-line 2", r_dif["diff"])
            self.assertIn("+line two", r_dif["diff"])

            # 6. move_or_copy (copy + move safety + overwrite=False)
            copied = ws / "same_copy.txt"
            r_cp, _ = execute_tool("move_or_copy", {"src": str(dir_a / "same.txt"), "dst": str(copied), "mode": "copy"}, cfg)
            self.assertTrue(r_cp["ok"])
            self.assertTrue(copied.exists())
            r_dup, _ = execute_tool("move_or_copy", {"src": str(dir_a / "same.txt"), "dst": str(copied), "mode": "copy"}, cfg)
            self.assertFalse(r_dup["ok"])

            moved = ws / "same_moved.txt"
            r_mv, _ = execute_tool("move_or_copy", {"src": str(copied), "dst": str(moved), "mode": "move"}, cfg)
            self.assertTrue(r_mv["ok"])
            self.assertFalse(copied.exists())
            self.assertTrue(moved.exists())

            # 7. archive_files (.zip) & 8. extract_archive + zip-slip protection
            arc = ws / "bundle.zip"
            r_arc, _ = execute_tool("archive_files", {"sources": [str(dir_b)], "output_path": str(arc)}, cfg)
            self.assertTrue(r_arc["ok"])
            self.assertTrue(arc.exists())

            out_dir = ws / "extracted"
            r_ext, _ = execute_tool("extract_archive", {"archive_path": str(arc), "dest_dir": str(out_dir)}, cfg)
            self.assertTrue(r_ext["ok"])
            self.assertTrue((out_dir / "dir_b" / "only_b.txt").exists())

            evil_zip = ws / "evil.zip"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("../escape.txt", "boom")
            r_evil, _ = execute_tool("extract_archive", {"archive_path": str(evil_zip), "dest_dir": str(out_dir)}, cfg)
            self.assertFalse(r_evil["ok"])
            self.assertIn("zip-slip", r_evil["error"].lower())

            # 9. replace_in_files dry_run + apply + Undo/Redo
            r_dry, _ = execute_tool(
                "replace_in_files",
                {"path": str(dir_a), "old_text": "old_token", "new_text": "new_token", "dry_run": True},
                cfg,
            )
            self.assertTrue(r_dry["ok"])
            self.assertEqual(r_dry["files_changed"], 2)
            self.assertIn("old_token", (dir_a / "only_a.py").read_text(encoding="utf-8"))

            r_rep, _ = execute_tool(
                "replace_in_files",
                {"path": str(dir_a), "old_text": "old_token", "new_text": "new_token"},
                cfg,
            )
            self.assertTrue(r_rep["ok"])
            self.assertEqual(r_rep["total_replacements"], 2)
            self.assertIn("new_token", (dir_a / "only_a.py").read_text(encoding="utf-8"))
            self.assertIn("new_token", (dir_a / "sub" / "nested.md").read_text(encoding="utf-8"))

            u_res = rollback_last_run(dir_a)
            self.assertEqual(u_res.restored, 2)
            self.assertIn("old_token", (dir_a / "only_a.py").read_text(encoding="utf-8"))
            rd_res = redo_last_undo(dir_a)
            self.assertEqual(rd_res.restored, 2)
            self.assertIn("new_token", (dir_a / "only_a.py").read_text(encoding="utf-8"))
        finally:
            if old_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_env

    def test_final_ui_cards_read_docs_and_terminal_output_control(self) -> None:
        import io
        from contextlib import redirect_stdout
        from dysfunc_cli.ai_agent import _render_ai_card, _render_terminal_card, build_system_prompt
        from dysfunc_cli.ai_tools import execute_tool
        from dysfunc_cli.config import AIPermissions, DysFuncConfig

        ws = self.tmp / "ws_final"
        ws.mkdir()

        # 1. Color-coded boxed AI card & terminal card render cleanly (with & without ANSI)
        b_ai = io.StringIO()
        with redirect_stdout(b_ai):
            _render_ai_card("Hello **friend**!", Style(enabled=True), label="DYSFUNCTION AI · test")
        ai_out = b_ai.getvalue()
        self.assertIn("╭─", ai_out)
        self.assertIn("DYSFUNCTION AI", ai_out)
        self.assertIn("\033[1mtest\033[0m", ai_out)
        self.assertIn("╰─", ai_out)
        self.assertIn("\033[1;36m", ai_out)
        self.assertIn("\033[1mfriend\033[22m", ai_out)

        b_term = io.StringIO()
        with redirect_stdout(b_term):
            _render_terminal_card(
                {
                    "ok": True,
                    "command": "echo hi",
                    "returncode": 0,
                    "elapsed_sec": 0.02,
                    "stdout": "hi",
                    "stderr": "",
                    "saved_path": str(ws / "dysfunc-data" / "out.log"),
                },
                Style(enabled=False),
            )
        self.assertIn("TERMINAL · rc=0", b_term.getvalue())
        self.assertIn("$ echo hi", b_term.getvalue())
        self.assertIn("dysfunc-data/out.log", b_term.getvalue())

        # 2. read_docs tool reads TUTORIAL.md, lists docs & supports keyword search
        cfg_safe = DysFuncConfig(default_workspace=str(ws), permissions=AIPermissions(open=True, read=True, write=True, admin=False))
        r_list, _ = execute_tool("read_docs", {"doc": "list"}, cfg_safe)
        self.assertTrue(r_list["ok"])
        self.assertTrue(any(d["id"] == "tutorial" and d["exists"] for d in r_list["docs"]))

        r_tut, _ = execute_tool("read_docs", {"doc": "tutorial", "start_line": 1, "max_lines": 20}, cfg_safe)
        self.assertTrue(r_tut["ok"])
        self.assertIn("DysFunction Complete Technical Tutorial", r_tut["content"])

        r_q, _ = execute_tool("read_docs", {"doc": "tutorial", "query": "run_shell_command"}, cfg_safe)
        self.assertTrue(r_q["ok"])
        self.assertGreaterEqual(r_q["matches"], 1)

        # System prompt includes exact tool-calling reference, check_permissions & dysfunc-data/
        sp = build_system_prompt(cfg_safe, ws)
        self.assertIn("Exact Tool-Calling Reference", sp)
        self.assertIn("check_permissions", sp)
        self.assertIn("ANY time mid-chat", sp)
        self.assertIn("read_docs", sp)
        self.assertIn("dysfunc-data/", sp)

        # check_permissions reflects live mid-chat permission changes immediately
        r_p1, _ = execute_tool("check_permissions", {}, cfg_safe)
        self.assertTrue(r_p1["ok"])
        self.assertFalse(r_p1["admin"])
        cfg_safe.permissions.admin = True
        r_p2, _ = execute_tool("check_permissions", {}, cfg_safe)
        self.assertTrue(r_p2["admin"])
        cfg_safe.permissions.admin = False

        # 3. run_shell_command blocked when Admin=OFF
        r_blk, _ = execute_tool("run_shell_command", {"command": "echo nope"}, cfg_safe)
        self.assertFalse(r_blk["ok"])
        self.assertIn("ADMIN", r_blk["error"])

        # 4. run_shell_command full output control when Admin=ON
        cfg_admin = DysFuncConfig(default_workspace=str(ws), permissions=AIPermissions(open=True, read=True, write=True, admin=True))
        r_cmd, _ = execute_tool(
            "run_shell_command",
            {
                "command": (
                    "python3 -c \"import os, sys; "
                    "data = sys.stdin.read().strip(); "
                    "print('\\x1b[32mINFO alpha\\x1b[0m', flush=True); "
                    "print('WARN beta ' + os.environ.get('MY_TAG', ''), flush=True); "
                    "print('ERROR gamma ' + data, flush=True); "
                    "print('ERROR delta', flush=True); "
                    "sys.stderr.write('WARN from_stderr\\n')\""
                ),
                "env": {"MY_TAG": "TAG42"},
                "stdin_text": "STDIN_OK",
                "grep": "WARN|ERROR",
                "tail_lines": 3,
                "merge_stderr": True,
                "strip_ansi": True,
                "save_output_to": "cmd_audit.log",
            },
            cfg_admin,
        )
        self.assertTrue(r_cmd["ok"])
        self.assertEqual(r_cmd["returncode"], 0)
        self.assertNotIn("\x1b[", r_cmd["stdout"])
        self.assertIn("ERROR gamma STDIN_OK", r_cmd["stdout"])
        self.assertIn("WARN from_stderr", r_cmd["stdout"])
        self.assertNotIn("INFO alpha", r_cmd["stdout"])
        self.assertTrue(r_cmd["stdout_truncated"])
        self.assertEqual(r_cmd["total_stdout_lines"], 5)
        saved_p = Path(r_cmd["saved_path"])
        self.assertTrue(saved_p.exists())
        self.assertEqual(saved_p.parent.name, "dysfunc-data")
        self.assertIn("TAG42", saved_p.read_text(encoding="utf-8"))

        # Timeout returns clean structured error
        r_to, _ = execute_tool("run_shell_command", {"command": "sleep 3", "timeout": 1, "hard_timeout": True}, cfg_admin)
        self.assertFalse(r_to["ok"])
        self.assertTrue(r_to["timed_out"])

    def test_v245_markdown_wrapping_bold_model_and_speed_reader(self) -> None:
        import io
        import unittest.mock
        from contextlib import redirect_stdout
        from dysfunc_cli.ai_agent import (
            _chat_rule_width,
            _render_ai_card,
            _split_speed_chunks,
            render_thinking_block,
        )
        from dysfunc_cli.markdown_render import render_markdown, visible_len

        # 1. Double-escaped prose (\n\n and \") is repaired outside code, untouched inside code
        cohere_like = (
            "Here's the blueprint:\\n\\n"
            "- Tone: \\\"Friendly, sharp, witty when the vibe fits.\\\"\\n"
            "- Code: `print(\"a\\nb\")`\\n\\n"
            "Want to tweak these **prefs**?"
        )
        lines = render_markdown(cohere_like, Style(enabled=False), indent="", max_width=56)
        joined = "\n".join(lines)
        self.assertNotIn("\\n\\n", joined)
        self.assertNotIn('\\"', joined)
        self.assertIn('"Friendly, sharp, witty when the vibe fits."', joined)
        self.assertIn('`print("a\\nb")`', joined)
        # Wrapped bullet continuation keeps hanging indent
        self.assertTrue(any(ln.startswith("- Tone:") for ln in lines))
        self.assertTrue(all(visible_len(ln) <= 56 for ln in lines))

        # Fenced code blocks keep literal \n intact
        fenced = "Intro:\\n\\n```python\ns = \"hello\\nworld\"\n```"
        f_lines = render_markdown(fenced, Style(enabled=False), indent="", max_width=64)
        self.assertIn('  s = "hello\\nworld"', f_lines)

        # 2. Bold AI model header, single space after ╭─, pixel-aligned top/bottom border, wrapped body
        buf = io.StringIO()
        long_msg = (
            "Oh, absolutely! Here is a super long sentence explaining your config:\\n\\n"
            "- Formatting: \\\"Keep it concise and scannable with zero giant walls of unwrapped text.\\\"\\n"
            "- File: /home/user/.config/dysfunc/PREFERENCES.md"
        )
        with redirect_stdout(buf):
            _render_ai_card(
                long_msg,
                Style(enabled=True),
                label="DYSFUNCTION AI · command-a-reasoning-08-2025",
            )
        out = buf.getvalue()
        self.assertIn("\033[1mcommand-a-reasoning-08-2025\033[0m", out)
        self.assertNotIn("╭─  DYSFUNC", out)
        raw_lines = [ln for ln in out.splitlines() if ln.strip()]
        top_w = visible_len(raw_lines[0])
        bot_w = visible_len(raw_lines[-1])
        self.assertEqual(top_w, bot_w)
        # No wrapped content line spills past the right border
        self.assertTrue(all(visible_len(ln) <= top_w for ln in raw_lines))
        # Plain text bullets styled as cyan •
        self.assertIn("•", out)
        self.assertNotIn("\\n", out)

        # 3. Speed-reader chunks & readable pacing
        thought = (
            "First let me inspect the Downloads folder carefully before proposing any changes. "
            "Then I will verify file sizes and check if backups exist."
        )
        chunks = _split_speed_chunks(thought, max_chars=44)
        self.assertGreaterEqual(len(chunks), 3)
        self.assertTrue(all(len(c) <= 44 for c in chunks))

        sleeps: list[float] = []

        class _FakeTTY(io.StringIO):
            def isatty(self) -> bool:
                return True

        fake_out = _FakeTTY()
        with unittest.mock.patch("sys.stdout", fake_out), unittest.mock.patch(
            "dysfunc_cli.ai_agent.time.sleep", side_effect=sleeps.append
        ):
            render_thinking_block(thought, Style(enabled=False), mode="stream", duration_sec=2.3, thought_index=7)

        tty_text = fake_out.getvalue()
        self.assertIn("\r\033[2K", tty_text)
        self.assertIn("[1/", tty_text)
        self.assertIn("▸ thought #7", tty_text)
        # Every beat is brisk and readable (~0.14s-0.38s) — not a 0.055s flash or sluggish 0.75s stall
        self.assertTrue(all(0.14 <= s <= 0.40 for s in sleeps), f"Unexpected stream sleeps: {sleeps}")

        # Non-TTY fallback prints only the single latest chunk summary
        buf_nt = io.StringIO()
        with redirect_stdout(buf_nt):
            render_thinking_block(thought, Style(enabled=False), mode="stream", duration_sec=1.5, thought_index=8)
        nt_lines = [ln for ln in buf_nt.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(nt_lines), 1)
        self.assertIn("▸ thought #8", nt_lines[0])
        self.assertLessEqual(visible_len(nt_lines[0]), _chat_rule_width() + 20)

    def test_v246_downloads_move_copy_recycle_bin_prompt_and_nonblocking_stream(self) -> None:
        import io
        import time
        import unittest.mock
        from contextlib import redirect_stdout
        from dysfunc_cli.ai_agent import ThoughtStreamer, build_system_prompt
        from dysfunc_cli.ai_tools import execute_tool
        from dysfunc_cli.config import AIPermissions, DysFuncConfig

        fake_home = self.tmp / "home_v246"
        dl = fake_home / "Downloads"
        ws = self.tmp / "ws_v246"
        dst = self.tmp / "organized_v246"
        dl.mkdir(parents=True)
        ws.mkdir(parents=True)
        (dl / "song1.mp3").write_bytes(b"mp3-one")
        (dl / "song2.mp3").write_bytes(b"mp3-two")
        (dl / "notes.txt").write_text("hello downloads", encoding="utf-8")

        # 1. Batch glob move/copy using friendly "Downloads" shorthand + conflict="rename"
        cfg_write = DysFuncConfig(
            default_workspace=str(ws),
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )
        with unittest.mock.patch(
            "dysfunc_cli.ai_tools.get_real_user_info",
            return_value=("tester", fake_home, 1000),
        ):
            r_copy, _ = execute_tool(
                "move_or_copy",
                {"src": "Downloads/*.mp3", "dst": str(dst / "Music"), "mode": "copy", "conflict": "rename"},
                cfg_write,
            )
            self.assertTrue(r_copy["ok"], r_copy)
            self.assertEqual(r_copy["count"], 2)
            self.assertTrue((dst / "Music" / "song1.mp3").exists())
            self.assertTrue((dl / "song1.mp3").exists())  # copy keeps originals

            # Collision with conflict="rename" creates "song1 (1).mp3"
            r_copy2, _ = execute_tool(
                "move_or_copy",
                {"sources": ["Downloads/song1.mp3"], "dst": str(dst / "Music"), "mode": "copy", "conflict": "rename"},
                cfg_write,
            )
            self.assertTrue(r_copy2["ok"], r_copy2)
            self.assertTrue((dst / "Music" / "song1 (1).mp3").exists())

            # Move single file from Downloads shorthand
            r_mv, _ = execute_tool(
                "move_or_copy",
                {"src": "Downloads/notes.txt", "dst": str(dst / "Docs" / "notes.txt"), "mode": "move"},
                cfg_write,
            )
            self.assertTrue(r_mv["ok"], r_mv)
            self.assertFalse((dl / "notes.txt").exists())
            self.assertTrue((dst / "Docs" / "notes.txt").exists())

            # 2. view_recycle_bin is Admin-only (blocked when Admin=OFF)
            r_denied, _ = execute_tool("view_recycle_bin", {}, cfg_write)
            self.assertFalse(r_denied["ok"])
            self.assertIn("ADMIN", r_denied["error"])

            # Populate fake Linux desktop Recycle Bin (~/.local/share/Trash)
            trash_files = fake_home / ".local" / "share" / "Trash" / "files"
            trash_info = fake_home / ".local" / "share" / "Trash" / "info"
            trash_files.mkdir(parents=True)
            trash_info.mkdir(parents=True)
            (trash_files / "old report.pdf").write_bytes(b"pdfdata123")
            (trash_info / "old report.pdf.trashinfo").write_text(
                "[Trash Info]\nPath=/home/tester/Downloads/old%20report.pdf\nDeletionDate=2026-12-19T12:00:00\n",
                encoding="utf-8",
            )
            (trash_files / "clip.mp4").write_bytes(b"x" * 50)
            (trash_info / "clip.mp4.trashinfo").write_text(
                "[Trash Info]\nPath=/home/tester/Videos/clip.mp4\nDeletionDate=2026-12-18T09:30:00\n",
                encoding="utf-8",
            )

            cfg_admin = DysFuncConfig(
                default_workspace=str(ws),
                permissions=AIPermissions(open=True, read=True, write=True, admin=True),
            )
            old_xdg = os.environ.pop("XDG_DATA_HOME", None)
            try:
                r_bin, _ = execute_tool("view_recycle_bin", {"sort_by": "size_desc"}, cfg_admin)
            finally:
                if old_xdg is not None:
                    os.environ["XDG_DATA_HOME"] = old_xdg
            self.assertTrue(r_bin["ok"], r_bin)
            self.assertEqual(r_bin["desktop_trash_count"], 2)
            self.assertEqual(r_bin["items"][0]["name"], "clip.mp4")
            self.assertEqual(r_bin["items"][1]["original_path"], "/home/tester/Downloads/old report.pdf")

            # Filter query matches decoded original path
            old_xdg = os.environ.pop("XDG_DATA_HOME", None)
            try:
                r_filt, _ = execute_tool("view_recycle_bin", {"query": "old report"}, cfg_admin)
            finally:
                if old_xdg is not None:
                    os.environ["XDG_DATA_HOME"] = old_xdg
            self.assertEqual(r_filt["count"], 1)

        # 3. System prompt encourages natural human tone, excitement matching, proactive MEMORY/PREFERENCES, & new tools
        sp = build_system_prompt(cfg_admin, ws)
        self.assertIn("match their excitement", sp)
        self.assertIn("MEMORY.md", sp)
        self.assertIn("update_preferences", sp)
        self.assertIn("view_recycle_bin", sp)
        self.assertIn("Downloads", sp)

        # 4. Non-blocking ThoughtStreamer returns immediately & releases without holding replies hostage
        class _FakeTTY(io.StringIO):
            def isatty(self) -> bool:
                return True

        fake_out = _FakeTTY()
        long_thought = " ".join(f"checking_step_{i}_carefully" for i in range(40))
        with unittest.mock.patch("sys.stdout", fake_out):
            streamer = ThoughtStreamer(Style(enabled=False))
            t0 = time.monotonic()
            streamer.start(long_thought, mode="stream", duration_sec=3.2, thought_index=1)
            start_elapsed = time.monotonic() - t0
            self.assertLess(start_elapsed, 0.25, f"ThoughtStreamer blocked start: {start_elapsed:.3f}s")
            # Release immediately — must NOT wait for all chunks to finish sleeping!
            t1 = time.monotonic()
            streamer.release_and_summarize()
            release_elapsed = time.monotonic() - t1
            self.assertLess(release_elapsed, 0.30, f"ThoughtStreamer held reply hostage: {release_elapsed:.3f}s")
        self.assertIn("▸ thought #1", fake_out.getvalue())


    def test_v346_full_release(self) -> None:
        import io
        import json
        import os
        import pty
        import select
        import sys
        import time
        import unittest.mock
        import urllib.error
        from contextlib import redirect_stdout
        from pathlib import Path

        from dysfunc_cli import __app_name__, __author__, __cli_name__, __version__
        from dysfunc_cli.ai_agent import (
            _compact_history,
            _render_error_card,
            _render_search_card,
            build_system_prompt,
        )
        from dysfunc_cli.ai_providers import (
            ProviderError,
            _classify_http_error,
            _classify_network_error,
            fetch_models,
            format_error_diagnosis,
        )
        from dysfunc_cli.ai_tools import execute_tool
        from dysfunc_cli.ascii_art import render_welcome
        from dysfunc_cli.config import AIPermissions, DysFuncConfig
        from dysfunc_cli.markdown_render import display_width, wrap_ansi_line
        from dysfunc_cli.platform_check import is_protected_path
        from dysfunc_cli.virtual_shell import VirtualJobManager, detect_password_prompt
        from dysfunc_cli.web_search import inspect_site, provider_has_native_search, tavily_search

        # 1. Version, brand, CLI command name, CHANGELOG.md & install.ps1
        self.assertEqual(__version__, "4.0.3")
        self.assertEqual(__app_name__, "DysFunction")
        self.assertEqual(__cli_name__, "dysfunc")
        self.assertEqual(__author__, "SimplStudios")
        root_pkg = Path(__file__).resolve().parent.parent
        self.assertTrue((root_pkg / "CHANGELOG.md").exists())
        self.assertTrue((root_pkg / "install.ps1").exists())

        # 2. Cross-platform protected path guards (Linux, macOS, Windows)
        self.assertTrue(is_protected_path("/etc/passwd"))
        self.assertTrue(is_protected_path("/System/Library"))
        self.assertTrue(is_protected_path(r"C:\Windows\System32"))
        self.assertTrue(is_protected_path("C:\\"))
        self.assertFalse(is_protected_path(str(self.tmp / "Downloads")))

        # 3. Two-line double-bordered startup box
        banner = render_welcome(Style(enabled=False))
        self.assertIn("╔", banner)
        self.assertIn("╚", banner)
        self.assertIn("Welcome to DysFunction", banner)
        self.assertIn("by SimplStudios", banner)
        self.assertIn("Organize your digital life", banner)
        import re as _re
        self.assertIsNone(_re.search(r"\bdysfunc\b", banner, _re.I))

        # 4. Emoji/Unicode display width & word-safe wrapping (never chops mid-word!)
        self.assertEqual(display_width("a🚀b"), 4)
        sample = "Super cool organized folder 🚀 with extra supercalifragilistic words ready"
        wrapped = wrap_ansi_line(sample, 34)
        self.assertTrue(all(display_width(ln) <= 34 for ln in wrapped), wrapped)
        # Ensure normal words aren't broken awkwardly across lines
        joined_words = " ".join(ln.strip() for ln in wrapped)
        self.assertIn("Super cool organized folder", joined_words)
        self.assertIn("ready", joined_words)

        # 5. Tavily search_tool + native search deferral + HTML fallback inspect_site
        self.assertTrue(provider_has_native_search("openrouter", "openai/gpt-4o:online"))
        self.assertTrue(provider_has_native_search("openrouter", "perplexity/sonar-pro"))
        self.assertFalse(provider_has_native_search("groq", "llama-3.3-70b-versatile"))
        self.assertFalse(provider_has_native_search("cohere", "command-a-03-2025"))

        # Missing Tavily key gives a clear error
        missing_res = tavily_search(api_key="", query="python news")
        self.assertFalse(missing_res["ok"])
        self.assertIn("Tavily", missing_res["error"])

        # Mocked Tavily search organizes results cleanly
        def fake_tavily_post(url: str, headers: dict, payload: dict, timeout: float = 20.0) -> dict:
            self.assertIn("tavily.com/search", url)
            return {
                "answer": "DysFunction is a free file organizer by SimplStudios.",
                "results": [
                    {
                        "title": "SimplStudios DysFunc",
                        "url": "https://github.com/SimplStudios/DysFunc",
                        "content": "Organize your digital life across Linux, macOS, and Windows.",
                        "score": 0.99,
                    }
                ],
            }

        sr = tavily_search(api_key="tvly-test", query="dysfunction simplstudios", http_post=fake_tavily_post)
        self.assertTrue(sr["ok"])
        self.assertEqual(sr["results"][0]["domain"], "github.com")
        buf_s = io.StringIO()
        with redirect_stdout(buf_s):
            _render_search_card(sr, Style(enabled=False))
        self.assertIn("WEB SEARCH · 1 result(s)", buf_s.getvalue())
        self.assertIn("github.com", buf_s.getvalue())

        # inspect_site pure-stdlib HTML fallback
        def fake_get(url: str, headers: dict, timeout: float = 15.0) -> tuple[str, str]:
            return "<html><head><title>Hello Site</title></head><body><h1>Docs</h1><p>Clean readable content.</p></body></html>", "text/html"

        ir = inspect_site("https://example.com/docs", tavily_api_key="", http_get_raw=fake_get)
        self.assertTrue(ir["ok"])
        self.assertEqual(ir["title"], "Hello Site")
        self.assertIn("Clean readable content.", ir["content"])

        # System prompt omits search_tool when native search is present
        cfg_or = DysFuncConfig(provider="openrouter", models={"openrouter": "perplexity/sonar-pro"})
        sp_native = build_system_prompt(cfg_or, self.tmp)
        self.assertIn("built-in search natively", sp_native)

        # 6. Differentiated API error codes & diagnostic card
        for code, expected_cat in [
            (401, "invalid_api_key"),
            (402, "quota_exhausted"),
            (403, "forbidden"),
            (404, "not_found"),
            (413, "context_too_large"),
            (429, "rate_limited"),
            (503, "server_outage"),
        ]:
            err = _classify_http_error(code, '{"error":{"message":"test"}}', "err")
            self.assertEqual(err.category, expected_cat, f"HTTP {code} got {err.category}")
            title, cause, suggestion = format_error_diagnosis(err)
            self.assertTrue(title and cause and suggestion)

        net_err = _classify_network_error(urllib.error.URLError(OSError(-2, "Name or service not known")))
        self.assertEqual(net_err.category, "no_internet")
        buf_err = io.StringIO()
        with redirect_stdout(buf_err):
            _render_error_card(net_err, Style(enabled=False))
        self.assertIn("ERROR ·", buf_err.getvalue())
        self.assertIn("What happened:", buf_err.getvalue())
        self.assertIn("What to do:", buf_err.getvalue())

        # 7. Live model recency sorting (newer models at top; OpenRouter: newest free first, then newest paid)
        def fake_models_get(url: str, headers: dict, timeout: float = 10.0) -> dict:
            if "openrouter" in url:
                return {
                    "data": [
                        {"id": "old/paid-2024", "created": 1700000000, "pricing": {"prompt": "0.001", "completion": "0.002"}},
                        {"id": "new/paid-2026", "created": 1765000000, "pricing": {"prompt": "0.001", "completion": "0.002"}},
                        {"id": "old/free-2024:free", "created": 1700000000, "pricing": {"prompt": "0", "completion": "0"}},
                        {"id": "new/free-2026:free", "created": 1766000000, "pricing": {"prompt": "0", "completion": "0"}},
                    ]
                }
            return {
                "data": [
                    {"id": "llama-3.1-8b-instant", "created": 1710000000},
                    {"id": "llama-3.3-70b-versatile", "created": 1760000000},
                ]
            }

        or_models = fetch_models("openrouter", http_get=fake_models_get)
        or_ids = [m[0] for m in or_models]
        self.assertEqual(or_ids, ["new/free-2026:free", "old/free-2024:free", "new/paid-2026", "old/paid-2024"])

        groq_models = fetch_models("groq", api_key="gsk-test", http_get=fake_models_get)
        self.assertEqual(groq_models[0][0], "llama-3.3-70b-versatile")

        # 8. Silent token compaction trims old oversized tool results while keeping recent intact
        old_big = "X" * 2000
        recent_big = "Y" * 2000
        oai_hist = [{"role": "system", "content": "sys"}]
        oai_hist.append({"role": "tool", "tool_call_id": "1", "content": old_big})
        for i in range(9):
            oai_hist.append({"role": "user", "content": f"msg {i}"})
        oai_hist.append({"role": "tool", "tool_call_id": "2", "content": recent_big})
        _compact_history([], [], oai_hist, keep_recent=8, max_old_chars=200)
        self.assertIn("[older output trimmed", oai_hist[1]["content"])
        self.assertEqual(oai_hist[-1]["content"], recent_big)

        # 9. Virtual computer background job lifecycle (no false timeout!) + stop_command_job
        cfg_admin = DysFuncConfig(
            default_workspace=str(self.tmp),
            permissions=AIPermissions(open=True, read=True, write=True, admin=True),
        )
        r_bg, _ = execute_tool(
            "run_shell_command",
            {"command": f"{sys.executable} -c \"import time; print('started', flush=True); time.sleep(1.5); print('done_bg', flush=True)\"", "watch_timeout": 0.4},
            cfg_admin,
        )
        self.assertTrue(r_bg["ok"], r_bg)
        self.assertTrue(r_bg.get("background"), r_bg)
        jid = r_bg["job_id"]
        r_wait, _ = execute_tool("wait_for_command", {"job_id": jid, "timeout": 10}, cfg_admin)
        self.assertTrue(r_wait["ok"], r_wait)
        self.assertEqual(r_wait["status"], "completed")
        self.assertIn("done_bg", r_wait["stdout"])

        # Stop a long-running background job cleanly
        r_long, _ = execute_tool(
            "run_shell_command",
            {"command": f"{sys.executable} -c \"import time; time.sleep(30)\"", "watch_timeout": 0.3},
            cfg_admin,
        )
        self.assertTrue(r_long.get("background"))
        r_stop, _ = execute_tool("stop_command_job", {"job_id": r_long["job_id"]}, cfg_admin)
        self.assertTrue(r_stop["ok"])

        # 10. Seamless POSIX PTY sudo password prompt detection & redaction
        self.assertTrue(detect_password_prompt("[sudo] password for alex:"))
        self.assertTrue(detect_password_prompt("Password:"))
        self.assertFalse(detect_password_prompt("Downloading packages..."))
        secret = "s3cr3t-pass-987"
        fake_sudo_cmd = (
            f"{sys.executable} -c \""
            "import sys; sys.stdout.write('[sudo] password for tester: '); sys.stdout.flush(); "
            "pw = sys.stdin.readline().strip(); "
            f"print('AUTH_OK' if pw == '{secret}' else 'AUTH_FAIL', flush=True)\""
        )
        vm = VirtualJobManager()
        r_pw = vm.start_command(
            fake_sudo_cmd,
            cwd=self.tmp,
            env=dict(os.environ),
            watch_timeout=5.0,
            password_prompt_fn=lambda _p: secret,
        )
        self.assertTrue(r_pw["ok"], r_pw)
        self.assertIn("AUTH_OK", r_pw["stdout"])
        self.assertNotIn(secret, r_pw["stdout"])
        self.assertEqual(r_pw["sudo_prompts_handled"], 1)

    def test_v357_go_command_engine_os_optimizations_and_privacy(self) -> None:
        import io
        from contextlib import redirect_stdout

        from dysfunc_cli import __version__
        from dysfunc_cli.ascii_art import Style, render_info_box, render_step_progress
        from dysfunc_cli.cli import main
        from dysfunc_cli.commands import SUBCOMMANDS
        from dysfunc_cli.config import load_config, save_config
        from dysfunc_cli.drives import _MACOS_SKIP_VOLUMES
        from dysfunc_cli.go_runner import (
            BUILTIN_GO_ALIASES,
            execute_go_plan,
            handle_go_management,
            merged_go_aliases,
            parse_go_tokens,
        )
        from dysfunc_cli.platform_check import backup_tool_note, get_os_profile
        from dysfunc_cli.utils import sanitize_filename

        # 1. Version bump, removed sweep/ytdlp/dl commands, docs & trust notice
        self.assertEqual(__version__, "4.0.3")
        self.assertIn("go", SUBCOMMANDS)
        self.assertNotIn("sweep", SUBCOMMANDS)
        self.assertNotIn("ytdlp", SUBCOMMANDS)
        self.assertNotIn("dl", SUBCOMMANDS)

        root_pkg = Path(__file__).resolve().parent.parent
        privacy_txt = (root_pkg / "PRIVACY_AND_DISCLAIMER.md").read_text(encoding="utf-8").lower()
        for phrase in ("no malware", "simplstudios", "no control", "timeshift", "time machine", "file history"):
            self.assertIn(phrase, privacy_txt)
        readme_txt = (root_pkg / "README.md").read_text(encoding="utf-8").lower()
        for phrase in ("no malware", "simplstudios", "source code", "outside simplstudios", "dysfunc go"):
            self.assertIn(phrase, readme_txt)
        self.assertIn("3.5.7", (root_pkg / "CHANGELOG.md").read_text(encoding="utf-8"))

        # 2. OS optimizations (Linux/macOS/Windows profiles, Windows reserved names, macOS skip volumes)
        prof = get_os_profile()
        self.assertIn(prof["os"], ("linux", "macos", "windows"))
        self.assertIn("Timeshift", backup_tool_note("linux"))
        self.assertIn("Time Machine", backup_tool_note("macos"))
        self.assertIn("File History", backup_tool_note("windows"))
        self.assertEqual(sanitize_filename("CON.txt"), "CON_file.txt")
        self.assertEqual(sanitize_filename("nul"), "nul_file")
        self.assertIn("Preboot", _MACOS_SKIP_VOLUMES)
        self.assertIn("Recovery", _MACOS_SKIP_VOLUMES)

        # 3. Manual Mode box UI helpers
        st = Style(enabled=False)
        self.assertIn("STEP 2 OF 4", render_step_progress(st, 2, 4, "PREVIEW", "Checking files"))
        self.assertIn("Folder Dashboard", render_info_box(st, "Folder Dashboard", [("Items", "12")]))

        # 4. Flexible `dysfunc go` parser (exact user style: `delete <file> d-files x`)
        go_dir = self.tmp / "go_box"
        go_dir.mkdir(parents=True, exist_ok=True)
        (go_dir / "old_note.txt").write_text("remove me specifically", encoding="utf-8")
        (go_dir / "same.txt").write_text("identical bytes", encoding="utf-8")
        (go_dir / "same copy.txt").write_text("identical bytes", encoding="utf-8")
        (go_dir / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
        (go_dir / "bad:name*.txt").write_text("clean me", encoding="utf-8")
        (go_dir / "temp.tmp").write_text("glob target", encoding="utf-8")
        (go_dir / "empty_folder").mkdir()

        plan = parse_go_tokens(
            ["delete", "old_note.txt", "*.tmp", "d-files", "j-files", "hash", "sort", "type", "clean", "e-dirs", "report", "x"],
            default_target=go_dir,
        )
        self.assertTrue(plan.auto_yes)
        self.assertTrue(plan.do_delete)
        self.assertTrue(plan.del_dupes and plan.del_junk and plan.hash_dupes)
        self.assertEqual(plan.del_patterns, ["old_note.txt", "*.tmp"])
        self.assertEqual(plan.sort_mode, "type")
        self.assertTrue(plan.do_clean_names and plan.do_prune_dirs and plan.do_report)

        buf_run = io.StringIO()
        with redirect_stdout(buf_run):
            ok, stats = execute_go_plan(plan, style=st)
        self.assertTrue(ok, stats)
        self.assertFalse((go_dir / "old_note.txt").exists())
        self.assertFalse((go_dir / "temp.tmp").exists())
        self.assertFalse((go_dir / "empty_folder").exists())
        self.assertGreaterEqual(int(stats["deleted"]), 3)
        self.assertGreaterEqual(int(stats["organized"]), 1)
        self.assertTrue((go_dir / ".dysfunc-undo.json").exists())
        self.assertTrue((go_dir / "dysfunc-data" / "dysfunc-report.txt").exists())

        # 5. Built-in + user-customizable `go` shortcuts (save / aliases / expand / drop)
        old_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(self.tmp / "cfg_go")
        try:
            self.assertIn("tidy", BUILTIN_GO_ALIASES)
            buf_m = io.StringIO()
            with redirect_stdout(buf_m):
                rc_save = handle_go_management(["save", "quickclean", "delete j-files d-files clean"], st)
            self.assertEqual(rc_save, 0)
            cfg = load_config()
            self.assertIn("quickclean", cfg.go_aliases)

            expanded = parse_go_tokens(["quickclean", "x"], default_target=go_dir, aliases=merged_go_aliases(cfg))
            self.assertTrue(expanded.del_junk and expanded.del_dupes and expanded.do_clean_names and expanded.auto_yes)

            # Cycle guard: self-referential shortcut does not hang
            cfg.go_aliases["loop"] = "loop x"
            save_config(cfg)
            loop_plan = parse_go_tokens(["loop"], default_target=go_dir, aliases=merged_go_aliases(cfg))
            self.assertTrue(loop_plan.auto_yes)

            with redirect_stdout(io.StringIO()):
                self.assertEqual(handle_go_management(["aliases"], st), 0)
                self.assertEqual(handle_go_management(["drop", "quickclean"], st), 0)
            self.assertNotIn("quickclean", load_config().go_aliases)
        finally:
            if old_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_env

        # 6. Preview mode (`p`) never mutates files
        prev_dir = self.tmp / "go_preview"
        prev_dir.mkdir(parents=True, exist_ok=True)
        (prev_dir / "keep.txt").write_text("stay here", encoding="utf-8")
        p_plan = parse_go_tokens(["delete", "keep.txt", "p"], default_target=prev_dir)
        self.assertTrue(p_plan.dry_run)
        with redirect_stdout(io.StringIO()):
            ok_p, _ = execute_go_plan(p_plan, style=st)
        self.assertTrue(ok_p)
        self.assertTrue((prev_dir / "keep.txt").exists())

        # 7. CLI `dysfunc go help` & `dysfunc help go` dispatch cleanly
        for args in (["--no-color", "go", "help"], ["--no-color", "help", "go"]):
            buf_h = io.StringIO()
            with redirect_stdout(buf_h):
                rc = main(args)
            self.assertEqual(rc, 0, f"{args} exited {rc}")
            self.assertIn("d-files", buf_h.getvalue())

    def test_v358_ai_blocks_disclaimers_reads_changelog_and_project_files(self) -> None:
        from dysfunc_cli import __version__
        from dysfunc_cli.ai_agent import build_system_prompt
        from dysfunc_cli.ai_tools import execute_tool
        from dysfunc_cli.config import AIPermissions, DysFuncConfig
        from dysfunc_cli.memory import format_memory_context

        self.assertEqual(__version__, "4.0.3")
        cfg = DysFuncConfig(
            default_workspace=str(self.tmp),
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )

        # 1. read_docs lists allowed docs (incl. changelog & readme) and NEVER lists disclaimers
        r_list, _ = execute_tool("read_docs", {"doc": "list"}, cfg)
        self.assertTrue(r_list["ok"], r_list)
        ids = {d["id"] for d in r_list["docs"]}
        self.assertEqual(ids, {"tutorial", "changelog", "readme", "ai_guide", "custom_providers"})
        self.assertEqual(r_list.get("label"), "project files")

        # 2. AI can read changelog & tutorial
        r_cl, _ = execute_tool("read_docs", {"doc": "changelog", "max_lines": 40}, cfg)
        self.assertTrue(r_cl["ok"], r_cl)
        self.assertIn("v4.0.3", r_cl["content"])

        r_tut, _ = execute_tool("read_docs", {"doc": "tutorial", "max_lines": 20}, cfg)
        self.assertTrue(r_tut["ok"], r_tut)
        self.assertIn("4.0.3", r_tut["content"])

        # 3. AI reading README gets disclaimer/trust footer stripped
        r_rm, _ = execute_tool("read_docs", {"doc": "readme", "max_lines": 200}, cfg)
        self.assertTrue(r_rm["ok"], r_rm)
        self.assertNotIn("Trust, Safety & Open-Source Notice", r_rm["content"])
        self.assertNotIn("PRIVACY_AND_DISCLAIMER.md", r_rm["content"])

        # 4. read_docs explicitly blocks disclaimer / privacy names
        for bad_doc in ("privacy", "disclaimer", "privacy_and_disclaimer", "tos", "legal"):
            rb, _ = execute_tool("read_docs", {"doc": bad_doc}, cfg)
            self.assertFalse(rb["ok"], f"{bad_doc} should be blocked")

        # 5. read_file & search_text block disclaimer/privacy files
        disc_file = self.tmp / "PRIVACY_AND_DISCLAIMER.md"
        disc_file.write_text("SECRET_LEGAL_SENTINEL no liability disclaimer", encoding="utf-8")
        normal_file = self.tmp / "notes.md"
        normal_file.write_text("SECRET_LEGAL_SENTINEL normal user note", encoding="utf-8")

        rf, _ = execute_tool("read_file", {"path": str(disc_file)}, cfg)
        self.assertFalse(rf["ok"], rf)
        self.assertIn("excluded from AI context", rf["error"])

        rs, _ = execute_tool("search_text", {"path": str(self.tmp), "query": "SECRET_LEGAL_SENTINEL"}, cfg)
        self.assertTrue(rs["ok"], rs)
        hit_paths = [h["path"] for h in rs["hits"]]
        self.assertTrue(any(p.endswith("notes.md") for p in hit_paths))
        self.assertFalse(any("PRIVACY_AND_DISCLAIMER.md" in p for p in hit_paths))

        # 6. System prompt & memory context use "project files" and omit disclaimer/Timeshift boilerplate
        sp = build_system_prompt(cfg, self.tmp)
        self.assertIn("project files", sp.lower())
        self.assertIn("changelog", sp)
        self.assertNotIn("PRIVACY_AND_DISCLAIMER", sp)
        self.assertNotIn("Timeshift", sp)
        self.assertNotIn("Time Machine", sp)
        self.assertNotIn("File History", sp)

        old_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(self.tmp / "cfg_proj")
        try:
            mem_ctx = format_memory_context(self.tmp)
            self.assertIn("PROJECT FILE — PREFERENCES.md", mem_ctx)
            self.assertIn("PROJECT FILE — MEMORY.md", mem_ctx)
        finally:
            if old_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_env

    def test_v359_auto_update_exit_clean_banner_and_imports(self) -> None:
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from dysfunc_cli.ascii_art import Style, render_welcome
        from dysfunc_cli.config import DysFuncConfig
        from dysfunc_cli.updater import UpdateCheckResult, maybe_auto_update_on_start

        # 1. Auto-update returns True so cli.py exits instead of importing stale/new mixed modules
        cfg = DysFuncConfig(check_updates=True, auto_update=True)
        old_flag = os.environ.pop("DYSFUNC_NO_UPDATE_CHECK", None)
        try:
            with patch(
                "dysfunc_cli.updater.check_for_update",
                return_value=UpdateCheckResult(checked=True, current_version="3.5.9", latest_version="3.6.9", update_available=True),
            ), patch(
                "dysfunc_cli.updater.perform_update",
                return_value=(True, "Updated cleanly! Re-run `dysfunc` to use the latest version."),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    updated = maybe_auto_update_on_start(cfg, Style(enabled=False))
                self.assertTrue(updated)
                self.assertIn("Updated cleanly", buf.getvalue())
        finally:
            if old_flag is not None:
                os.environ["DYSFUNC_NO_UPDATE_CHECK"] = old_flag

        # 2. Banner contains DysFunction + exact caption, never redundant 'dysfunc'
        banner = render_welcome(Style(enabled=False))
        self.assertIn("Welcome to DysFunction", banner)
        self.assertIn("Organize your digital life", banner)
        import re as _re
        self.assertIsNone(_re.search(r"\bdysfunc\b", banner, _re.I))

        # 3. Installers do NOT say 'Have a wonderful day!' on install
        root_pkg = Path(__file__).resolve().parent.parent
        self.assertNotIn("wonderful day", (root_pkg / "install.sh").read_text(encoding="utf-8").lower())
        self.assertNotIn("wonderful day", (root_pkg / "install.ps1").read_text(encoding="utf-8").lower())

    def test_v369_cloudflare_workers_ai_and_end_convo(self) -> None:
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from dysfunc_cli import __version__
        from dysfunc_cli.ai_agent import run_ai_session
        from dysfunc_cli.ai_providers import (
            ProviderError,
            call_cloudflare,
            fetch_models,
            format_error_diagnosis,
        )
        from dysfunc_cli.ascii_art import Style
        from dysfunc_cli.config import (
            BUILTIN_PROVIDERS,
            DEFAULT_PROVIDER_ORDER,
            DysFuncConfig,
            load_config,
            save_config,
        )

        # 1. Version & registry check
        self.assertEqual(__version__, "4.0.3")
        self.assertIn("cloudflare", BUILTIN_PROVIDERS)
        self.assertIn("cloudflare", DEFAULT_PROVIDER_ORDER)
        self.assertEqual(BUILTIN_PROVIDERS["cloudflare"]["env_key"], "CLOUDFLARE_API_TOKEN")
        self.assertEqual(BUILTIN_PROVIDERS["cloudflare"]["dialect"], "openai")

        # 2. auto_save_active_key persists Cloudflare multi-token rotation, Account ID, Gateway ID, AND Tavily key
        old_env = {
            k: os.environ.get(k)
            for k in ("DYSFUNC_CONFIG_DIR", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_GATEWAY_ID", "TAVILY_API_KEY")
        }
        os.environ["DYSFUNC_CONFIG_DIR"] = str(self.tmp / "cfg_cf")
        os.environ["CLOUDFLARE_API_TOKEN"] = "cf_tok_1, cf_tok_2"
        os.environ["CLOUDFLARE_ACCOUNT_ID"] = "acct_123456"
        os.environ["CLOUDFLARE_GATEWAY_ID"] = "my-gw"
        os.environ["TAVILY_API_KEY"] = "tvly_saved_key"
        try:
            cfg = DysFuncConfig(provider="cloudflare")
            self.assertTrue(cfg.auto_save_active_key())
            reloaded = load_config()
            self.assertEqual(reloaded.keys_for("cloudflare"), ["cf_tok_1", "cf_tok_2"])
            self.assertEqual(reloaded.active_cloudflare_account_id(), "acct_123456")
            self.assertEqual(reloaded.active_cloudflare_gateway_id(), "my-gw")
            self.assertEqual(reloaded.active_tavily_key(), "tvly_saved_key")

            # Rotate token works cleanly
            rot = reloaded.rotate_api_key("cloudflare")
            self.assertIsNotNone(rot)
            self.assertEqual(rot[0], "cf_tok_2")
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        # 3. Missing Account ID gives crisp friendly diagnosis
        with self.assertRaises(ProviderError) as cm_m:
            fetch_models("cloudflare", api_key="cf_tok_1", account_id="")
        self.assertEqual(cm_m.exception.category, "missing_account_id")
        title, cause, sug = format_error_diagnosis(cm_m.exception)
        self.assertIn("ACCOUNT ID", title)
        self.assertIn("Account ID", cause)
        self.assertIn("/cloudflare", sug)

        # 4. Live model fetching parses Cloudflare result list, attaches headers & sorts newer models first
        seen_get: dict[str, object] = {}

        def fake_get(url: str, headers: dict[str, str], timeout: float) -> dict[str, object]:
            seen_get["url"] = url
            seen_get["headers"] = dict(headers)
            return {
                "success": True,
                "result": [
                    {
                        "name": "@cf/meta/llama-3.1-8b-instruct",
                        "description": "Fast Llama 3.1 model",
                        "properties": [{"property_id": "context_window", "value": "131072"}],
                    },
                    {
                        "name": "@cf/google/gemma-4-26b-a4b-it",
                        "description": "Gemma 4 instruction model",
                        "properties": [
                            {"property_id": "context_window", "value": "262144"},
                            {"property_id": "function_calling", "value": "true"},
                        ],
                    },
                ],
            }

        models = fetch_models(
            "cloudflare",
            api_key="cf_tok_1",
            account_id="acct 99",
            gateway_id="gw-prod",
            http_get=fake_get,
        )
        self.assertIn("/accounts/acct%2099/ai/models/search?task=Text%20Generation&per_page=100", str(seen_get["url"]))
        self.assertEqual(seen_get["headers"]["Authorization"], "Bearer cf_tok_1")
        self.assertEqual(seen_get["headers"]["cf-aig-gateway-id"], "gw-prod")
        self.assertEqual(models[0][0], "@cf/google/gemma-4-26b-a4b-it")
        self.assertIn("tools", models[0][1])
        self.assertIn("262k ctx", models[0][1])
        self.assertEqual(models[1][0], "@cf/meta/llama-3.1-8b-instruct")

        # Unsuccessful Cloudflare JSON raises ProviderError
        with self.assertRaises(ProviderError):
            fetch_models(
                "cloudflare",
                api_key="cf_tok_1",
                account_id="acct_1",
                http_get=lambda u, h, t: {"success": False, "errors": [{"message": "Invalid token"}]},
            )

        # 5. call_cloudflare hits OpenAI-compat endpoint, toggles cf-aig-gateway-id properly & checks Account ID
        with self.assertRaises(ProviderError) as cm_c:
            call_cloudflare("cf_tok_1", "@cf/meta/llama-3.1-8b-instruct", [{"role": "user", "content": "hi"}], account_id="")
        self.assertEqual(cm_c.exception.category, "missing_account_id")

        seen_posts: list[tuple[str, dict[str, str], dict[str, object]]] = []

        def fake_post(url: str, headers: dict[str, str], payload: dict[str, object], timeout: float) -> dict[str, object]:
            seen_posts.append((url, dict(headers), dict(payload)))
            return {"choices": [{"message": {"content": "hello from workers ai"}}]}

        r1 = call_cloudflare(
            "cf_tok_1",
            "@cf/meta/llama-3.1-8b-instruct",
            [{"role": "user", "content": "yo"}],
            account_id="acct_abc",
            gateway_id="edge-gw",
            http_post=fake_post,
        )
        self.assertEqual(r1.text, "hello from workers ai")
        self.assertEqual(seen_posts[0][0], "https://api.cloudflare.com/client/v4/accounts/acct_abc/ai/v1/chat/completions")
        self.assertEqual(seen_posts[0][1]["Authorization"], "Bearer cf_tok_1")
        self.assertEqual(seen_posts[0][1]["cf-aig-gateway-id"], "edge-gw")

        call_cloudflare(
            "cf_tok_1",
            "@cf/google/gemma-4-26b-a4b-it",
            [{"role": "user", "content": "yo"}],
            account_id="acct_abc",
            gateway_id="",
            http_post=fake_post,
        )
        self.assertNotIn("cf-aig-gateway-id", seen_posts[1][1])

        # 6. /end_convo and /end immediately exit AI chat session without confirmation or AI turn
        old_cfg_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(self.tmp / "cfg_end")
        try:
            cf_cfg = DysFuncConfig(
                provider="cloudflare",
                api_keys={"cloudflare": ["cf_tok_1"]},
                models={"cloudflare": "@cf/google/gemma-4-26b-a4b-it"},
                cloudflare_account_id="acct_abc",
            )
            save_config(cf_cfg)
            for slash_cmd in ("/end_convo", "/end"):
                buf = io.StringIO()
                with patch("builtins.input", return_value=slash_cmd), patch(
                    "dysfunc_cli.ai_agent.confirm", side_effect=AssertionError("should not prompt for confirmation")
                ), patch(
                    "dysfunc_cli.ai_agent.run_ai_turn", side_effect=AssertionError("should not call AI")
                ), redirect_stdout(buf):
                    rc = run_ai_session(Style(enabled=False), target_path=self.tmp)
                self.assertEqual(rc, 0)
                self.assertIn("Have a wonderful day!", buf.getvalue())
        finally:
            if old_cfg_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_cfg_env

    def test_ram_efficiency_api_links_and_end_convo_stops_jobs(self) -> None:
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from dysfunc_cli.ai_agent import run_ai_session
        from dysfunc_cli.ascii_art import Style
        from dysfunc_cli.config import (
            BUILTIN_PROVIDERS,
            DEFAULT_PROVIDER_ORDER,
            DysFuncConfig,
            save_config,
        )
        from dysfunc_cli.memory import read_doc, update_doc
        from dysfunc_cli.virtual_shell import (
            GLOBAL_JOB_MANAGER,
            _COMPACT_STDOUT_BYTES,
            _MAX_STDOUT_BYTES,
            VirtualJobManager,
            shape_output,
        )

        # 1. All built-in providers expose clickable https:// API key links
        for pid in DEFAULT_PROVIDER_ORDER:
            hint = str(BUILTIN_PROVIDERS[pid].get("key_hint", ""))
            self.assertTrue(hint.startswith("https://"), f"{pid} missing https:// key_hint: {hint}")

        # 2. README documents where to get API keys for every provider + Tavily
        root_pkg = Path(__file__).resolve().parent.parent
        readme_txt = (root_pkg / "README.md").read_text(encoding="utf-8")
        for url in (
            "https://dashboard.cohere.com/api-keys",
            "https://aistudio.google.com/apikey",
            "https://console.groq.com/keys",
            "https://openrouter.ai/keys",
            "https://dash.cloudflare.com/?to=/:account/ai/workers-ai",
            "https://app.tavily.com",
        ):
            self.assertIn(url, readme_txt)

        # 3. Silent mtime+size doc cache keeps PREFERENCES.md / MEMORY.md live while avoiding re-reads
        doc_p = self.tmp / "TEST_PREFS.md"
        update_doc(doc_p, "rule one", mode="replace")
        self.assertEqual(read_doc(doc_p), "rule one")
        update_doc(doc_p, "- rule two", mode="append")
        self.assertIn("rule two", read_doc(doc_p))

        # 4. RAM-efficient deque job runner: streams full output to save_to_file while bounding RAM & compacting on finish
        mgr = VirtualJobManager()
        log_file = self.tmp / "big_stream.log"
        cmd = "python3 -c \"print('A' * 900 + '\\n', end=''); [print(f'line_{i:04d} ' + 'x'*400) for i in range(1800)]\""
        res = mgr.start_command(
            cmd,
            self.tmp,
            os.environ.copy(),
            watch_timeout=15.0,
            tail_lines=5,
            save_to_file=log_file,
            allow_interactive_sudo=False,
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(log_file.exists())
        saved_size = log_file.stat().st_size
        self.assertGreater(saved_size, _MAX_STDOUT_BYTES)
        job = mgr.get(res["job_id"])
        self.assertIsNotNone(job)
        self.assertLessEqual(job._stdout_bytes, _COMPACT_STDOUT_BYTES + 2000)
        self.assertTrue(res["stdout_truncated"])
        self.assertIn("line_1799", res["stdout"])
        self.assertGreaterEqual(res["total_stdout_lines"], 1800)

        # Fast tail-only shape_output path
        shaped, total_ln, trunc = shape_output("\n".join(f"L{i}" for i in range(100)), tail_lines=3)
        self.assertEqual(shaped, "L97\nL98\nL99")
        self.assertEqual(total_ln, 100)
        self.assertTrue(trunc)

        # 5. /end_convo warns and terminates real running background processes (and cancels cleanly if user says no)
        old_cfg_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(self.tmp / "cfg_end_jobs")
        try:
            cfg = DysFuncConfig(
                provider="cloudflare",
                api_keys={"cloudflare": ["cf_tok_1"]},
                models={"cloudflare": "@cf/google/gemma-4-26b-a4b-it"},
                cloudflare_account_id="acct_abc",
            )
            save_config(cfg)
            bg = GLOBAL_JOB_MANAGER.start_command(
                "python3 -c \"import time; time.sleep(30)\"",
                self.tmp,
                os.environ.copy(),
                background=True,
                allow_interactive_sudo=False,
            )
            self.assertEqual(bg["status"], "running")
            self.assertTrue(GLOBAL_JOB_MANAGER.active_jobs())

            # First try /end_convo and cancel -> job must stay alive; then confirm -> job must be stopped
            inputs = iter(["/end_convo", "/end_convo"])
            confirms = iter([False, True])
            buf = io.StringIO()
            with patch("builtins.input", side_effect=lambda *a, **k: next(inputs)), patch(
                "dysfunc_cli.ai_agent.confirm", side_effect=lambda *a, **k: next(confirms)
            ), redirect_stdout(buf):
                rc = run_ai_session(Style(enabled=False), target_path=self.tmp)
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("will also stop", out)
            self.assertIn("Stopped 1 running command process(es).", out)
            self.assertIn("Have a wonderful day!", out)
            self.assertEqual(GLOBAL_JOB_MANAGER.active_jobs(), [])
            stopped_job = GLOBAL_JOB_MANAGER.get(bg["job_id"])
            self.assertIsNotNone(stopped_job)
            self.assertEqual(stopped_job.status, "stopped")
        finally:
            GLOBAL_JOB_MANAGER.terminate_all(timeout=1.0)
            if old_cfg_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_cfg_env

    def test_cloudflare_token_detection_and_first_turn_memory_prefs(self) -> None:
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from dysfunc_cli.ai_agent import (
            _configure_cloudflare_interactive,
            build_system_prompt,
            run_ai_turn,
            select_model_interactive,
        )
        from dysfunc_cli.ai_providers import _classify_http_error, format_error_diagnosis
        from dysfunc_cli.ascii_art import Style
        from dysfunc_cli.config import (
            DysFuncConfig,
            clean_api_key_token,
            clean_config_value,
            is_cloudflare_global_key,
            looks_like_cloudflare_token,
            save_config,
        )

        # 1. Sanitizer strips ANSI escapes, control chars, quotes & Bearer prefix
        self.assertEqual(clean_config_value("\x1b[200~99dc6cabc123\r\x1b[201~"), "99dc6cabc123")
        self.assertEqual(clean_api_key_token('"Bearer cfat_exampletoken1234567890"'), "cfat_exampletoken1234567890")

        # 2. Token vs 32-hex Account ID detection
        acct_hex = "99dc6c0000000000000000000000d5ed"
        self.assertFalse(looks_like_cloudflare_token(acct_hex))
        self.assertTrue(looks_like_cloudflare_token("cfut_fake_user_token_1234567890"))
        self.assertTrue(looks_like_cloudflare_token("cfat_fake_acct_token_1234567890"))
        self.assertTrue(looks_like_cloudflare_token("cfk_fake_global_key_1234567890"))
        self.assertTrue(is_cloudflare_global_key("cfk_fake_global_key_1234567890"))
        self.assertFalse(is_cloudflare_global_key("cfut_fake_user_token_1234567890"))

        # 3. Cloudflare HTTP 401 code 10000 diagnosis mentions scoped token vs cfk_
        err = _classify_http_error(
            401,
            '{"success":false,"errors":[{"code":10000,"message":"Authentication error"}],"messages":[],"result":null}',
            "Unauthorized",
        )
        title, cause, sug = format_error_diagnosis(err)
        self.assertIn("401", title)
        self.assertIn("cfk_", cause)
        self.assertIn("/cloudflare", sug)

        # 4. Env var aliases + make_active + rejecting pasted token inside Account/Gateway prompts
        old_env = {
            k: os.environ.get(k)
            for k in (
                "DYSFUNC_CONFIG_DIR",
                "CLOUDFLARE_API_TOKEN",
                "CF_API_TOKEN",
                "CLOUDFLARE_ACCOUNT_ID",
                "CF_ACCOUNT_ID",
                "CLOUDFLARE_GATEWAY_ID",
                "CF_GATEWAY_ID",
            )
        }
        os.environ["DYSFUNC_CONFIG_DIR"] = str(self.tmp / "cfg_cf_fix")
        os.environ.pop("CLOUDFLARE_API_TOKEN", None)
        os.environ.pop("CLOUDFLARE_ACCOUNT_ID", None)
        os.environ.pop("CLOUDFLARE_GATEWAY_ID", None)
        os.environ["CF_API_TOKEN"] = "Bearer cfat_from_alias_111"
        os.environ["CF_ACCOUNT_ID"] = acct_hex
        os.environ["CF_GATEWAY_ID"] = "cfk_should_not_save_as_gw_999"
        try:
            cfg = DysFuncConfig(provider="cloudflare")
            self.assertTrue(cfg.auto_save_active_key())
            self.assertEqual(cfg.keys_for("cloudflare"), ["cfat_from_alias_111"])
            self.assertEqual(cfg.active_cloudflare_account_id(), acct_hex)
            self.assertEqual(cfg.active_cloudflare_gateway_id(), "")

            # Newly added token becomes active when make_active=True
            cfg.add_api_keys("cloudflare", "cfut_new_good_222", make_active=True)
            self.assertEqual(cfg.active_key_for("cloudflare"), "cfut_new_good_222")

            # _configure_cloudflare_interactive blocks pasted tokens from Account ID & Gateway ID
            buf = io.StringIO()
            text_inputs = iter(["cfk_wrong_acct_token", "cfk_wrong_gw_token"])
            with patch("dysfunc_cli.ai_agent._prompt_text", side_effect=lambda *a, **k: next(text_inputs)), patch(
                "dysfunc_cli.ai_agent._prompt_secret", return_value=""
            ), redirect_stdout(buf):
                _configure_cloudflare_interactive(cfg, Style(enabled=False))
            out = buf.getvalue()
            self.assertEqual(cfg.cloudflare_account_id, acct_hex)
            self.assertEqual(cfg.cloudflare_gateway_id, "")
            self.assertIn("not an Account ID", out)
            self.assertIn("not an AI Gateway ID", out)
            self.assertIn("Global API Keys", out)

            # 5. select_model_interactive rotates past a 401 token to a working backup token
            cfg.api_keys["cloudflare"] = ["cfut_bad_000", "cfut_good_999"]
            cfg.active_key_index["cloudflare"] = 0
            save_config(cfg)
            seen_auth: list[str] = []

            def fake_get(url: str, headers: dict[str, str], timeout: float) -> dict[str, object]:
                seen_auth.append(headers.get("Authorization", ""))
                if headers.get("Authorization") == "Bearer cfut_bad_000":
                    raise _classify_http_error(401, '{"errors":[{"code":10000,"message":"Authentication error"}]}', "Unauthorized")
                return {"success": True, "result": [{"name": "@cf/meta/llama-3.1-8b-instruct"}]}

            with patch("dysfunc_cli.ai_agent.select_menu", return_value=None), redirect_stdout(io.StringIO()):
                select_model_interactive(cfg, Style(enabled=False), http_get=fake_get)
            self.assertEqual(seen_auth, ["Bearer cfut_bad_000", "Bearer cfut_good_999"])
            self.assertEqual(cfg.active_key_index["cloudflare"], 1)

            # 6. First-turn casual greeting completes in 1 single API call with zero forced boot tool round-trips,
            #    while inlining custom user notes (or 0 extra chars on defaults) and exposing read_preferences/read_memory on demand.
            sp = build_system_prompt(cfg, self.tmp)
            self.assertIn("PREFERENCES.md", sp)
            self.assertIn("update_preferences", sp)
            self.assertIn("MEMORY.md", sp)
            self.assertIn("update_memory", sp)
            self.assertNotIn("FIRST CHAT TURN", sp)

            cfg.set_model_for("cloudflare", "@cf/meta/llama-3.1-8b-instruct")
            oai_msgs: list[dict[str, object]] = []
            seen_system_prompts: list[str] = []
            seen_payloads_cf: list[dict[str, object]] = []

            def fake_post(url: str, headers: dict[str, str], payload: dict[str, object], timeout: float) -> dict[str, object]:
                seen_payloads_cf.append(dict(payload))
                msgs = payload.get("messages", [])
                if isinstance(msgs, list) and msgs:
                    seen_system_prompts.append(str(msgs[0].get("content", "")))
                return {"choices": [{"message": {"content": "ok"}}]}

            with redirect_stdout(io.StringIO()):
                run_ai_turn(cfg, self.tmp, "hey", [], [], Style(enabled=False), http_post=fake_post, openai_messages=oai_msgs)
                run_ai_turn(cfg, self.tmp, "check this folder", [], [], Style(enabled=False), http_post=fake_post, openai_messages=oai_msgs)
            self.assertEqual(len(seen_payloads_cf), 2)
            self.assertNotIn("FIRST TURN REQUIREMENT", seen_system_prompts[0])
            self.assertNotIn("tools", seen_payloads_cf[0])
            self.assertIn("tools", seen_payloads_cf[1])

            # 7. Stale token-shaped saved IDs are ignored in requests, keys_for cleans Bearer, and run_ai_turn rotates past 401
            cfg_stale = DysFuncConfig(
                provider="cloudflare",
                cloudflare_account_id="cfk_stale_saved_acct",
                cloudflare_gateway_id="cfk_stale_saved_gw",
            )
            cfg_stale.api_keys["cloudflare"] = ["Bearer cfut_bad_turn_1", "Bearer cfut_good_turn_2"]
            cfg_stale.active_key_index["cloudflare"] = 0
            cfg_stale.set_model_for("cloudflare", "@cf/meta/llama-3.1-8b-instruct")
            self.assertEqual(cfg_stale.active_cloudflare_account_id(), acct_hex)  # falls back safely to CF_ACCOUNT_ID
            self.assertEqual(cfg_stale.active_cloudflare_gateway_id(), "")  # ignores stale cfk_ and env cfk_
            self.assertEqual(cfg_stale.keys_for("cloudflare"), ["cfut_bad_turn_1", "cfut_good_turn_2"])

            buf_stale = io.StringIO()
            with patch("dysfunc_cli.ai_agent._prompt_text", side_effect=["", ""]), patch(
                "dysfunc_cli.ai_agent._prompt_secret", return_value=""
            ), redirect_stdout(buf_stale):
                _configure_cloudflare_interactive(cfg_stale, Style(enabled=False))
            self.assertIn("ignored in requests", buf_stale.getvalue())

            seen_turn_auth: list[str] = []

            def fake_post_rot(url: str, headers: dict[str, str], payload: dict[str, object], timeout: float) -> dict[str, object]:
                seen_turn_auth.append(headers.get("Authorization", ""))
                self.assertNotIn("cf-aig-gateway-id", headers)
                if headers.get("Authorization") == "Bearer cfut_bad_turn_1":
                    raise _classify_http_error(401, '{"errors":[{"code":10000,"message":"Authentication error"}]}', "Unauthorized")
                return {"choices": [{"message": {"content": "rotated ok"}}]}

            with redirect_stdout(io.StringIO()):
                reply, _ = run_ai_turn(cfg_stale, self.tmp, "hi", [], [], Style(enabled=False), http_post=fake_post_rot, openai_messages=[])
            self.assertEqual(reply, "rotated ok")
            self.assertEqual(seen_turn_auth, ["Bearer cfut_bad_turn_1", "Bearer cfut_good_turn_2"])
            self.assertEqual(cfg_stale.active_key_index["cloudflare"], 1)
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


    def test_v389_token_efficiency_and_on_demand_tools(self) -> None:
        import json

        from dysfunc_cli import __version__
        from dysfunc_cli.ai_agent import (
            _ALL_TOOL_NAMES,
            _collect_history_tool_names,
            _compact_history,
            _compact_tool_result,
            _excluded_tools_for_cfg,
            _has_live_boot_docs,
            build_system_prompt,
        )
        from dysfunc_cli.ai_providers import build_cohere_tools, build_gemini_tools, build_openai_tools
        from dysfunc_cli.ai_tools import execute_tool, format_tool_call_preview
        from dysfunc_cli.config import AIPermissions, DysFuncConfig

        self.assertEqual(__version__, "4.0.3")

        # 1. Ultra-lean per-call overhead vs old 30,000-char baseline
        cfg_def = DysFuncConfig(
            provider="cloudflare",
            default_workspace=str(self.tmp),
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )
        excl_boot = _excluded_tools_for_cfg(cfg_def, "@cf/meta/llama-3.1-8b-instruct", user_text="check this folder", is_boot_turn=False)
        active_boot = set(_ALL_TOOL_NAMES) - excl_boot
        sp_boot = build_system_prompt(cfg_def, self.tmp, include_memory=False, active_tool_names=active_boot)
        tools_boot_oa = build_openai_tools(excl_boot)
        tools_boot_co = build_cohere_tools(excl_boot)
        tools_boot_ge = build_gemini_tools(excl_boot)
        tot_boot = len(sp_boot) + len(json.dumps(tools_boot_oa, separators=(",", ":")))
        self.assertLess(tot_boot, 4200, f"Expected ultra-lean task turn vs 30k baseline, got {tot_boot}")
        self.assertEqual(len(tools_boot_oa), len(tools_boot_co))
        self.assertEqual(len(tools_boot_oa), len(tools_boot_ge[0]["functionDeclarations"]))

        # Casual chat with no active task keeps only run_tool when _excluded_tools_for_cfg is called directly
        excl_t2 = _excluded_tools_for_cfg(
            cfg_def, "@cf/meta/llama-3.1-8b-instruct", user_text="", history_tools={"read_preferences", "read_memory"}, is_boot_turn=False
        )
        active_t2 = set(_ALL_TOOL_NAMES) - excl_t2
        sp_t2 = build_system_prompt(cfg_def, self.tmp, include_memory=False, active_tool_names=active_t2)
        tools_t2 = build_openai_tools(excl_t2)
        tot_t2 = len(sp_t2) + len(json.dumps(tools_t2, separators=(",", ":")))
        self.assertLess(tot_t2, 2600, f"Expected ultra-lean idle turn vs 30k baseline, got {tot_t2}")
        self.assertEqual([t["function"]["name"] for t in tools_t2], ["run_tool"])

        # Empty required arrays stripped
        for t in tools_boot_oa:
            params = t["function"]["parameters"]
            if "required" in params:
                self.assertTrue(len(params["required"]) > 0)

        # 2. Topic/path promotion is accurate with zero spurious false positives
        excl_zip = _excluded_tools_for_cfg(cfg_def, "@cf/meta/llama-3.1-8b-instruct", user_text="zip this folder")
        self.assertNotIn("archive_files", excl_zip)
        self.assertNotIn("extract_archive", excl_zip)
        excl_fix = _excluded_tools_for_cfg(cfg_def, "@cf/meta/llama-3.1-8b-instruct", user_text="fix the bug in app.py")
        self.assertNotIn("edit_file", excl_fix)
        self.assertNotIn("read_file", excl_fix)
        excl_upd = _excluded_tools_for_cfg(cfg_def, "@cf/meta/llama-3.1-8b-instruct", user_text="update config.json")
        self.assertNotIn("edit_file", excl_upd)
        self.assertIn("edit_metadata", excl_upd)  # 'date' must not match 'update'
        excl_dl = _excluded_tools_for_cfg(cfg_def, "@cf/meta/llama-3.1-8b-instruct", user_text="list my files in ~/Downloads")
        self.assertNotIn("list_directory", excl_dl)
        self.assertIn("move_or_copy", excl_dl)  # path '~/Downloads' must not trigger 'download'

        cfg_adm = DysFuncConfig(
            provider="cloudflare",
            default_workspace=str(self.tmp),
            permissions=AIPermissions(open=True, read=True, write=True, admin=True),
        )
        excl_apt = _excluded_tools_for_cfg(cfg_adm, "@cf/meta/llama-3.1-8b-instruct", user_text="run apt update")
        self.assertNotIn("run_shell_command", excl_apt)
        self.assertIn("edit_file", excl_apt)
        self.assertIn("edit_metadata", excl_apt)

        # Assistant-mentioned tool auto-promotes for follow-up 'yes' & history tools stay active
        excl_follow = _excluded_tools_for_cfg(
            cfg_def,
            "@cf/meta/llama-3.1-8b-instruct",
            user_text="yes",
            last_assistant_text="Want me to run organize_files on that folder?",
        )
        self.assertNotIn("organize_files", excl_follow)

        hist_oai = [
            {
                "role": "assistant",
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "run_tool", "arguments": '{"name":"music_audit","args":{}}'}}
                ],
            }
        ]
        used = _collect_history_tool_names([], [], hist_oai)
        self.assertIn("music_audit", used)
        excl_hist = _excluded_tools_for_cfg(cfg_def, "@cf/meta/llama-3.1-8b-instruct", user_text="do it again", history_tools=used)
        self.assertNotIn("music_audit", excl_hist)

        # 3. run_tool delegates identically, enforces permissions, blocks recursion, unwraps preview & returns schema_hint on error
        (self.tmp / "a.txt").write_text("hello", encoding="utf-8")
        r_ok, _ = execute_tool("run_tool", {"name": "file_info", "args": {"path": str(self.tmp / "a.txt")}}, cfg_def)
        self.assertTrue(r_ok["ok"], r_ok)
        self.assertNotIn("schema_hint", r_ok)
        r_bad, _ = execute_tool("run_tool", {"name": "file_info", "args": {}}, cfg_def)
        self.assertFalse(r_bad["ok"])
        self.assertEqual(r_bad["schema_hint"]["required"], ["path"])
        r_unk, _ = execute_tool("run_tool", {"name": "nope_tool", "args": {}}, cfg_def)
        self.assertFalse(r_unk["ok"])
        self.assertIn("list_directory", r_unk["available"])
        r_denied, _ = execute_tool("run_tool", {"name": "run_shell_command", "args": {"command": "echo hi"}}, cfg_def)
        self.assertFalse(r_denied["ok"])
        r_rec, _ = execute_tool("run_tool", {"name": "run_tool", "args": {"name": "list_skills"}}, cfg_def)
        self.assertFalse(r_rec["ok"])
        self.assertTrue(format_tool_call_preview("run_tool", {"name": "archive_files", "args": {"output_path": "x.zip"}}).startswith("archive_files("))

        # 4. Columnar packing for list_directory & find_files + noise-key stripping on search_tool
        ls_comp = _compact_tool_result("list_directory", {
            "ok": True,
            "path": "/tmp/ws",
            "count": 1,
            "entries": [{"name": "song.mp3", "type": "file", "size": 1234, "size_human": "1.2 KB", "mtime": "2026-12-20 12:00"}],
        })
        self.assertEqual(ls_comp["cols"], ["name", "type", "size", "mtime"])
        self.assertEqual(ls_comp["rows"], [["song.mp3", "f", "1.2K", "2026-12-20 12:00"]])

        ff_comp = _compact_tool_result("find_files", {
            "ok": True,
            "count": 2,
            "matches": [
                {"path": "/m/a/1.mp3", "size_human": "2 MB", "mtime": "2026-12-01"},
                {"path": "/m/a/2.mp3", "size_human": "3 MB", "mtime": "2026-12-02"},
            ],
        })
        self.assertEqual(ff_comp["root"], "/m/a")
        self.assertEqual(ff_comp["rows"][0][0], "1.mp3")

        sr_comp = _compact_tool_result("search_tool", {
            "ok": True,
            "answer": "hi",
            "results": [{"title": "T", "domain": "example.com", "url": "https://example.com", "snippet": "S", "score": 0.99}],
        })
        self.assertNotIn("domain", sr_comp["results"][0])
        self.assertNotIn("score", sr_comp["results"][0])
        self.assertEqual(sr_comp["results"][0]["url"], "https://example.com")

        # 5. Live boot-doc detection: true while untrimmed, flips false once _compact_history trims so memory is never lost
        big_prefs = '{"ok":true,"content":"' + ("x" * 500) + '"}'
        live_hist = [
            {"role": "system", "content": "sys"},
            {"role": "assistant", "tool_calls": [
                {"id": "p1", "type": "function", "function": {"name": "read_preferences", "arguments": "{}"}},
                {"id": "m1", "type": "function", "function": {"name": "read_memory", "arguments": "{}"}},
            ]},
            {"role": "tool", "tool_call_id": "p1", "content": big_prefs},
            {"role": "tool", "tool_call_id": "m1", "content": big_prefs},
        ]
        self.assertTrue(_has_live_boot_docs([], [], live_hist))
        live_hist.extend([
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "a2"},
            {"role": "user", "content": "u3"},
            {"role": "assistant", "content": "a3"},
        ])
        _compact_history([], [], live_hist)
        self.assertIn("[older output trimmed]", live_hist[2]["content"])
        self.assertFalse(_has_live_boot_docs([], [], live_hist))

        # 6. Casual-chat fast path: pure greetings send tiny ~170-char prompt with no tools key once read,
        #    while 'what can you do' restores the full tool reference automatically.
        import copy
        import io
        from contextlib import redirect_stdout
        from dysfunc_cli.ai_agent import run_ai_turn
        from dysfunc_cli.ascii_art import Style

        cfg_c = DysFuncConfig(
            provider="cloudflare",
            cloudflare_account_id="a" * 32,
            api_keys={"cloudflare": ["cfut_test"]},
            default_workspace=str(self.tmp),
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )
        cfg_c.set_model_for("cloudflare", "@cf/meta/llama-3.1-8b-instruct")
        seen_p: list[dict] = []

        def fake_post_c(url, headers, payload, timeout):
            seen_p.append(copy.deepcopy(payload))
            return {"choices": [{"message": {"role": "assistant", "content": "Hey!"}}]}

        oai_c: list[dict] = []
        with redirect_stdout(io.StringIO()):
            run_ai_turn(cfg_c, self.tmp, "hey", [], [], Style(enabled=False), http_post=fake_post_c, openai_messages=oai_c)
            run_ai_turn(cfg_c, self.tmp, "hey", [], [], Style(enabled=False), http_post=fake_post_c, openai_messages=oai_c)
            run_ai_turn(cfg_c, self.tmp, "what can you do", [], [], Style(enabled=False), http_post=fake_post_c, openai_messages=oai_c)

        def _sys_txt(p: dict) -> str:
            c = p["messages"][0]["content"]
            return c[0]["text"] if isinstance(c, list) else str(c)

        # Casual Turn 1 + Turn 2 take 1 call each with NO tools and tiny prompt!
        self.assertEqual(len(seen_p), 3)
        self.assertNotIn("tools", seen_p[0])
        self.assertLess(len(_sys_txt(seen_p[0])), 300)
        self.assertNotIn("FIRST TURN REQUIREMENT", _sys_txt(seen_p[0]))
        self.assertNotIn("tools", seen_p[1])
        self.assertLess(len(_sys_txt(seen_p[1])), 300)
        self.assertIn("tools", seen_p[2])
        self.assertIn("Exact Tool-Calling Reference", _sys_txt(seen_p[2]))

    def test_v389_efficiency_coach_eco_mode_slash_guard_history_and_bans(self) -> None:
        import copy
        import io
        import json
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from dysfunc_cli.ai_agent import (
            _compact_tool_result,
            _is_real_path_prefix,
            _parse_key_action,
            _suggest_slash_command,
            build_system_prompt,
            run_ai_session,
            run_ai_turn,
        )
        from dysfunc_cli.ai_tools import execute_tool
        from dysfunc_cli.ascii_art import Style
        from dysfunc_cli.commands import cmd_history
        from dysfunc_cli.config import AIPermissions, DysFuncConfig, load_config, save_config
        from dysfunc_cli.history import (
            delete_conversation,
            list_conversations,
            load_conversation,
            save_conversation,
            summarize_old_turns,
        )

        old_cfg_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(self.tmp / "cfg_v389_new")
        try:
            # 1. Strict permission bans in prompt & run_tool available list
            cfg_no_write = DysFuncConfig(
                provider="cohere",
                api_keys={"cohere": ["k1"]},
                models={"cohere": "command-a"},
                permissions=AIPermissions(open=True, read=True, write=False, admin=False),
            )
            sp_nw = build_system_prompt(cfg_no_write, self.tmp, include_memory=False)
            self.assertIn("warm, friendly", sp_nw)
            self.assertIn("PREFERENCES.md always controls how you talk", sp_nw)
            self.assertIn("BANNED (OFF — do NOT call): Write, Admin.", sp_nw)
            for banned_tool in ("move_or_copy", "restore_undo", "redo_last_undo", "run_shell_command", "view_recycle_bin"):
                self.assertNotIn(banned_tool, sp_nw)
            res_unk, _ = execute_tool("run_tool", {"name": "nonexistent_tool"}, cfg_no_write)
            self.assertFalse(res_unk["ok"])
            self.assertNotIn("move_or_copy", res_unk["available"])
            self.assertNotIn("run_shell_command", res_unk["available"])
            res_ban, _ = execute_tool("run_shell_command", {"command": "ls"}, cfg_no_write)
            self.assertFalse(res_ban["ok"])
            self.assertIn("BANNED:", res_ban["error"])

            # 2. Small-model efficiency coaching in prompt + anti-loop tip on 3rd list_directory
            self.assertIn("folder_tree", sp_nw)
            self.assertIn("scan_directory", sp_nw)
            self.assertIn("never list folders 1-by-1", sp_nw)

            cfg_eco = DysFuncConfig(
                provider="cloudflare",
                cloudflare_account_id="b" * 32,
                api_keys={"cloudflare": ["cfut_eco"]},
                permissions=AIPermissions(open=True, read=True, write=True, admin=False),
                cost_efficient_mode=True,
                show_thinking=True,
                thinking_mode="stream",
            )
            cfg_eco.set_model_for("cloudflare", "@cf/meta/llama-3.1-8b-instruct")
            save_config(cfg_eco)
            self.assertTrue(load_config().cost_efficient_mode)

            # Cost-Efficient Mode caps list_directory rows at 40 (tightened in v4.0.1); OFF does not cap
            big_entries = [{"name": f"f{i}.txt", "type": "file", "size_human": "1 B", "mtime": "2026"} for i in range(95)]
            raw_ld = {"ok": True, "path": str(self.tmp), "count": 95, "entries": big_entries}
            self.assertEqual(len(_compact_tool_result("list_directory", raw_ld, cost_efficient=False)["rows"]), 95)
            eco_ld = _compact_tool_result("list_directory", raw_ld, cost_efficient=True)
            self.assertEqual(len(eco_ld["rows"]), 40)
            self.assertTrue(eco_ld["truncated"])

            # 3. Cost-Efficient Mode coffee break (10s, only on really big rounds) + anti-loop tip
            slept: list[float] = []
            seen_payloads: list[dict] = []
            d1, d2, d3 = self.tmp / "sub1", self.tmp / "sub2", self.tmp / "sub3"
            for sd in (d1, d2, d3):
                sd.mkdir()

            def fake_post(url, headers, payload, timeout):
                seen_payloads.append(copy.deepcopy(payload))
                n = len(seen_payloads)
                if n == 1:
                    return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "list_directory", "arguments": json.dumps({"path": str(d1)})}},
                        {"id": "c2", "type": "function", "function": {"name": "list_directory", "arguments": json.dumps({"path": str(d2)})}},
                    ]}}]}
                if n == 2:
                    return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                        {"id": "c3", "type": "function", "function": {"name": "list_directory", "arguments": json.dumps({"path": str(d3)})}},
                    ]}}]}
                return {"choices": [{"message": {"role": "assistant", "content": "Done!"}}]}

            oai_hist: list[dict] = []
            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                run_ai_turn(
                    cfg_eco,
                    self.tmp,
                    "list folders here",
                    [],
                    [],
                    Style(enabled=False),
                    http_post=fake_post,
                    openai_messages=oai_hist,
                    sleep_fn=slept.append,
                )
            # Small 2-call / 1-call rounds do NOT trigger a coffee break anymore!
            self.assertEqual(sum(slept), 0.0)
            # 3rd list_directory call gets anti-loop tip
            tool_msgs = [m["content"] for m in oai_hist if m.get("role") == "tool"]
            self.assertTrue(any("folder_tree or scan_directory" in t for t in tool_msgs))
            # Cost-Efficient Mode omits "More via run_tool" bloat
            sys0 = seen_payloads[0]["messages"][0]["content"]
            sys0_txt = sys0[0]["text"] if isinstance(sys0, list) else str(sys0)
            self.assertNotIn("More via `run_tool`", sys0_txt)
            # Cost-Efficient Mode sends reasoning_effort=low? (cloudflare llama isn't reasoning; test gpt-oss separately below)
            # Turn-1 eco mode skips boot tool round-trips (no FIRST TURN REQUIREMENT)
            self.assertNotIn("FIRST TURN REQUIREMENT", sys0_txt)

            # 4. Shift+Enter / Alt+Enter / Ctrl+J multiline sequence parsing
            self.assertEqual(_parse_key_action("\x1b[13;2u"), ("newline", "\n"))
            self.assertEqual(_parse_key_action("\x1b[27;2;13~"), ("newline", "\n"))
            self.assertEqual(_parse_key_action("\x1b\r"), ("newline", "\n"))
            self.assertEqual(_parse_key_action("\x0a"), ("newline", "\n"))
            self.assertEqual(_parse_key_action("\r"), ("submit", ""))
            self.assertEqual(_parse_key_action("\x7f"), ("backspace", ""))
            self.assertEqual(_parse_key_action("\x03"), ("ctrl_c", ""))

            # 5. Strict slash guard: /models suggests /model and NEVER calls AI; real paths still pass through
            self.assertEqual(_suggest_slash_command("/models"), "/model")
            self.assertFalse(_is_real_path_prefix("/models"))
            self.assertTrue(_is_real_path_prefix(str(self.tmp)))
            self.assertTrue(_is_real_path_prefix("/home/user/Music"))

            s_buf = io.StringIO()
            with patch("builtins.input", side_effect=["/models", "/cost off", "/end"]), patch(
                "dysfunc_cli.ai_agent.run_ai_turn", side_effect=AssertionError("slash cmd must never hit AI!")
            ), redirect_stdout(s_buf):
                rc = run_ai_session(Style(enabled=False), target_path=self.tmp)
            self.assertEqual(rc, 0)
            sout = s_buf.getvalue()
            self.assertIn("Did you mean '/model'?", sout)
            self.assertIn("not sent to AI", sout)
            self.assertIn("Cost-Efficient Mode: OFF", sout)
            self.assertFalse(load_config().cost_efficient_mode)

            # 6. Rolling zero-token summarizer preserves tool_call/tool pairs on clean turn boundary
            long_oai: list[dict] = [{"role": "system", "content": "sys"}]
            for i in range(6):
                long_oai.append({"role": "user", "content": f"Organize folder /tmp/job_{i} please"})
                long_oai.append({"role": "assistant", "tool_calls": [{"id": f"tc_{i}", "type": "function", "function": {"name": "scan_directory", "arguments": "{}"}}]})
                long_oai.append({"role": "tool", "tool_call_id": f"tc_{i}", "content": json.dumps({"ok": True, "path": f"/tmp/job_{i}", "note": "x" * 200})})
                long_oai.append({"role": "assistant", "content": f"Finished job {i}"})
            summ, did = summarize_old_turns([], [], long_oai, max_msgs=6, max_chars=2000, keep_recent=6)
            self.assertTrue(did)
            self.assertIn("User asked:", summ)
            self.assertIn("scan_directory:ok", summ)
            self.assertEqual(long_oai[1]["role"], "user")  # clean boundary, never orphaned tool response!

            # 7. JSON conversation history save/list/load/CLI/delete
            sid, spath = save_conversation(
                None,
                provider="cohere",
                dialect="cohere",
                model="command-a",
                cwd=self.tmp,
                cohere_messages=[
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "Sort my MP3 music folder"},
                    {"role": "assistant", "content": "All sorted!"},
                ],
                gemini_contents=[],
                openai_messages=[],
                summary="Earlier summary",
            )
            self.assertTrue(spath.exists())
            listed = list_conversations()
            self.assertEqual(listed[0]["id"], sid)
            loaded, _ = load_conversation("1")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["summary"], "Earlier summary")
            cli_buf = io.StringIO()
            with redirect_stdout(cli_buf):
                self.assertEqual(cmd_history(["list"], Style(enabled=False)), 0)
            self.assertIn("Sort my MP3 music folder", cli_buf.getvalue())
            j_buf = io.StringIO()
            with redirect_stdout(j_buf):
                self.assertEqual(cmd_history(["json", sid], Style(enabled=False)), 0)
            self.assertEqual(json.loads(j_buf.getvalue())["id"], sid)
            ok_del, _ = delete_conversation(sid)
            self.assertTrue(ok_del)
        finally:
            if old_cfg_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_cfg_env

    def test_v399_prefix_caching_400_fallback_and_full_eco_caps(self) -> None:
        from dysfunc_cli.ai_agent import (
            _collect_history_tool_names,
            _compact_tool_result,
            build_system_prompt,
        )
        from dysfunc_cli.ai_providers import (
            ProviderError,
            call_openai_compat,
            reset_provider_compat_caches,
        )
        from dysfunc_cli.config import AIPermissions, DysFuncConfig

        # 1. Static prefix stays byte-identical when active tools, summary, or memory change
        cfg = DysFuncConfig(
            provider="groq",
            api_keys={"groq": ["gsk_test"]},
            models={"groq": "openai/gpt-oss-120b"},
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )
        p1 = build_system_prompt(cfg, self.tmp, include_memory=False, active_tool_names={"read_file"}, conversation_summary="")
        p2 = build_system_prompt(cfg, self.tmp, include_memory=True, active_tool_names={"read_file", "find_files", "music_audit"}, conversation_summary="User wants MP3s sorted")
        # Everything up to "Env:" MUST be 100% identical for provider automatic prefix caching
        self.assertEqual(p1.split("Env:", 1)[0], p2.split("Env:", 1)[0])
        self.assertIn("Summary of earlier chat: User wants MP3s sorted", p2.split("Env:", 1)[1])

        # 2. cache_control + reasoning_effort=low with automatic HTTP 400 fallback & learned cache
        reset_provider_compat_caches()
        try:
            calls: list[dict] = []

            def flaky_post(url, headers, payload, timeout):
                calls.append(dict(payload))
                if len(calls) == 1:
                    # Reject cache_control content array with HTTP 400
                    raise ProviderError("invalid content", status_code=400, category="bad_request", cause="messages[0].content must be a string; cache_control unsupported")
                if len(calls) == 2:
                    # Reject reasoning_effort with HTTP 400
                    raise ProviderError("bad field", status_code=400, category="bad_request", cause="unknown parameter reasoning_effort")
                return {"choices": [{"message": {"role": "assistant", "content": "ok!"}}]}

            msgs = [{"role": "system", "content": "S" * 1600}, {"role": "user", "content": "hi"}]
            resp = call_openai_compat(
                "https://api.groq.com/openai/v1/chat/completions",
                "gsk_test",
                "openai/gpt-oss-120b",
                msgs,
                http_post=flaky_post,
                thinking_enabled=False,
            )
            self.assertEqual(resp.text, "ok!")
            # Caller list MUST remain untouched plain string
            self.assertIsInstance(msgs[0]["content"], str)
            # Call 1 sent cache_control + reasoning_effort=low
            self.assertIsInstance(calls[0]["messages"][0]["content"], list)
            self.assertEqual(calls[0]["messages"][0]["content"][0]["cache_control"], {"type": "ephemeral"})
            self.assertEqual(calls[0]["reasoning_effort"], "low")
            # Call 2 stripped cache_control
            self.assertIsInstance(calls[1]["messages"][0]["content"], str)
            self.assertEqual(calls[1]["reasoning_effort"], "low")
            # Call 3 stripped reasoning_effort too and succeeded
            self.assertNotIn("reasoning_effort", calls[2])

            # Call 4 remembers both fallbacks -> succeeds in 1 request (zero wasted 400s!)
            calls_after: list[dict] = []
            def clean_post(url, headers, payload, timeout):
                calls_after.append(dict(payload))
                return {"choices": [{"message": {"role": "assistant", "content": "fast!"}}]}
            resp2 = call_openai_compat(
                "https://api.groq.com/openai/v1/chat/completions",
                "gsk_test",
                "openai/gpt-oss-120b",
                msgs,
                http_post=clean_post,
                thinking_enabled=False,
            )
            self.assertEqual(resp2.text, "fast!")
            self.assertEqual(len(calls_after), 1)
            self.assertIsInstance(calls_after[0]["messages"][0]["content"], str)
            self.assertNotIn("reasoning_effort", calls_after[0])
        finally:
            reset_provider_compat_caches()

        # 3. Full Cost-Efficient Mode caps (OFF leaves untouched, ON caps cleanly)
        ff_raw = {"ok": True, "count": 60, "matches": [{"path": f"/d/f{i}.txt", "size_human": "1 B", "mtime": "2026"} for i in range(60)]}
        self.assertEqual(len(_compact_tool_result("find_files", ff_raw, cost_efficient=False)["rows"]), 60)
        ff_eco = _compact_tool_result("find_files", ff_raw, cost_efficient=True)
        self.assertEqual(len(ff_eco["rows"]), 25)
        self.assertTrue(ff_eco["truncated"])

        ft_raw = {"ok": True, "tree": "a\n" * 1800, "lines": [f"L{i}" for i in range(100)]}
        self.assertGreater(len(_compact_tool_result("folder_tree", ft_raw, cost_efficient=False)["tree"]), 3000)
        ft_eco = _compact_tool_result("folder_tree", ft_raw, cost_efficient=True)
        self.assertTrue(ft_eco["truncated"])
        self.assertEqual(len(ft_eco["lines"]), 40)

        rf_raw = {"ok": True, "content": "x" * 6000}
        self.assertEqual(len(_compact_tool_result("read_file", rf_raw, cost_efficient=False)["content"]), 6000)
        self.assertTrue(_compact_tool_result("read_file", rf_raw, cost_efficient=True)["truncated"])

        sh_raw = {"ok": True, "stdout": "o" * 4000, "stderr": "e" * 2000}
        sh_eco = _compact_tool_result("run_shell_command", sh_raw, cost_efficient=True)
        self.assertEqual(len(sh_eco["stdout"]), 1200)
        self.assertEqual(len(sh_eco["stderr"]), 500)
        self.assertTrue(sh_eco["truncated"])

        sr_raw = {"ok": True, "results": [{"title": f"T{i}", "content": "c" * 600} for i in range(8)]}
        sr_eco = _compact_tool_result("search_tool", sr_raw, cost_efficient=True)
        self.assertEqual(len(sr_eco["results"]), 3)
        self.assertTrue(sr_eco["truncated"])

        # 4. _collect_history_tool_names limit keeps only most recent N non-boot tools in eco mode
        hist = [
            {"role": "assistant", "tool_calls": [
                {"id": "1", "function": {"name": "music_audit", "arguments": "{}"}},
                {"id": "2", "function": {"name": "find_duplicates", "arguments": "{}"}},
                {"id": "3", "function": {"name": "read_file", "arguments": "{}"}},
                {"id": "4", "function": {"name": "list_directory", "arguments": "{}"}},
                {"id": "5", "function": {"name": "scan_directory", "arguments": "{}"}},
            ]}
        ]
        self.assertEqual(len(_collect_history_tool_names([], [], hist, limit=None)), 5)
        recent = _collect_history_tool_names([], [], hist, limit=3)
        self.assertEqual(recent, {"scan_directory", "list_directory", "read_file"})

    def test_v400_normal_mode_token_refinement(self) -> None:
        import json
        from dysfunc_cli import __version__
        from dysfunc_cli.ai_agent import (
            _ALL_TOOL_NAMES,
            _compact_tool_result,
            _excluded_tools_for_cfg,
            _slim_mtime,
            _slim_size,
            build_system_prompt,
        )
        from dysfunc_cli.ai_providers import build_openai_tools
        from dysfunc_cli.config import AIPermissions, DysFuncConfig

        self.assertEqual(__version__, "4.0.3")
        cfg = DysFuncConfig(
            provider="groq",
            default_workspace=str(self.tmp),
            cost_efficient_mode=False,
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )
        # Focused Normal-mode pack: "check my music folder" keeps core navigation/overview + music_audit (<=9)
        excl = _excluded_tools_for_cfg(cfg, "openai/gpt-oss-120b", "check my music folder", is_boot_turn=False)
        active = set(_ALL_TOOL_NAMES) - excl
        self.assertLessEqual(len(active), 9, f"Expected focused pack + core nav, got {sorted(active)}")
        self.assertIn("music_audit", active)
        self.assertIn("discover_drives", active)
        self.assertIn("folder_tree", active)
        self.assertIn("scan_directory", active)
        self.assertIn("list_directory", active)
        self.assertIn("run_tool", active)
        self.assertLess(len(json.dumps(build_openai_tools(excl), separators=(",", ":"))), 2400)
        # Write tools remain available when explicitly asked
        excl_w = _excluded_tools_for_cfg(cfg, "openai/gpt-oss-120b", "organize my music folder and make a playlist", is_boot_turn=False)
        active_w = set(_ALL_TOOL_NAMES) - excl_w
        self.assertIn("organize_files", active_w)
        self.assertIn("create_playlist", active_w)

        # Slimmed system prompt on Normal mode stays compact and friendly
        sp = build_system_prompt(cfg, self.tmp, include_memory=False, active_tool_names=active)
        self.assertLess(len(sp), 2000)
        self.assertIn("warm, friendly", sp)
        self.assertIn("PREFERENCES.md always controls how you talk", sp)

        # Lossless Normal-mode output slimming
        self.assertEqual(_slim_size("60 B"), "60B")
        self.assertEqual(_slim_size("1.2 KB"), "1.2K")
        self.assertEqual(_slim_size("4.5 MB"), "4.5M")
        self.assertEqual(_slim_mtime("2026-12-21T07:44:30"), "2026-12-21 07:44")

        ls_comp = _compact_tool_result(
            "list_directory",
            {
                "ok": True,
                "path": "/m",
                "count": 1,
                "entries": [{"name": "001.mp3", "type": "file", "size_human": "2.4 MB", "mtime": "2026-12-21T07:44:30"}],
            },
            cost_efficient=False,
        )
        self.assertEqual(ls_comp["rows"][0], ["001.mp3", "f", "2.4M", "2026-12-21 07:44"])

        rp_comp = _compact_tool_result(
            "read_preferences",
            {"ok": True, "path": "/home/u/.config/dysfunc/PREFERENCES.md", "content": "Be chill.\n\nKeep it short."},
            cost_efficient=False,
        )
        self.assertNotIn("path", rp_comp)
        self.assertEqual(rp_comp["content"], "Be chill.\nKeep it short.")

        rm_comp = _compact_tool_result(
            "read_memory",
            {"ok": True, "path": "/home/u/.config/dysfunc/MEMORY.md", "content": "OS: Linux\n\nLikes MP3s."},
            cost_efficient=False,
        )
        self.assertNotIn("path", rm_comp)
        self.assertEqual(rm_comp["content"], "OS: Linux\nLikes MP3s.")

    def test_v400_all_provider_token_hacks(self) -> None:
        from dysfunc_cli.ai_agent import (
            _maybe_pointer_stub,
            _rtk_compress_output,
            _to_toon_wire,
            run_ai_turn,
        )
        from dysfunc_cli.ai_providers import (
            ProviderError,
            call_cloudflare,
            call_cohere,
            call_custom,
            call_gemini,
            call_groq,
            call_openrouter,
            reset_provider_compat_caches,
        )
        from dysfunc_cli.config import AIPermissions, DysFuncConfig
        from dysfunc_cli.ui import Style

        reset_provider_compat_caches()
        try:
            # 1. OpenRouter: cache_control + reasoning.exclude + effort=low with HTTP 400 fallback
            or_calls: list[dict] = []

            def mock_or(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                or_calls.append(payload)
                if len(or_calls) == 1:
                    raise ProviderError("bad reasoning", status_code=400, category="bad_request", cause="unsupported reasoning")
                return {
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": "<think>secret chain</think>Done!",
                        }
                    }]
                }

            sys_m = [{"role": "system", "content": "Short sys."}, {"role": "user", "content": "hi"}]
            r_or = call_openrouter("or_k", "qwen/qwen3-235b", sys_m, http_post=mock_or, thinking_enabled=False)
            self.assertEqual(or_calls[0]["reasoning"], {"effort": "low", "exclude": True})
            self.assertEqual(or_calls[0]["messages"][0]["content"][0]["cache_control"], {"type": "ephemeral"})
            self.assertNotIn("reasoning", or_calls[1])
            self.assertEqual(or_calls[1]["reasoning_effort"], "low")
            self.assertEqual(r_or.text, "Done!")
            self.assertNotIn("<think>", r_or.raw_content["content"])
            self.assertEqual(r_or.thinking, "secret chain")

            # 2. Groq: reasoning_format=parsed + reasoning_effort=low + 400 fallback
            gq_calls: list[dict] = []

            def mock_gq(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                gq_calls.append(payload)
                if len(gq_calls) == 1:
                    raise ProviderError("no rf", status_code=400, category="bad_request", cause="unknown reasoning_format")
                return {"choices": [{"message": {"role": "assistant", "content": "<think>g</think>Hey"}}]}

            r_gq = call_groq("gq_k", "openai/gpt-oss-120b", sys_m, http_post=mock_gq, thinking_enabled=False)
            self.assertEqual(gq_calls[0]["reasoning_format"], "parsed")
            self.assertEqual(gq_calls[0]["reasoning_effort"], "low")
            self.assertNotIn("reasoning_format", gq_calls[1])
            self.assertEqual(r_gq.text, "Hey")
            self.assertEqual(r_gq.thinking, "g")

            # 3. Gemini: thinkingBudget=0 with 400 fallback + thought signature preserved
            ge_calls: list[dict] = []

            def mock_ge(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                ge_calls.append(payload)
                if len(ge_calls) == 1:
                    raise ProviderError("no budget", status_code=400, category="bad_request", cause="thinkingBudget unsupported")
                return {
                    "candidates": [{
                        "content": {
                            "parts": [
                                {"text": "internal", "thought": True, "thoughtSignature": "SIG_XYZ"},
                                {"text": "Hi!"},
                            ]
                        }
                    }]
                }

            r_ge = call_gemini("ge_k", "gemini-2.5-flash", "sys", [{"role": "user", "parts": [{"text": "hi"}]}], http_post=mock_ge, thinking_enabled=False)
            self.assertEqual(ge_calls[0]["generationConfig"]["thinkingConfig"], {"includeThoughts": False, "thinkingBudget": 0})
            self.assertEqual(ge_calls[1]["generationConfig"]["thinkingConfig"], {"includeThoughts": False})
            self.assertEqual(r_ge.raw_content["parts"][0]["thoughtSignature"], "SIG_XYZ")

            # 4. Cohere: prunes old thinking blocks on wire without mutating caller history + strips <think>
            co_calls: list[dict] = []

            def mock_co(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                co_calls.append(payload)
                return {"message": {"content": [{"type": "text", "text": "<think>c</think>Cool"}]}}

            co_hist = [
                {"role": "system", "content": "sys"},
                {"role": "assistant", "content": [{"type": "thinking", "thinking": "huge old thought"}, {"type": "text", "text": "prev"}]},
                {"role": "user", "content": "next"},
            ]
            r_co = call_cohere("co_k", "command-a-reasoning-08-2025", co_hist, http_post=mock_co, thinking_enabled=False)
            sent_asst_blocks = co_calls[0]["messages"][1]["content"]
            self.assertEqual(sent_asst_blocks, [{"type": "text", "text": "prev"}])
            self.assertEqual(len(co_hist[1]["content"]), 2)  # original history untouched
            self.assertEqual(r_co.text, "Cool")
            self.assertEqual(r_co.thinking, "c")

            # 5. Cloudflare Workers AI & Custom: <think> stripping + reasoning_effort=low
            def mock_oai_ok(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                return {"choices": [{"message": {"role": "assistant", "content": "<think>hidden</think>OK"}}]}

            r_cf = call_cloudflare("cf_k", "deepseek-r1-distill-qwen-32b", sys_m, account_id="acct123", http_post=mock_oai_ok, thinking_enabled=False)
            self.assertEqual(r_cf.text, "OK")
            self.assertEqual(r_cf.thinking, "hidden")
            r_cu = call_custom("http://localhost:11434/v1", "", "deepseek-r1:8b", sys_m, http_post=mock_oai_ok, thinking_enabled=False, auth_required=False)
            self.assertEqual(r_cu.text, "OK")
            self.assertEqual(r_cu.thinking, "hidden")
        finally:
            reset_provider_compat_caches()

        # 6. Universal TOON-TSV wire format, RTK compressor, pointer stub, and repeated read_file dedup
        toon = _to_toon_wire("list_directory", {
            "ok": True,
            "path": "/m",
            "count": 2,
            "cols": ["name", "type", "size", "mtime"],
            "rows": [["001.mp3", "f", "60B", "2026-12-21 08:00"], ["sub", "d", "", "2026-12-21 08:00"]],
        })
        self.assertIsNotNone(toon)
        self.assertIn("[2]{name,type,size,mtime}:", toon)
        self.assertIn("001.mp3\tf\t60B\t2026-12-21 08:00", toon)

        git_raw = (
            "On branch main\nChanges not staged:\n\tmodified: a.py\n"
            '  (use "git add <file>..." to update what will be committed)\n'
            '  (use "git restore <file>..." to discard changes in working directory)\n'
            "no changes added to commit"
        )
        git_rtk = _rtk_compress_output("git status", git_raw)
        self.assertNotIn("git add", git_rtk)
        self.assertNotIn("no changes added", git_rtk)
        self.assertIn("modified: a.py", git_rtk)

        pt_raw = "\n".join([f"test_x.py::test_{i} ... ok" for i in range(30)] + ["FAILED test_x.py::test_99 - AssertionError"])
        pt_rtk = _rtk_compress_output("pytest -v", pt_raw)
        self.assertIn("collapsed", pt_rtk)
        self.assertIn("FAILED test_x.py::test_99", pt_rtk)

        huge = "INFO ok\n" * 1200 + "ERROR boom\n"
        stub, stub_s = _maybe_pointer_stub("run_shell_command", {"ok": True, "stdout": huge, "returncode": 1}, huge, self.tmp)
        self.assertTrue(Path(stub["full_output_saved"]).exists())
        self.assertLess(len(stub_s), 4000)

        # Repeated read_file dedup + prefix-cache-stable tools across rounds of the same turn
        sample_f = self.tmp / "dup_read.txt"
        sample_f.write_text("hello world\n" * 50, encoding="utf-8")
        cfg_d = DysFuncConfig(
            provider="openrouter",
            api_keys={"openrouter": ["or_k"]},
            models={"openrouter": "openai/gpt-oss-120b"},
            default_workspace=str(self.tmp),
            cost_efficient_mode=False,
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )
        round_payloads: list[dict] = []

        def mock_loop(url: str, headers: dict, payload: dict, timeout: float) -> dict:
            round_payloads.append(payload)
            idx = len(round_payloads)
            if idx == 1:
                return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": f'{{"path":"{sample_f}"}}'}}
                ]}}]}
            if idx == 2:
                return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                    {"id": "c2", "type": "function", "function": {"name": "read_file", "arguments": f'{{"path":"{sample_f}"}}'}}
                ]}}]}
            return {"choices": [{"message": {"role": "assistant", "content": "Done!"}}]}

        oai_hist: list[dict] = []
        run_ai_turn(
            cfg_d,
            self.tmp,
            f"read {sample_f}",
            [],
            [],
            Style(enabled=False),
            http_post=mock_loop,
            openai_messages=oai_hist,
        )
        # Prefix-cache stability: tool names & system prompt stayed identical across rounds 1 -> 2 -> 3 of the same turn!
        t1 = [t["function"]["name"] for t in round_payloads[0].get("tools", [])]
        t2 = [t["function"]["name"] for t in round_payloads[1].get("tools", [])]
        self.assertEqual(t1, t2)
        # Second read_file got deduplicated to an unchanged stub!
        tool_msgs = [m["content"] for m in oai_hist if m.get("role") == "tool"]
        self.assertEqual(len(tool_msgs), 2)
        self.assertIn("hello world", tool_msgs[0])
        self.assertIn("unchanged", tool_msgs[1])

    def test_v401_universal_token_optimization_and_extreme_eco_mode(self) -> None:
        import json
        from dysfunc_cli import __version__
        from dysfunc_cli.ai_agent import (
            _ALL_TOOL_NAMES,
            _compact_history,
            _compact_tool_result,
            _excluded_tools_for_cfg,
            _to_toon_wire,
            build_system_prompt,
            run_ai_turn,
        )
        from dysfunc_cli.ai_providers import (
            ProviderError,
            build_cohere_tools,
            build_gemini_tools,
            build_openai_tools,
            call_cohere,
            call_gemini,
            call_openrouter,
            reset_provider_compat_caches,
        )
        from dysfunc_cli.ai_tools import ECO_PRUNED_TOOLS, execute_tool
        from dysfunc_cli.ascii_art import Style
        from dysfunc_cli.config import AIPermissions, DysFuncConfig
        from dysfunc_cli.history import summarize_old_turns
        from dysfunc_cli.memory import (
            DEFAULT_MEMORY_TEMPLATE,
            DEFAULT_PREFERENCES_TEMPLATE,
            format_memory_context,
            get_memory_path,
            get_preferences_path,
            strip_default_boilerplate,
        )

        self.assertEqual(__version__, "4.0.3")

        # 1. Default boilerplate stripping preserves custom notes/preferences cleanly
        self.assertEqual(strip_default_boilerplate(DEFAULT_PREFERENCES_TEMPLATE), "")
        self.assertEqual(strip_default_boilerplate(DEFAULT_MEMORY_TEMPLATE), "")
        custom_pref = DEFAULT_PREFERENCES_TEMPLATE + "\n- Always respond like a pirate captain.\n"
        self.assertEqual(strip_default_boilerplate(custom_pref), "- Always respond like a pirate captain.")

        old_cfg = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(self.tmp / "cfg_v401")
        try:
            pref_p = get_preferences_path()
            pref_p.parent.mkdir(parents=True, exist_ok=True)
            pref_p.write_text(DEFAULT_PREFERENCES_TEMPLATE, encoding="utf-8")
            mem_p = get_memory_path(self.tmp, "global")
            mem_p.write_text(DEFAULT_MEMORY_TEMPLATE, encoding="utf-8")
            ws_mem = get_memory_path(self.tmp, "workspace")
            ws_mem.parent.mkdir(parents=True, exist_ok=True)
            ws_mem.write_text(DEFAULT_MEMORY_TEMPLATE, encoding="utf-8")

            # Untouched defaults vanish cleanly in stripped mode
            self.assertEqual(format_memory_context(self.tmp, compact_headers=True, strip_defaults=True, eco=False), "")
            self.assertEqual(
                _compact_tool_result("read_preferences", {"ok": True, "path": str(pref_p), "content": DEFAULT_PREFERENCES_TEMPLATE}, cost_efficient=False)["content"],
                "(defaults)",
            )

            # Custom lines stay intact in Normal and collapse to 1 line <=140c in Eco
            pref_p.write_text(DEFAULT_PREFERENCES_TEMPLATE + "\n- Sound warm and casual\n- Use short bullet lists\n", encoding="utf-8")
            mem_p.write_text(DEFAULT_MEMORY_TEMPLATE + "\n- Music drive mounted at /mnt/usb/music\n", encoding="utf-8")
            norm_ctx = format_memory_context(self.tmp, compact_headers=True, strip_defaults=True, eco=False)
            self.assertIn("Sound warm and casual", norm_ctx)
            self.assertIn("/mnt/usb/music", norm_ctx)
            self.assertNotIn("DYSFUNC_CONFIG_DIR", norm_ctx)
            eco_ctx = format_memory_context(self.tmp, compact_headers=True, strip_defaults=True, eco=True)
            self.assertEqual(len(eco_ctx.splitlines()), 1)
            self.assertLessEqual(len(eco_ctx), 140)
        finally:
            if old_cfg is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_cfg

        # 2. 1-line grouped Cheat-sheet + strict OFF permission bans + run_tool(name="?")
        cfg_perm = DysFuncConfig(
            provider="openrouter",
            default_workspace=str(self.tmp),
            cost_efficient_mode=False,
            permissions=AIPermissions(open=False, read=True, write=False, admin=False),
        )
        sp_perm = build_system_prompt(cfg_perm, self.tmp, include_memory=False)
        self.assertIn("Core schemas: read_file.", sp_perm)
        self.assertIn("Helpers (ONLY call via run_tool(name,args)", sp_perm)
        self.assertNotIn("More via `run_tool`", sp_perm)
        self.assertNotIn("write_file", sp_perm)
        self.assertNotIn("run_shell_command", sp_perm)
        self.assertNotIn("search_tool", sp_perm)

        r_q, _ = execute_tool("run_tool", {"name": "?"}, cfg_perm)
        self.assertTrue(r_q["ok"])
        self.assertIn("read_file", r_q["available"])
        self.assertNotIn("list_directory", r_q["available"])
        self.assertNotIn("write_file", r_q["available"])
        self.assertNotIn("run_shell_command", r_q["available"])

        # 3. Aggressive Eco Mode: 1 meta-tool only, pruned convenience tools error-free, tighter limits & ultra-lean payload
        cfg_eco = DysFuncConfig(
            provider="openrouter",
            api_keys={"openrouter": ["or_k"]},
            models={"openrouter": "openai/gpt-oss-120b"},
            default_workspace=str(self.tmp),
            cost_efficient_mode=True,
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )
        excl_eco = _excluded_tools_for_cfg(cfg_eco, "openai/gpt-oss-120b", "organize my music files and build a playlist", is_boot_turn=False)
        active_eco = set(_ALL_TOOL_NAMES) - excl_eco
        self.assertEqual(active_eco, {"run_tool"})
        self.assertEqual(len(build_openai_tools(excl_eco)), 1)
        self.assertEqual(len(build_cohere_tools(excl_eco)), 1)
        self.assertEqual(len(build_gemini_tools(excl_eco)[0]["functionDeclarations"]), 1)

        sp_eco = build_system_prompt(cfg_eco, self.tmp, include_memory=False, active_tool_names=active_eco)
        total_eco = len(sp_eco) + len(json.dumps(build_openai_tools(excl_eco), separators=(",", ":")))
        self.assertLess(total_eco, 1650)

        # Pruned secondary tool fails cleanly without crashing or raising
        r_pruned, _ = execute_tool("diff_files", {"a": "x", "b": "y"}, cfg_eco)
        self.assertFalse(r_pruned["ok"])
        self.assertTrue(r_pruned.get("eco_pruned"))
        self.assertIn("Cost-Efficient Mode", r_pruned["error"])
        self.assertIn("diff_files", ECO_PRUNED_TOOLS)

        # Normal mode still exposes diff_files & other convenience helpers normally
        cfg_norm = DysFuncConfig(
            provider="openrouter",
            default_workspace=str(self.tmp),
            cost_efficient_mode=False,
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )
        excl_norm = _excluded_tools_for_cfg(cfg_norm, "openai/gpt-oss-120b", "compare folders and diff files", is_boot_turn=False)
        self.assertIn("diff_files", set(_ALL_TOOL_NAMES) - excl_norm)

        # 4. Extended TOON-TSV on discover_drives & find_duplicates + stale masking of bulky search/snapshot outputs
        toon_dd = _to_toon_wire("discover_drives", {
            "ok": True,
            "locations": [{"label": "USB_MUSIC", "kind": "removable", "path": "/media/usb", "detail": "14 GB free"}],
        })
        self.assertIsNotNone(toon_dd)
        self.assertIn("locs[1]{label,kind,path,detail}:", toon_dd)

        hist_mask = [
            {"role": "system", "content": "sys"},
            {"role": "assistant", "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "inspect_site", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "t1", "content": "A" * 600},
            {"role": "user", "content": "ok"},
            {"role": "assistant", "content": "sure"},
            {"role": "user", "content": "next"},
        ]
        _compact_history([], [], hist_mask, keep_recent=2, max_old_chars=120)
        self.assertIn("[older output trimmed]", hist_mask[2]["content"])
        self.assertLess(len(hist_mask[2]["content"]), 100)

        # Early Eco auto-summarization with tighter 420-char summary cap
        big_oai = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"Turn line {i}: " + ("word " * 140)} for i in range(10)]
        sum_txt, trimmed_cnt = summarize_old_turns([], [], big_oai, max_msgs=6, max_chars=3500, keep_recent=3, max_summary_chars=420)
        self.assertGreater(trimmed_cnt, 0)
        self.assertLessEqual(len(sum_txt), 425)

        # 5. All-provider wire compression & multi-point OpenRouter caching with HTTP 400 fallback
        reset_provider_compat_caches()
        try:
            or_payloads: list[dict] = []

            def mock_or_multi(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                or_payloads.append(payload)
                if len(or_payloads) == 1:
                    raise ProviderError("bad tool cache_control", status_code=400, category="bad_request", cause="extra field cache_control on tools")
                return {"choices": [{"message": {"role": "assistant", "content": "Cached!"}}]}

            multi_msgs = [
                {"role": "system", "content": "System instructions."},
                {"role": "user", "content": "check file"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{ "path" : "/a.txt" }'}}],
                },
                {"role": "tool", "tool_call_id": "c1", "content": '{ "ok" : true , "n" : 1 }'},
                {"role": "user", "content": "summarize"},
            ]
            r_multi = call_openrouter("or_k", "anthropic/claude-3.7-sonnet", multi_msgs, http_post=mock_or_multi, thinking_enabled=False)
            self.assertEqual(r_multi.text, "Cached!")
            # Attempt 1 tried sys cache_control + trailing tools cache_control + penultimate msg cache_control + compacted wire args
            self.assertEqual(or_payloads[0]["tools"][-1]["cache_control"], {"type": "ephemeral"})
            self.assertEqual(or_payloads[0]["messages"][0]["content"][0]["cache_control"], {"type": "ephemeral"})
            self.assertEqual(or_payloads[0]["messages"][3]["content"][0]["cache_control"], {"type": "ephemeral"})
            self.assertEqual(or_payloads[0]["messages"][2]["tool_calls"][0]["function"]["arguments"], '{"path":"/a.txt"}')
            # Attempt 2 fell back cleanly from tools cache_control ONLY while preserving sys & msg breakpoints
            self.assertNotIn("cache_control", or_payloads[1]["tools"][-1])
            self.assertEqual(or_payloads[1]["messages"][0]["content"][0]["cache_control"], {"type": "ephemeral"})

            # Cohere: strips stale tool_plan on older assistant turns & compacts JSON tool outputs without mutating input
            co_sent: list[dict] = []

            def mock_co_multi(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                co_sent.append(payload)
                return {"message": {"content": [{"type": "text", "text": "Ready"}]}}

            co_msgs = [
                {"role": "system", "content": "sys"},
                {"role": "assistant", "tool_plan": "old plan", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{ "path" : "x" }'}}]},
                {"role": "tool", "tool_call_id": "c1", "content": '{ "ok" : true }'},
                {"role": "user", "content": "more"},
                {"role": "assistant", "tool_plan": "latest plan", "content": [{"type": "text", "text": "ok"}]},
            ]
            call_cohere("co_k", "command-a-03-2025", co_msgs, http_post=mock_co_multi, thinking_enabled=False)
            self.assertNotIn("tool_plan", co_sent[0]["messages"][1])
            self.assertEqual(co_sent[0]["messages"][1]["tool_calls"][0]["function"]["arguments"], '{"path":"x"}')
            self.assertEqual(co_sent[0]["messages"][2]["content"], '{"ok":true}')
            self.assertIn("tool_plan", co_sent[0]["messages"][4])
            self.assertIn("tool_plan", co_msgs[1])  # original caller history untouched

            # Gemini: slim {"t": ...} TOON wire wrapper inside run_ai_turn + preserved thoughtSignature
            ge_sent: list[dict] = []

            def mock_ge_turn(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                ge_sent.append(payload)
                if len(ge_sent) == 1:
                    return {
                        "candidates": [{
                            "content": {
                                "parts": [
                                    {"text": "hidden", "thought": True, "thoughtSignature": "SIG_KEEP"},
                                    {"functionCall": {"name": "discover_drives", "args": {}}},
                                ]
                            }
                        }]
                    }
                return {"candidates": [{"content": {"parts": [{"text": "All set!"}]}}]}

            cfg_ge = DysFuncConfig(
                provider="gemini",
                api_keys={"gemini": ["ge_k"]},
                models={"gemini": "gemini-2.5-flash"},
                default_workspace=str(self.tmp),
                cost_efficient_mode=True,
                permissions=AIPermissions(open=True, read=True, write=False, admin=False),
            )
            ge_hist: list[dict] = []
            run_ai_turn(
                cfg_ge,
                self.tmp,
                "check drives",
                [],
                ge_hist,
                Style(enabled=False),
                http_post=mock_ge_turn,
            )
            self.assertEqual(len(ge_sent), 2)
            fn_resp = ge_sent[1]["contents"][2]["parts"][0]["functionResponse"]["response"]
            fn_res = fn_resp.get("result", fn_resp)
            self.assertTrue("t" in fn_res or "ok" in fn_res)
            self.assertNotIn("toon", fn_res)
            self.assertEqual(ge_hist[1]["parts"][0]["thoughtSignature"], "SIG_KEEP")
        finally:
            reset_provider_compat_caches()

    def test_v401_mp3_player_core_tools_cohere_422_recovery_and_install_readme(self) -> None:
        import io
        from contextlib import redirect_stdout
        from dysfunc_cli.ai_agent import _ALL_TOOL_NAMES, _excluded_tools_for_cfg, run_ai_turn
        from dysfunc_cli.ai_providers import ProviderError
        from dysfunc_cli.ascii_art import Style
        from dysfunc_cli.config import AIPermissions, DysFuncConfig

        # 1. MP3 player prompts in Normal Mode always receive core navigation/inspection + music_audit schemas
        cfg_norm = DysFuncConfig(
            provider="groq",
            api_keys={"groq": ["gsk_test"]},
            models={"groq": "openai/gpt-oss-120b"},
            default_workspace=str(self.tmp),
            cost_efficient_mode=False,
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )
        for prompt in (
            "dude! lets check my MP3 Player, see what's up with it!",
            "can you check my mp3 player",
        ):
            active = set(_ALL_TOOL_NAMES) - _excluded_tools_for_cfg(cfg_norm, "openai/gpt-oss-120b", prompt)
            for req in ("discover_drives", "folder_tree", "scan_directory", "list_directory", "find_files", "read_file", "music_audit", "run_tool"):
                self.assertIn(req, active, f"Missing {req} for {prompt!r}")

        # 2. Cohere HTTP 422 HALLUCINATED_ALL_TOOL_CALLS auto-recovers silently by widening to permitted tools (never banned ones)
        cfg_co = DysFuncConfig(
            provider="cohere",
            api_keys={"cohere": ["co_k"]},
            models={"cohere": "command-a-plus-05-2026"},
            default_workspace=str(self.tmp),
            cost_efficient_mode=False,
            permissions=AIPermissions(open=True, read=True, write=False, admin=False),
        )
        co_payloads: list[dict] = []

        def fake_co_422(url: str, headers: dict, payload: dict, timeout: float) -> dict:
            co_payloads.append(payload)
            if len(co_payloads) == 1:
                raise ProviderError(
                    'HTTP 422: {"id":"123","message":"invalid request: tool calls must be valid - HALLUCINATED_ALL_TOOL_CALLS"}',
                    status_code=422,
                    category="bad_request",
                )
            return {"message": {"content": [{"type": "text", "text": "Recovered cleanly!"}]}}

        co_hist: list[dict] = []
        with redirect_stdout(io.StringIO()):
            reply, _ = run_ai_turn(
                cfg_co,
                self.tmp,
                "check my mp3 player and sort ideas",
                co_hist,
                [],
                Style(enabled=False),
                http_post=fake_co_422,
            )
        self.assertEqual(reply, "Recovered cleanly!")
        self.assertEqual(len(co_payloads), 2)
        widened_names = {t["function"]["name"] for t in co_payloads[1]["tools"]}
        self.assertIn("discover_drives", widened_names)
        self.assertNotIn("write_file", widened_names)
        self.assertNotIn("run_shell_command", widened_names)

        # 3. Unrecoverable Round-0 error cleanly rolls back dangling user message so history has no duplicate user turns
        def fake_co_always_fail(url: str, headers: dict, payload: dict, timeout: float) -> dict:
            raise ProviderError("HTTP 503: overloaded", status_code=503, category="server_outage")

        err_hist: list[dict] = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": [{"type": "text", "text": "hello"}]},
        ]
        with self.assertRaises(ProviderError), redirect_stdout(io.StringIO()):
            run_ai_turn(
                cfg_co,
                self.tmp,
                "this failed mid-turn",
                err_hist,
                [],
                Style(enabled=False),
                http_post=fake_co_always_fail,
            )
        self.assertEqual(len(err_hist), 3)
        self.assertEqual(err_hist[-1]["role"], "assistant")

        # 4. Installers copy README.md alongside CHANGELOG.md so read_docs(doc="readme") works on installed setups
        root = Path(__file__).resolve().parent.parent
        self.assertIn("README.md", (root / "install.sh").read_text(encoding="utf-8"))
        self.assertIn("README.md", (root / "install.ps1").read_text(encoding="utf-8"))


    def test_v402_groq_429_billing_url_retry_after_header_wrap_and_macos_custom_providers(self) -> None:
        from unittest.mock import patch

        from dysfunc_cli import __version__
        from dysfunc_cli.ai_agent import build_system_prompt
        from dysfunc_cli.ai_providers import QuotaExhaustedError, RateLimitError, _classify_http_error, _parse_retry_after
        from dysfunc_cli.ascii_art import Style, render_section_header
        from dysfunc_cli.config import AIPermissions, DysFuncConfig
        from dysfunc_cli.custom_providers import _get_config_dir

        self.assertEqual(__version__, "4.0.3")

        # 1. Groq HTTP 429 containing ".../settings/billing" upsell URL MUST classify as RateLimitError (NOT QuotaExhaustedError)
        groq_429_body = (
            '{"error":{"message":"Rate limit reached for model `openai/gpt-oss-120b` in organization `org_123` '
            'on tokens per minute (TPM): Limit 8000, Used 7900, Requested 1500. Please try again in 4.35s. '
            'Need more tokens? Upgrade to Dev Tier today at https://console.groq.com/settings/billing",'
            '"type":"tokens","code":"rate_limit_exceeded"}}'
        )
        err = _classify_http_error(429, groq_429_body, "Too Many Requests")
        self.assertIsInstance(err, RateLimitError)
        self.assertNotIsInstance(err, QuotaExhaustedError)
        self.assertEqual(err.category, "rate_limited")
        self.assertAlmostEqual(err.retry_after or 0.0, 4.35, places=2)
        self.assertIn("~4 seconds", err.suggestion)

        # Retry-After header & ms/min+sec formats
        self.assertAlmostEqual(_parse_retry_after("", headers={"Retry-After": "12"}) or 0.0, 12.0, places=2)
        self.assertAlmostEqual(_parse_retry_after("Please try again in 890ms.") or 0.0, 0.89, places=2)
        self.assertAlmostEqual(_parse_retry_after("Please try again in 1m12.5s.") or 0.0, 72.5, places=2)

        # HTTP 402 still classifies as QuotaExhaustedError
        self.assertIsInstance(_classify_http_error(402, "insufficient credits", "Payment Required"), QuotaExhaustedError)

        # 2. render_section_header wraps long subtitles cleanly instead of slicing "(DANGEROUS!)" mid-word
        long_sub = "Groq/openai/gpt-oss-120b · Open=ON, Read=ON, Write=ON, Admin=ON (DANGEROUS!)"
        rendered = render_section_header(Style(enabled=False), "DysFunction AI · by SimplStudios", long_sub)
        self.assertIn("(DANGEROUS!)", rendered)
        self.assertNotIn("Admin=ON (D │", rendered)
        lines = [ln for ln in rendered.splitlines() if ln.strip()]
        box_widths = {len(ln) for ln in lines}
        self.assertEqual(len(box_widths), 1, f"Unaligned box lines: {lines}")

        # 3. System prompt reference header explicitly reminds models to call unlisted tools via run_tool
        cfg = DysFuncConfig(
            provider="cohere",
            default_workspace=str(self.tmp),
            cost_efficient_mode=False,
            permissions=AIPermissions(open=True, read=True, write=True, admin=False),
        )
        sp = build_system_prompt(cfg, self.tmp, include_memory=False)
        self.assertIn("call via run_tool(name,args) if not in schemas", sp)

        # 4. custom_providers._get_config_dir() matches config.get_config_dir() on fresh macOS installs
        fake_home = self.tmp / "mac_home"
        fake_home.mkdir(parents=True, exist_ok=True)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            with (
                patch("dysfunc_cli.custom_providers.is_windows", return_value=False),
                patch("dysfunc_cli.custom_providers.is_macos", return_value=True),
                patch("dysfunc_cli.custom_providers.get_real_user_info", return_value=("u", fake_home, 501)),
            ):
                expected_mac = fake_home / "Library" / "Application Support" / "dysfunc"
                self.assertEqual(_get_config_dir(), expected_mac)

    def test_v402_undo_reminder_multi_edit_merge_and_end_to_end_flows(self) -> None:
        import ast
        import io
        import json
        import subprocess
        import sys
        import urllib.error
        import zipfile
        from contextlib import redirect_stdout
        from email.message import Message
        from unittest.mock import patch

        from dysfunc_cli.ai_agent import run_ai_session, run_ai_turn
        from dysfunc_cli.ai_providers import ProviderError, RateLimitError, default_http_post
        from dysfunc_cli.ai_tools import execute_tool
        from dysfunc_cli.ascii_art import Style
        from dysfunc_cli.config import AIPermissions, DysFuncConfig
        from dysfunc_cli.undo import UndoLog, redo_last_undo, rollback_last_run

        root_repo = Path(__file__).resolve().parent.parent
        dysfunc_bin = str(root_repo / "dysfunc")

        # 1. Zero Python 3.8-3.11 incompatible backslashes inside f-string expressions
        for py in sorted((root_repo / "dysfunc_cli").rglob("*.py")) + [root_repo / "dysfunc"]:
            src = py.read_text(encoding="utf-8")
            src_lines = src.splitlines()
            tree = ast.parse(src, filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.JoinedStr):
                    for val in node.values:
                        if isinstance(val, ast.FormattedValue):
                            v = val.value
                            l1, l2 = getattr(v, "lineno", 0), getattr(v, "end_lineno", 0)
                            c1, c2 = getattr(v, "col_offset", 0), getattr(v, "end_col_offset", 0)
                            if l1 and l2 and l1 == l2:
                                seg = src_lines[l1 - 1].encode("utf-8")[c1:c2].decode("utf-8", errors="ignore")
                            elif l1 and l2:
                                seg = "\n".join(src_lines[l1 - 1 : l2])
                            else:
                                seg = ""
                            self.assertNotIn("\\", seg, f"Python <3.12 f-string backslash in {py}:{l1}: {seg}")

        old_cfg = os.environ.get("DYSFUNC_CONFIG_DIR")
        os.environ["DYSFUNC_CONFIG_DIR"] = str(self.tmp / "cfg_e2e_v402")
        try:
            ws = self.tmp / "ws_e2e"
            ws.mkdir()
            existing = ws / "notes.txt"
            existing.write_text("original line\n", encoding="utf-8")
            trash_me = ws / "old.tmp"
            trash_me.write_text("bye", encoding="utf-8")
            empty_sub = ws / "empty_dir"
            empty_sub.mkdir()
            music_dir = ws / "songs"
            music_dir.mkdir()
            (music_dir / "01_track.mp3").write_bytes(b"ID3" + b"\x00" * 64)
            (music_dir / "02_track.mp3").write_bytes(b"ID3" + b"\x00" * 64)

            cfg = DysFuncConfig(
                provider="groq",
                models={"groq": "openai/gpt-oss-120b"},
                api_keys={"groq": ["gsk_fake"]},
                default_workspace=str(ws),
                permissions=AIPermissions(open=True, read=True, write=True, admin=True),
                cost_efficient_mode=False,
            )

            # 2. Multi-edit AI turn merges all 5 mutations, prints exact undo commands, and REAL subprocess undo/redo restores everything
            step = {"i": 0}

            def fake_groq(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                step["i"] += 1
                if step["i"] == 1:
                    return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": str(ws / "new1.txt"), "content": "hello"})}},
                        {"id": "c2", "type": "function", "function": {"name": "edit_file", "arguments": json.dumps({"path": str(existing), "old_text": "original", "new_text": "updated"})}},
                        {"id": "c3", "type": "function", "function": {"name": "delete_files", "arguments": json.dumps({"paths": [str(trash_me)], "root": str(ws)})}},
                    ]}}]}
                if step["i"] == 2:
                    return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
                        {"id": "c4", "type": "function", "function": {"name": "prune_empty_dirs", "arguments": json.dumps({"path": str(ws)})}},
                        {"id": "c5", "type": "function", "function": {"name": "create_playlist", "arguments": json.dumps({"path": str(ws)})}},
                    ]}}]}
                return {"choices": [{"message": {"role": "assistant", "content": "Done!"}}]}

            buf = io.StringIO()
            with redirect_stdout(buf):
                run_ai_turn(cfg, ws, "write edit and clean my folder", [], [], Style(enabled=False), http_post=fake_groq, openai_messages=[])
            out = buf.getvalue()
            self.assertIn("Saved 5 undoable changes", out)
            self.assertIn("/undo", out)
            self.assertIn(f'dysfunc undo "{ws.resolve()}"', out)

            r_undo = subprocess.run([sys.executable, dysfunc_bin, "undo", str(ws), "-y"], capture_output=True, text=True, env={**os.environ, "NO_COLOR": "1"})
            self.assertEqual(r_undo.returncode, 0, r_undo.stderr)
            self.assertFalse((ws / "new1.txt").exists())
            self.assertEqual(existing.read_text(encoding="utf-8"), "original line\n")
            self.assertTrue(trash_me.exists())
            self.assertTrue(empty_sub.exists())
            self.assertFalse((music_dir / "playlist.m3u").exists())

            r_redo = subprocess.run([sys.executable, dysfunc_bin, "redo", str(ws), "-y"], capture_output=True, text=True, env={**os.environ, "NO_COLOR": "1"})
            self.assertEqual(r_redo.returncode, 0, r_redo.stderr)
            self.assertTrue((ws / "new1.txt").exists())
            self.assertEqual(existing.read_text(encoding="utf-8"), "updated line\n")
            self.assertFalse(trash_me.exists())
            self.assertFalse(empty_sub.exists())
            self.assertTrue((music_dir / "playlist.m3u").exists())

            # 3. Same-file create -> edit -> patch merges cleanly and rolls back LIFO to absent, then redoes
            seq_roots: set[Path] = set()
            r1, _ = execute_tool("write_file", {"path": str(ws / "seq.txt"), "content": "v1"}, cfg, undo_merge_roots=seq_roots)
            r2, _ = execute_tool("edit_file", {"path": str(ws / "seq.txt"), "old_text": "v1", "new_text": "v2"}, cfg, undo_merge_roots=seq_roots)
            r3, _ = execute_tool("patch_file", {"path": str(ws / "seq.txt"), "append": " v3"}, cfg, undo_merge_roots=seq_roots)
            self.assertEqual((r1["undo_count"], r2["undo_count"], r3["undo_count"]), (1, 2, 3))
            self.assertEqual(rollback_last_run(ws).restored, 3)
            self.assertFalse((ws / "seq.txt").exists())
            self.assertEqual(redo_last_undo(ws).restored, 3)
            self.assertEqual((ws / "seq.txt").read_text(encoding="utf-8"), "v2 v3")

            # 4. extract_archive records undo receipt and blocks zip-slip
            zpath = self.tmp / "pack.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("from_zip.txt", "unzipped!")
            ext_dir = self.tmp / "ext_undo"
            r_ex, _ = execute_tool("extract_archive", {"archive_path": str(zpath), "dest_dir": str(ext_dir)}, cfg)
            self.assertTrue(r_ex["ok"])
            self.assertEqual(r_ex.get("undo_root"), str(ext_dir.resolve()))
            self.assertEqual(rollback_last_run(ext_dir).restored, 1)
            self.assertFalse((ext_dir / "from_zip.txt").exists())

            # 5. Mid-turn HTTP 429 AFTER editing files still prints undo reminder & parses Retry-After
            class _FakeResp:
                def __init__(self, obj: dict) -> None:
                    self._b = json.dumps(obj).encode("utf-8")

                def read(self) -> bytes:
                    return self._b

                def __enter__(self) -> "_FakeResp":
                    return self

                def __exit__(self, *a: object) -> bool:
                    return False

            p_step = {"i": 0}

            def fake_urlopen_429(req: object, timeout: float = 90.0) -> _FakeResp:
                p_step["i"] += 1
                if p_step["i"] == 1:
                    return _FakeResp({"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
                        {"id": "p1", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": str(ws / "partial.txt"), "content": "saved"})}}
                    ]}}]})
                hdrs = Message()
                hdrs["Retry-After"] = "6"
                body = b'{"error":{"message":"Rate limit reached on tokens per minute. Please try again in 6.2s. Upgrade at https://console.groq.com/settings/billing","code":"rate_limit_exceeded"}}'
                raise urllib.error.HTTPError(getattr(req, "full_url", "https://api.groq.com"), 429, "Too Many Requests", hdrs, io.BytesIO(body))

            buf_p = io.StringIO()
            with patch("urllib.request.urlopen", side_effect=fake_urlopen_429), redirect_stdout(buf_p):
                with self.assertRaises(RateLimitError) as cm:
                    run_ai_turn(cfg, ws, "write partial.txt", [], [], Style(enabled=False), http_post=default_http_post, openai_messages=[])
            self.assertEqual(cm.exception.retry_after, 6.0)
            self.assertIn("Saved 1 undoable change", buf_p.getvalue())

            # 6. Permanent delete warns honestly ("cannot be undone")
            perm_f = ws / "perm_bye.txt"
            perm_f.write_text("gone", encoding="utf-8")
            pd_step = {"i": 0}

            def fake_perm(url: str, headers: dict, payload: dict, timeout: float) -> dict:
                pd_step["i"] += 1
                if pd_step["i"] == 1:
                    return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
                        {"id": "d1", "type": "function", "function": {"name": "delete_files", "arguments": json.dumps({"paths": [str(perm_f)], "permanent": True})}}
                    ]}}]}
                return {"choices": [{"message": {"role": "assistant", "content": "Deleted."}}]}

            buf_pd = io.StringIO()
            with redirect_stdout(buf_pd):
                run_ai_turn(cfg, ws, "permanently delete perm_bye.txt", [], [], Style(enabled=False), http_post=fake_perm, openai_messages=[])
            self.assertIn("cannot be undone", buf_pd.getvalue())
            self.assertNotIn("undoable change", buf_pd.getvalue())

            # 7. Interactive run_ai_session /undo & /redo target USB outside cwd after Cohere 422 recovery
            usb = self.tmp / "usb_drive"
            usb.mkdir()
            cfg_co = DysFuncConfig(
                provider="cohere",
                models={"cohere": "command-a-plus-05-2026"},
                api_keys={"cohere": ["co-fake"]},
                default_workspace=str(ws),
                permissions=AIPermissions(open=True, read=True, write=True, admin=False),
            )
            co_step = {"i": 0}

            def fake_co_url(req: object, timeout: float = 90.0) -> _FakeResp:
                co_step["i"] += 1
                if co_step["i"] == 1:
                    raise urllib.error.HTTPError(getattr(req, "full_url", "https://api.cohere.com"), 422, "Unprocessable Entity", Message(), io.BytesIO(b'{"message":"model hallucinated all tool calls"}'))
                if co_step["i"] == 2:
                    return _FakeResp({"message": {"role": "assistant", "tool_calls": [
                        {"id": "t1", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": str(usb / "notes.txt"), "content": "mp3"})}}
                    ]}})
                return _FakeResp({"message": {"role": "assistant", "content": [{"type": "text", "text": "Saved!"}]}})

            inputs = iter([f"save notes.txt in {usb}", "/undo", "/redo", "/end_convo"])
            buf_s = io.StringIO()
            with (
                patch("dysfunc_cli.ai_agent.load_config", return_value=cfg_co),
                patch("dysfunc_cli.ai_agent.ensure_ai_ready", return_value=True),
                patch("dysfunc_cli.ai_agent.confirm", return_value=True),
                patch("dysfunc_cli.ai_agent._read_chat_input", side_effect=lambda _: next(inputs)),
                patch("urllib.request.urlopen", side_effect=fake_co_url),
                redirect_stdout(buf_s),
            ):
                self.assertEqual(run_ai_session(Style(enabled=False), target_path=ws), 0)
            self.assertIn(f"Undid 1 item(s) in {usb.resolve()}", buf_s.getvalue())
            self.assertIn(f"Redid 1 item(s) in {usb.resolve()}", buf_s.getvalue())
            self.assertTrue((usb / "notes.txt").exists())

            # 8. Manual Mode UndoLog.save() default does NOT merge existing manifests
            man = self.tmp / "manual_undo"
            man.mkdir()
            u1 = UndoLog(root=man)
            u1.record_create(man / "a.txt", 1)
            u1.save(retention_days=3)
            u2 = UndoLog(root=man)
            u2.record_create(man / "b.txt", 1)
            u2.save(retention_days=3)
            data_m = json.loads((man / ".dysfunc-undo.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data_m["actions"]), 1)
            self.assertTrue(data_m["actions"][0]["dst"].endswith("b.txt"))
        finally:
            if old_cfg is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_cfg


    def test_v402_ai_command_anti_hallucination_guards(self) -> None:
        import io
        import json
        import re
        import subprocess
        import sys
        from contextlib import redirect_stdout
        from pathlib import Path
        from unittest.mock import patch

        from dysfunc_cli.ai_agent import (
            _KNOWN_SLASH_COMMANDS,
            _find_fake_commands_in_reply,
            build_system_prompt,
            run_ai_session,
            run_ai_turn,
        )
        from dysfunc_cli.ai_providers import AIResponse
        from dysfunc_cli.ai_tools import ECO_PRUNED_TOOLS, execute_tool
        from dysfunc_cli.ascii_art import Style
        from dysfunc_cli.commands import SUBCOMMANDS
        from dysfunc_cli.config import AIPermissions, DysFuncConfig

        # 1. Zero drift between handled slash commands in run_ai_session and _KNOWN_SLASH_COMMANDS
        ai_src = Path("dysfunc_cli/ai_agent.py").read_text(encoding="utf-8")
        sec = ai_src[ai_src.find("def run_ai_session"):]
        handled: set[str] = set()
        for line in sec.splitlines():
            if "cmd ==" in line or "cmd in (" in line:
                handled.update(re.findall(r'"(/[a-z_]+)"', line))
        self.assertEqual(handled, set(_KNOWN_SLASH_COMMANDS))

        # 2. Zero invalid `dysfunc <subcmd>` references across code & docs
        valid_sub = set(SUBCOMMANDS.keys()) | {"manual", "wizard"}
        for doc_p in ("dysfunc_cli/ai_agent.py", "dysfunc_cli/ai_skills.py", "dysfunc_cli/ai_tools.py", "docs/AI_GUIDE.md", "docs/TUTORIAL.md", "README.md"):
            txt = Path(doc_p).read_text(encoding="utf-8")
            for m in re.finditer(r"`dysfunc\s+([a-z][a-z0-9_-]*)(?:\s[^`]*)?`", txt):
                self.assertIn(m.group(1), valid_sub, f"Invalid CLI ref {m.group(0)} in {doc_p}")

        # 3. Direct & run_tool hallucinated tool calls return ok=False + permission-safe did_you_mean
        cfg_full = DysFuncConfig(
            provider="groq",
            api_keys={"groq": ["g1"]},
            models={"groq": "openai/gpt-oss-120b"},
            permissions=AIPermissions(open=True, read=True, write=True, admin=True),
        )
        r_ren, _ = execute_tool("rename_file", {"src": "a", "dst": "b"}, cfg_full)
        self.assertFalse(r_ren["ok"])
        self.assertIn("move_or_copy", r_ren["did_you_mean"])
        self.assertIn("list_directory", r_ren["available"])

        r_bash, _ = execute_tool("bash", {"command": "echo hi"}, cfg_full)
        self.assertFalse(r_bash["ok"])
        self.assertIn("run_shell_command", r_bash["did_you_mean"])

        r_rt_ls, _ = execute_tool("run_tool", {"name": "list_files", "args": {}}, cfg_full)
        self.assertFalse(r_rt_ls["ok"])
        self.assertIn("list_directory", r_rt_ls["did_you_mean"])

        # Strict permission filtering: NEVER suggest OFF-permission tools
        cfg_ro = DysFuncConfig(
            provider="groq",
            api_keys={"groq": ["g1"]},
            models={"groq": "openai/gpt-oss-120b"},
            permissions=AIPermissions(open=False, read=True, write=False, admin=False),
        )
        r_ro_bash, _ = execute_tool("bash", {"command": "ls"}, cfg_ro)
        self.assertFalse(r_ro_bash["ok"])
        self.assertNotIn("run_shell_command", r_ro_bash.get("did_you_mean", []))
        self.assertNotIn("run_shell_command", r_ro_bash["available"])
        r_ro_del, _ = execute_tool("run_tool", {"name": "delete_folder", "args": {}}, cfg_ro)
        self.assertFalse(r_ro_del["ok"])
        self.assertNotIn("delete_files", r_ro_del.get("did_you_mean", []))

        # Eco mode filtering: NEVER suggest Eco-pruned tools
        cfg_eco = DysFuncConfig(
            provider="groq",
            api_keys={"groq": ["g1"]},
            models={"groq": "openai/gpt-oss-120b"},
            cost_efficient_mode=True,
            permissions=AIPermissions(open=True, read=True, write=True, admin=True),
        )
        r_eco_du, _ = execute_tool("run_tool", {"name": "diff_file", "args": {}}, cfg_eco)
        self.assertFalse(r_eco_du["ok"])
        for p_tool in ECO_PRUNED_TOOLS:
            self.assertNotIn(p_tool, r_eco_du["available"])
            self.assertNotIn(p_tool, r_eco_du.get("did_you_mean", []))

        # 4. System prompt grounds against invented commands and Eco stays well under 1650 chars
        sp_n = build_system_prompt(cfg_full, self.tmp, include_memory=False)
        sp_e = build_system_prompt(cfg_eco, self.tmp, include_memory=False)
        self.assertIn("Never invent /slash, dysfunc, or tool names", sp_n)
        self.assertIn("No fake /cmd, dysfunc, or tool names", sp_e)
        self.assertLess(len(sp_e), 1650)

        # 5. _find_fake_commands_in_reply catches fake commands with ZERO false positives on valid cmds/paths/URLs
        bad_reply = (
            "Try `/rollback`, `/models`, `dysfunc clean`, `$ dysfunc rollback`, or:\n"
            "```bash\ndysfunc dedupe ~/Music\n```\n"
        )
        found = dict(_find_fake_commands_in_reply(bad_reply))
        self.assertEqual(found.get("/rollback"), "/undo")
        self.assertEqual(found.get("/models"), "/model")
        self.assertEqual(found.get("dysfunc clean"), "dysfunc check")
        self.assertEqual(found.get("dysfunc rollback"), "dysfunc undo")
        self.assertEqual(found.get("dysfunc dedupe"), "dysfunc dupes")

        good_reply = (
            "DysFunc is great! Use `/undo` or `dysfunc undo \"/tmp/demo\"` or `/help`. "
            "Check `/home/user/Music`, `/tmp`, `https://api.groq.com/openai/v1/models`, and `dysfunc manual`.\n"
            "```python\npath = '/not_a_cmd'\n```\n"
            "```bash\ndysfunc check ~/Downloads --dry-run\n```\n"
        )
        self.assertEqual(_find_fake_commands_in_reply(good_reply), [])

        # End-to-end run_ai_turn prints the made-up command warning notice below the AI reply
        buf_turn = io.StringIO()
        with (
            patch("dysfunc_cli.ai_agent._dispatch_provider_call", return_value=AIResponse(text="Just run `/rollback` or `dysfunc clean`!")),
            redirect_stdout(buf_turn),
        ):
            run_ai_turn(
                cfg_full,
                self.tmp,
                "how do I undo?",
                [],
                [],
                Style(enabled=False),
                openai_messages=[],
            )
        out_t = buf_turn.getvalue()
        self.assertIn("made-up command(s) spotted above", out_t)
        self.assertIn("/rollback", out_t)
        self.assertIn("/undo", out_t)
        self.assertIn("dysfunc clean", out_t)
        self.assertIn("dysfunc check", out_t)

        # 6. Interactive session blocks fake /slash commands (never calls AI), while real paths pass through
        ai_calls: list[str] = []

        def fake_dispatch(cfg, *args, **kwargs):
            ai_calls.append("called")
            return AIResponse(text="Got your path!")

        real_dir = self.tmp / "real_folder"
        real_dir.mkdir()
        inputs = iter(["/models", "/rollback", str(real_dir), "/end_convo"])
        buf_sess = io.StringIO()
        with (
            patch("dysfunc_cli.ai_agent.load_config", return_value=cfg_full),
            patch("dysfunc_cli.ai_agent.ensure_ai_ready", return_value=True),
            patch("dysfunc_cli.ai_agent.confirm", return_value=True),
            patch("dysfunc_cli.ai_agent._read_chat_input", side_effect=lambda _: next(inputs)),
            patch("dysfunc_cli.ai_agent._dispatch_provider_call", side_effect=fake_dispatch),
            redirect_stdout(buf_sess),
        ):
            self.assertEqual(run_ai_session(Style(enabled=False), target_path=self.tmp), 0)
        s_out = buf_sess.getvalue()
        self.assertIn("Unknown command '/models'. Did you mean '/model'?", s_out)
        self.assertIn("Unknown command '/rollback'.", s_out)
        self.assertEqual(len(ai_calls), 1)

        # 7. Real subprocess check for unknown `dysfunc` subcommands (exit 2 + close-match hint)
        p_typo = subprocess.run([sys.executable, "-m", "dysfunc_cli", "chek"], capture_output=True, text=True)
        self.assertEqual(p_typo.returncode, 2)
        self.assertIn("Unknown command 'chek'", p_typo.stderr)
        self.assertIn("dysfunc check", p_typo.stderr)
        p_bogus = subprocess.run([sys.executable, "-m", "dysfunc_cli", "boguscmd999"], capture_output=True, text=True)
        self.assertEqual(p_bogus.returncode, 2)
        self.assertIn("Unknown command 'boguscmd999'", p_bogus.stderr)


    def test_v402_user_update_choice_eco_10s_tavily_cache_cf_clef_and_antispam(self) -> None:
        import io
        import json
        import os
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from dysfunc_cli.ai_agent import build_system_prompt, manage_tavily_key_interactive, run_ai_turn
        from dysfunc_cli.ai_providers import _classify_http_error, fetch_models
        from dysfunc_cli.ascii_art import Style
        from dysfunc_cli.config import AIPermissions, DysFuncConfig, load_config, save_config
        from dysfunc_cli.ui import MenuItem
        from dysfunc_cli.updater import UpdateCheckResult, maybe_auto_update_on_start
        from dysfunc_cli.web_search import clear_search_cache, inspect_site, tavily_search

        old_cfg_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        cfg_dir = self.tmp / "cfg_v402_u"
        os.environ["DYSFUNC_CONFIG_DIR"] = str(cfg_dir)
        try:
            # 1. Updates are opt-in (never forced by default!) & respect skipped_version
            cfg_def = DysFuncConfig()
            self.assertFalse(cfg_def.auto_update)
            with (
                redirect_stdout(io.StringIO()),
                patch.dict(os.environ, {}, clear=False),
                patch("sys.stdin.isatty", return_value=True),
                patch("sys.stdout.isatty", return_value=True),
                patch("dysfunc_cli.updater.check_for_update", return_value=UpdateCheckResult(checked=True, current_version="4.0.3", latest_version="4.1.0", update_available=True)),
                patch("dysfunc_cli.updater.perform_update") as mock_upd,
                patch("dysfunc_cli.ui.select_menu", return_value=MenuItem("skip_ver", "Skip")),
            ):
                os.environ.pop("DYSFUNC_NO_UPDATE_CHECK", None)
                self.assertFalse(maybe_auto_update_on_start(cfg_def, Style(enabled=False)))
                mock_upd.assert_not_called()
            self.assertEqual(cfg_def.skipped_version, "4.1.0")
            # Next check with skipped_version stays completely silent and never prompts
            with (
                patch("sys.stdin.isatty", return_value=True),
                patch("sys.stdout.isatty", return_value=True),
                patch("dysfunc_cli.updater.check_for_update", return_value=UpdateCheckResult(checked=True, current_version="4.0.3", latest_version="4.1.0", update_available=True)),
                patch("dysfunc_cli.ui.select_menu") as mock_menu,
            ):
                self.assertFalse(maybe_auto_update_on_start(cfg_def, Style(enabled=False)))
                mock_menu.assert_not_called()

            # 2. Eco mode: 10s coffee break ONLY on big requests (>=4 calls) + explicit anti-overspeak prompt
            cfg_eco = DysFuncConfig(
                provider="groq",
                api_keys={"groq": ["g1"]},
                models={"groq": "openai/gpt-oss-120b"},
                cost_efficient_mode=True,
                permissions=AIPermissions(open=True, read=True, write=True, admin=True),
            )
            sp_eco = build_system_prompt(cfg_eco, self.tmp, include_memory=False)
            self.assertIn("don't oversay/overspeak", sp_eco)
            self.assertIn("no spam/repeats", sp_eco)
            self.assertLess(len(sp_eco), 1650)

            dirs = [self.tmp / f"big{i}" for i in range(4)]
            for d in dirs:
                d.mkdir()
            slept_big: list[float] = []
            calls_big = {"i": 0}

            def big_post(url, headers, payload, timeout):
                calls_big["i"] += 1
                if calls_big["i"] == 1:
                    return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                        {"id": f"b{i}", "type": "function", "function": {"name": "list_directory", "arguments": json.dumps({"path": str(d)})}}
                        for i, d in enumerate(dirs)
                    ]}}]}
                return {"choices": [{"message": {"role": "assistant", "content": "Done."}}]}

            buf_big = io.StringIO()
            with redirect_stdout(buf_big):
                run_ai_turn(cfg_eco, self.tmp, "scan 4 dirs", [], [], Style(enabled=False), http_post=big_post, openai_messages=[], sleep_fn=slept_big.append)
            self.assertEqual(sum(slept_big), 10.0)
            self.assertIn("waiting 10s", buf_big.getvalue())

            # 3. Versatile Tavily save (strips ANSI/Bearer, verifies reload) + corrupt config backup
            cfg_save = DysFuncConfig(provider="groq", api_keys={"groq": ["g1"]})
            save_config(cfg_save)
            buf_tav = io.StringIO()
            with (
                patch("dysfunc_cli.ai_agent.select_menu", return_value=MenuItem("set", "Set")),
                patch("dysfunc_cli.ai_agent._prompt_secret", return_value="\x1b[200~Bearer tvly-clean12345\x1b[201~\n"),
                redirect_stdout(buf_tav),
            ):
                manage_tavily_key_interactive(cfg_save, Style(enabled=False))
            reloaded = load_config()
            self.assertEqual(reloaded.tavily_api_key, "tvly-clean12345")
            self.assertIn("Saved Tavily API key securely", buf_tav.getvalue())

            # Corrupt config.json is backed up to .bak instead of silently erased
            cfg_path = cfg_dir / "config.json"
            cfg_path.write_text("{broken json", encoding="utf-8")
            _ = load_config()
            self.assertTrue((cfg_dir / "config.json.bak").exists())

            # 4. Persistent search & site knowledge cache saves API calls and tokens
            clear_search_cache()
            post_hits = {"n": 0}

            def fake_tav(url, headers, payload, timeout):
                post_hits["n"] += 1
                return {"answer": "Cached answer!", "results": [{"title": "Doc", "url": "https://example.com", "content": "Hello cache"}]}

            r1 = tavily_search(api_key="tvly-k", query="dysfunc cache test", http_post=fake_tav)
            r2 = tavily_search(api_key="tvly-k", query="DysFunc Cache Test", http_post=fake_tav)
            self.assertTrue(r1["ok"] and not r1.get("cached"))
            self.assertTrue(r2["ok"] and r2.get("cached"))
            self.assertEqual(post_hits["n"], 1)

            get_hits = {"n": 0}

            def fake_site(url, headers, timeout):
                get_hits["n"] += 1
                return ("<html><title>Hi</title><body><p>Cached page body</p></body></html>", "text/html")

            s1 = inspect_site("https://example.com/page", http_get_raw=fake_site)
            s2 = inspect_site("https://example.com/page", http_get_raw=fake_site)
            self.assertTrue(s1["ok"] and not s1.get("cached"))
            self.assertTrue(s2["ok"] and s2.get("cached"))
            self.assertEqual(get_hits["n"], 1)

            # 5. Cloudflare non-chat model filter (@cf/cloudflare/clef-2) + code 5006 diagnosis
            err_5006 = _classify_http_error(
                400,
                '{"errors":[{"message":"AiError: Bad input: Error: required properties at \'/\' are \'model,state,questions\'","code":5006}],"success":false}',
                "Bad Request",
            )
            self.assertEqual(err_5006.category, "non_chat_model")
            self.assertIn("chat model", err_5006.cause.lower())
            self.assertIn("/model", err_5006.suggestion)

            def fake_cf_models(url, headers, timeout):
                return {"success": True, "result": [
                    {"name": "@cf/cloudflare/clef-2", "task": {"name": "Text Generation"}},
                    {"name": "@cf/baai/bge-large-en-v1.5", "task": {"name": "Text Embeddings"}},
                    {"name": "@cf/meta/llama-3.3-70b-instruct-fp8-fast", "task": {"name": "Text Generation"}, "properties": [{"property_id": "function_calling", "value": "true"}]},
                ]}

            cf_list = fetch_models("cloudflare", api_key="cfut_x", account_id="a" * 32, http_get=fake_cf_models)
            cf_ids = [m[0] for m in cf_list]
            self.assertNotIn("@cf/cloudflare/clef-2", cf_ids)
            self.assertNotIn("@cf/baai/bge-large-en-v1.5", cf_ids)
            self.assertIn("@cf/meta/llama-3.3-70b-instruct-fp8-fast", cf_ids)

            # 6. Cross-provider anti-spam brake stops Cohere/all providers repeating identical calls!
            cfg_co = DysFuncConfig(
                provider="cohere",
                api_keys={"cohere": ["c1"]},
                models={"cohere": "command-a"},
                permissions=AIPermissions(open=True, read=True, write=True, admin=True),
            )
            co_rounds = {"n": 0}

            def spam_cohere(url, headers, payload, timeout):
                co_rounds["n"] += 1
                return {"message": {"role": "assistant", "tool_calls": [
                    {"id": f"s{co_rounds['n']}", "type": "function", "function": {"name": "list_directory", "arguments": json.dumps({"path": str(self.tmp)})}}
                ]}}

            buf_sp = io.StringIO()
            with redirect_stdout(buf_sp):
                run_ai_turn(cfg_co, self.tmp, "check folder", [], [], Style(enabled=False), http_post=spam_cohere, openai_messages=[])
            self.assertEqual(co_rounds["n"], 3)
            self.assertIn("Stopped repeated tool spam", buf_sp.getvalue())
        finally:
            if old_cfg_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_cfg_env


    def test_v402_deep_audit_edge_cases_and_regressions(self) -> None:
        import io
        import json
        import os
        import time
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from dysfunc_cli.ai_agent import _render_search_card, _render_site_card, run_ai_turn
        from dysfunc_cli.ai_providers import ProviderError, call_openai_compat, fetch_models
        from dysfunc_cli.ascii_art import Style
        from dysfunc_cli.config import AIPermissions, DysFuncConfig, load_config, save_config
        from dysfunc_cli.updater import UpdateCheckResult, maybe_auto_update_on_start
        from dysfunc_cli.web_search import clear_search_cache, inspect_site

        old_cfg_env = os.environ.get("DYSFUNC_CONFIG_DIR")
        cfg_dir = self.tmp / "cfg_v402_audit"
        os.environ["DYSFUNC_CONFIG_DIR"] = str(cfg_dir)
        try:
            # 1. Legacy config.json with auto_update=true (without auto_update_opt_in) never forces updates
            legacy_cfg = DysFuncConfig.from_dict({"auto_update": True, "check_updates": True})
            self.assertFalse(legacy_cfg.auto_update)
            self.assertFalse(legacy_cfg.auto_update_opt_in)
            opted_cfg = DysFuncConfig(auto_update=True, auto_update_opt_in=True, check_updates=True)
            save_config(opted_cfg)
            reloaded_opt = load_config()
            self.assertTrue(reloaded_opt.auto_update)
            self.assertTrue(reloaded_opt.auto_update_opt_in)

            # 2. Stale primary config must NOT shadow a newer fallback config
            dir_old = self.tmp / "cfg_old_primary"
            dir_new = self.tmp / "cfg_new_fallback"
            dir_old.mkdir()
            dir_new.mkdir()
            old_file = dir_old / "config.json"
            new_file = dir_new / "config.json"
            old_file.write_text(json.dumps({"tavily_api_key": "old-key"}), encoding="utf-8")
            new_file.write_text(json.dumps({"tavily_api_key": "new-key"}), encoding="utf-8")
            now_s = time.time()
            os.utime(old_file, (now_s - 60, now_s - 60))
            os.utime(new_file, (now_s, now_s))
            with patch("dysfunc_cli.config._get_config_fallback_dirs", return_value=[dir_old, dir_new]):
                self.assertEqual(load_config().tavily_api_key, "new-key")

            # 3. Read-only config dir does not crash rotate_api_key() or auto_save_active_key()
            cfg_ro = DysFuncConfig(provider="groq", api_keys={"groq": ["k1", "k2"]})
            with patch("dysfunc_cli.config.save_config", side_effect=OSError("read-only")):
                rotated = cfg_ro.rotate_api_key("groq", exhausted_keys={"k1"})
                self.assertIsNotNone(rotated)
                self.assertEqual(rotated[0], "k2")
                with patch.dict(os.environ, {"GROQ_API_KEY": "env-k3"}, clear=False):
                    # Honestly returns False when disk write fails, while keeping key usable in memory
                    self.assertFalse(cfg_ro.auto_save_active_key())
                    self.assertIn("env-k3", cfg_ro.api_keys["groq"])

            # 4. Piped stdout (isatty=False) must NOT trigger interactive update menu
            with (
                patch("sys.stdin.isatty", return_value=True),
                patch("sys.stdout.isatty", return_value=False),
                patch("dysfunc_cli.updater.check_for_update", return_value=UpdateCheckResult(checked=True, current_version="4.0.3", latest_version="4.2.0", update_available=True)),
                patch("dysfunc_cli.ui.select_menu") as mock_menu,
            ):
                os.environ.pop("DYSFUNC_NO_UPDATE_CHECK", None)
                self.assertFalse(maybe_auto_update_on_start(DysFuncConfig(), Style(enabled=False)))
                mock_menu.assert_not_called()

            # 5. Anti-spam: canonicalizes trailing slash / key order / whitespace, allows post-edit re-verify, brakes mixed spam
            cfg_t = DysFuncConfig(
                provider="groq",
                api_keys={"groq": ["g1"]},
                models={"groq": "openai/gpt-oss-120b"},
                permissions=AIPermissions(open=True, read=True, write=True, admin=True),
            )
            work = self.tmp / "verify_dir"
            work.mkdir()
            verify_step = {"i": 0}
            seen_created: list[str] = []

            def post_edit_verify(url, headers, payload, timeout):
                verify_step["i"] += 1
                if verify_step["i"] == 1:
                    # First list_directory with trailing slash
                    return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                        {"id": "v1", "type": "function", "function": {"name": "list_directory", "arguments": json.dumps({"path": str(work) + "/"})}}
                    ]}}]}
                if verify_step["i"] == 2:
                    # Repeat same call with different key order & no trailing slash -> MUST dedup
                    return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                        {"id": "v2", "type": "function", "function": {"name": "list_directory", "arguments": json.dumps({"path": str(work)})}}
                    ]}}]}
                if verify_step["i"] == 3:
                    # Mutating write_file must clear read cache so re-listing succeeds!
                    return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                        {"id": "v3", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": str(work / "note.txt"), "content": "hi"})}}
                    ]}}]}
                if verify_step["i"] == 4:
                    # Post-edit re-verify list_directory -> MUST succeed (not deduped!)
                    return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                        {"id": "v4", "type": "function", "function": {"name": "list_directory", "arguments": json.dumps({"path": str(work)})}}
                    ]}}]}
                seen_created.append(json.dumps(payload["messages"][-1]))
                return {"choices": [{"message": {"role": "assistant", "content": "Verified note.txt exists."}}]}

            buf_v = io.StringIO()
            with redirect_stdout(buf_v):
                out_v, _ = run_ai_turn(cfg_t, work, "create note and verify", [], [], Style(enabled=False), http_post=post_edit_verify, openai_messages=[])
            self.assertEqual(out_v, "Verified note.txt exists.")
            self.assertTrue(seen_created and "note.txt" in seen_created[0] and "deduped" not in seen_created[0])

            # 5b. Canonicalizes command whitespace & key order in anti-spam signature
            ws_step = {"i": 0}
            def ws_spam(url, headers, payload, timeout):
                ws_step["i"] += 1
                cmd = "echo   hi" if ws_step["i"] % 2 == 1 else "echo hi"
                args = '{"path":"' + str(work) + '","command":"' + cmd + '"}' if ws_step["i"] == 1 else '{"command":"' + cmd + '","path":"' + str(work) + '/"}'
                return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                    {"id": f"w{ws_step['i']}", "type": "function", "function": {"name": "run_shell_command", "arguments": args}}
                ]}}]}
            buf_ws = io.StringIO()
            with redirect_stdout(buf_ws):
                run_ai_turn(cfg_t, work, "run echo", [], [], Style(enabled=False), http_post=ws_spam, openai_messages=[])
            self.assertEqual(ws_step["i"], 3)
            self.assertIn("Stopped repeated tool spam", buf_ws.getvalue())

            # 5c. Mixed-spam brake: 1 repeated call + 1 new call each round still trips total_spam_hits >= 6
            mix_step = {"i": 0}
            def mix_spam(url, headers, payload, timeout):
                mix_step["i"] += 1
                new_dir = work / f"m{mix_step['i']}"
                new_dir.mkdir(exist_ok=True)
                return {"choices": [{"message": {"role": "assistant", "tool_calls": [
                    {"id": f"mr{mix_step['i']}", "type": "function", "function": {"name": "list_directory", "arguments": json.dumps({"path": str(work)})}},
                    {"id": f"mn{mix_step['i']}", "type": "function", "function": {"name": "list_directory", "arguments": json.dumps({"path": str(new_dir)})}},
                ]}}]}
            buf_mix = io.StringIO()
            with redirect_stdout(buf_mix):
                run_ai_turn(cfg_t, work, "scan forever", [], [], Style(enabled=False), http_post=mix_spam, openai_messages=[])
            self.assertLessEqual(mix_step["i"], 7)
            self.assertIn("Stopped repeated tool spam", buf_mix.getvalue())

            # 6. OpenAI-compat: choices[0].text fallback + zero wasted retries on non_chat_model + expanded CF filter
            def fake_text_only(url, headers, payload, timeout):
                return {"choices": [{"text": "Hello from completion text!"}]}
            r_txt = call_openai_compat(
                chat_url="https://api.example.com/v1/chat/completions",
                api_key="k",
                model="weak-model",
                messages=[{"role": "user", "content": "hi"}],
                http_post=fake_text_only,
            )
            self.assertEqual(r_txt.text, "Hello from completion text!")

            nc_attempts = {"n": 0}
            def fake_5006(url, headers, payload, timeout):
                nc_attempts["n"] += 1
                raise ProviderError(
                    'HTTP 400: {"errors":[{"message":"AiError: Bad input: Error: required properties at \'/\' are \'model,state,questions\'","code":5006}]}',
                    status_code=400,
                    category="non_chat_model",
                )
            with self.assertRaises(ProviderError) as ctx_nc:
                call_openai_compat(
                    chat_url="https://api.cloudflare.com/client/v4/accounts/x/ai/v1/chat/completions",
                    api_key="k",
                    model="@cf/cloudflare/clef-2",
                    messages=[{"role": "user", "content": "hi"}],
                    http_post=fake_5006,
                )
            self.assertEqual(ctx_nc.exception.category, "non_chat_model")
            self.assertEqual(nc_attempts["n"], 1)

            def fake_cf_extra(url, headers, timeout):
                return {"success": True, "result": [
                    {"name": "@cf/huggingface/distilbert-sst-2-int8", "task": {"name": "Text Classification"}},
                    {"name": "@cf/meta/llama-guard-3-8b", "task": {"name": "Text Generation"}},
                    {"name": "@cf/pipecat-ai/smart-turn-v2", "task": {"name": "Text Generation"}},
                    {"name": "@cf/leonardo/phoenix-1.0", "task": {"name": "Text Generation"}},
                    {"name": "@cf/qwen/qwen2.5-coder-32b-instruct", "task": {"name": "Text Generation"}},
                ]}
            cf_extra_ids = [m[0] for m in fetch_models("cloudflare", api_key="cfut_x", account_id="a" * 32, http_get=fake_cf_extra)]
            self.assertEqual(cf_extra_ids, ["@cf/qwen/qwen2.5-coder-32b-instruct"])

            # 6b. Empty model reply prints helpful notice instead of dead silence
            def fake_empty(url, headers, payload, timeout):
                return {"choices": [{"message": {"role": "assistant", "content": ""}}]}
            buf_emp = io.StringIO()
            with redirect_stdout(buf_emp):
                run_ai_turn(cfg_t, work, "hey", [], [], Style(enabled=False), http_post=fake_empty, openai_messages=[])
            self.assertIn("empty reply", buf_emp.getvalue().lower())

            # 7. inspect_site trailing-slash cache normalization + CACHED badge on search/site cards
            clear_search_cache()
            site_calls = {"n": 0}
            def fake_site_slash(url, headers, timeout):
                site_calls["n"] += 1
                return ("<html><title>Norm</title><body><p>Body</p></body></html>", "text/html")
            sa = inspect_site("https://example.com/docs", http_get_raw=fake_site_slash)
            sb = inspect_site("https://example.com/docs/", http_get_raw=fake_site_slash)
            self.assertTrue(sa["ok"] and not sa.get("cached"))
            self.assertTrue(sb["ok"] and sb.get("cached"))
            self.assertEqual(site_calls["n"], 1)

            buf_cards = io.StringIO()
            with redirect_stdout(buf_cards):
                _render_search_card({"query": "q", "results": [], "cached": True}, Style(enabled=False))
                _render_site_card({"url": "https://example.com", "source": "fetch", "cached": True}, Style(enabled=False))
            self.assertEqual(buf_cards.getvalue().count("CACHED"), 2)
        finally:
            if old_cfg_env is None:
                os.environ.pop("DYSFUNC_CONFIG_DIR", None)
            else:
                os.environ["DYSFUNC_CONFIG_DIR"] = old_cfg_env


if __name__ == "__main__":
    unittest.main()
