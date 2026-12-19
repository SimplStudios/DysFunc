# DysFunc

```
  ____              _____
 |  _ \ _   _ ___  |  ___|   _ _ __   ___
 | | | | | | / __| | |_ | | | | '_ \ / __|
 | |_| | |_| \__ \ |  _|| |_| | | | | (__
 |____/ \__, |___/ |_|   \__,_|_| |_|\___|
        |___/

  Welcome to DysFunc!
  Organize your digital life
```

A lightweight, **Linux-only** terminal file organizer with zero external dependencies. Works on your computer's folders, USB sticks, SD cards, MP3 players, and mounted phones — built strictly with Python 3's standard library.

## Quick Install (Linux only)

No cloning needed — run this straight from your terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sudo sh
```

Then run it from anywhere:

```bash
dysfunc
# or when you need root for USB / SD / MP3 player drives:
sudo dysfunc
```

(If your shell cached an old "command not found", run `hash -r` first or open a new terminal.)

### User-only install (no `sudo`)

```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sh -s -- --user
```

> **Note about `sudo` on `--user` / `pipx` installs:** Linux `sudo` strips `~/.local/bin` via `secure_path`, so `dysfunc` works as your normal user while `sudo dysfunc` says `command not found`. Use `sudo ~/.local/bin/dysfunc` when you need root, or install system-wide with the main command above.

### Other ways to run it

- **Optional `pipx`:**
  ```bash
  pipx install git+https://github.com/SimplStudios/DysFunc.git
  ```
- **From a local clone (offline/dev):**
  ```bash
  git clone https://github.com/SimplStudios/DysFunc.git
  cd DysFunc
  sudo sh install.sh
  ```

Requirements:
- Linux (refuses to run on macOS or Windows)
- Python 3.8+ (zero external pip dependencies)

## Troubleshooting `sudo: dysfunc: command not found`

1. **Didn't run the install command yet?** Run the `curl ... | sudo sh` command above first.
2. **Installed with `--user` or `pipx`?** Run `sudo ~/.local/bin/dysfunc`, or reinstall system-wide with the `curl ... | sudo sh` command.
3. **Distro `secure_path` leaves out `/usr/local/bin`?** Re-run the `curl ... | sudo sh` command (it automatically links `/usr/bin/dysfunc` when writable), or run `sudo /usr/local/bin/dysfunc`.
4. **Ran it in the same terminal tab right after installing?** Run `hash -r` to clear your shell's command cache.

## Handy flags

```bash
dysfunc --dry-run                 # Preview everything without changing a single file
dysfunc --path /media/me/MP3      # Jump straight to a folder or drive
dysfunc --undo --path /path/here  # Roll back the last DysFunc run
dysfunc --no-color                # Plain output without ANSI colors
dysfunc --version                 # Show version
```

(Even under `sudo`, DysFunc still remembers your real home folder via `SUDO_USER` instead of showing `/root`.)

## What it does (the 3 phases & DysFunctionalities)

1. **Locate your drive or folder**
   - Automatically spots mounted external drives (USB, SD cards, MP3 players via `lsblk`, `/media`, `/run/media`, `/mnt`), MTP phone mounts, and your everyday folders.
   - Shows the first 10 locations with a **Show more...** option (plus custom path entry).
   - Navigate with `↑` / `↓` (or `j` / `k`) and press `Enter`. It always asks **Are you sure?** first.
   - Runs a **fast name-only scan** first (using `os.scandir` without reading every file body) so even big, slow USB/MP3 drives don't lag.

2. **Phase 1 — Declutter**
   - Catches **duplicates** — by default, **same name inside the same folder** (including case collisions like `Song.mp3` vs `song.mp3` and copy variants like `song (1).mp3` / `song - copy.mp3`).
   - Toggleable DysFunctionalities:
     - Check duplicates **across all folders** instead of same-folder only
     - Deep **SHA-256 content hash** check for identical files with different names
     - **Corrupted & broken file detector** (0-byte files, broken symlinks, damaged MP3/FLAC/OGG/WAV/JPG/PNG/GIF/BMP/WebP/PDF/ZIP/DOCX/MP4/JSON headers)
     - **OS junk cleaner** (`.DS_Store`, `Thumbs.db`, `._*`, `*.tmp`, `*.part`)
     - **Safe Quarantine** (moves clutter to `.dysfunc_trash` instead of hard-deleting — toggle off if you want permanent removal)
   - Shows a preview and asks **Are you sure?** before doing anything.

3. **Phase 2 — Organize**
   - Fix out-of-order numbered folders and files (`1, 10, 2, 3` → `01, 02, 03, 10`) — works great on MP3 players and car stereos that sort alphabetically!
   - Fix **song folders** ordered by name instead of track number — reads embedded **ID3v1/ID3v2 track tags** in pure Python and formats songs cleanly as `01 - Title.mp3` (or `01 - Artist - Title.mp3`).
   - Sort loose files by **Type** (`Music`, `Photos`, `Videos`, `Documents`, `Archives`, `Code`, `Other`), **Date** (`YYYY/MM - Month`), or **Alphabetically** (`A–Z / #`).
   - Preview every rename/move before confirming.

4. **Phase 3 — Aftercare**
   - **Empty Folder Sweeper** — removes leftover hollow folders after decluttering and sorting.
   - **MP3 / FAT32 Rename Doctor** — cleans `%20`, double spaces, `.mp3.mp3`, and USB/MP3-player-unsafe symbols (`<>:"/\|?*`).
   - **Playlist Generator (`.m3u`)** — creates ready-to-play `playlist.m3u` files matching your newly fixed track order.
   - **Storage Snapshot** — shows category bars and the top 10 biggest files hogging space.
   - **Undo Receipt & Report** — writes `.dysfunc-undo.json` (so `dysfunc --undo` can roll back moves, renames, and quarantined items) and `dysfunc-report.txt`.

Then DysFunc wishes you a wonderful day!

## Safety notes

- DysFunc refuses to modify critical Linux system directories (`/`, `/etc`, `/usr`, `/bin`, `/boot`, `/dev`, `/proc`, `/sys`, etc.).
- Safe Quarantine is **ON** by default — decluttered items go into `.dysfunc_trash/` inside the target folder instead of vanishing forever.
- Every rename, move, and quarantine is recorded in `.dysfunc-undo.json` so you can undo cleanly with `dysfunc --undo`.
- Collision-safe: DysFunc never silently overwrites an existing file.
- Case-only renames on FAT32/exFAT drives use a safe temporary staging hop.

## Uninstall

```bash
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/uninstall.sh | sudo sh
# or for --user installs:
curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/uninstall.sh | sh -s -- --user
```

## Run the tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT — do whatever makes your digital life cleaner!
