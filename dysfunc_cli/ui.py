"""Interactive cross-platform terminal UI: arrow-key menus, multi-toggles, and friendly prompts."""

from __future__ import annotations

import os
import re
import select
import sys
from dataclasses import dataclass

try:
    import termios
    import tty
except ImportError:  # Windows uses msvcrt
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]

try:
    import msvcrt  # type: ignore[import-not-found]
except ImportError:
    msvcrt = None  # type: ignore[assignment]

from .ascii_art import Style, terminal_width


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")


@dataclass
class MenuItem:
    key: str
    label: str
    detail: str = ""
    badge: str = ""


@dataclass
class ToggleItem:
    key: str
    label: str
    checked: bool = False
    detail: str = ""


def _visible_len(text: str) -> int:
    return len(_ANSI_ESCAPE_RE.sub("", text))


def _truncate_plain(text: str, max_len: int) -> str:
    if max_len <= 1:
        return ""
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


def _can_use_posix_tty() -> bool:
    if termios is None or tty is None:
        return False
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    term = os.environ.get("TERM", "").lower()
    if term == "dumb":
        return False
    try:
        termios.tcgetattr(sys.stdin.fileno())
        return True
    except (termios.error, OSError, ValueError):
        return False


def _can_use_win_tty() -> bool:
    if msvcrt is None:
        return False
    return sys.stdin.isatty() and sys.stdout.isatty()


def _can_use_raw_tty() -> bool:
    return _can_use_posix_tty() or _can_use_win_tty()


def _read_key_win() -> str:
    """Read a single keypress on Windows using msvcrt (arrows, Enter, Space, Esc, q)."""
    ch = msvcrt.getwch()  # type: ignore[attr-defined]
    if ch == "\x03":
        raise KeyboardInterrupt
    if ch in ("\r", "\n"):
        return "ENTER"
    if ch == " ":
        return "SPACE"
    if ch == "\x1b":
        return "ESC"
    if ch in ("\x00", "\xe0"):
        code = msvcrt.getwch()  # type: ignore[attr-defined]
        return {"H": "UP", "P": "DOWN", "M": "RIGHT", "K": "LEFT"}.get(code, "OTHER")
    if ch in ("k", "K"):
        return "UP"
    if ch in ("j", "J"):
        return "DOWN"
    if ch in ("q", "Q"):
        return "QUIT"
    return ch


def _read_next_key() -> str:
    if _can_use_win_tty() and not _can_use_posix_tty():
        return _read_key_win()
    return _read_key(sys.stdin.fileno())


def _raw_cbreak_session() -> tuple[int | None, object | None]:
    if _can_use_posix_tty():
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        tty.setcbreak(fd)
        return fd, old
    return None, None


def _restore_tty_session(fd: int | None, old_settings: object | None) -> None:
    if fd is not None and old_settings is not None and termios is not None:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


def _read_key(fd: int) -> str:
    """Read a single keypress or ANSI arrow escape sequence."""
    raw = os.read(fd, 1)
    if not raw:
        return "EOF"
    if raw == b"\x03":
        raise KeyboardInterrupt
    if raw in (b"\r", b"\n"):
        return "ENTER"
    if raw == b" ":
        return "SPACE"
    if raw == b"\x1b":
        # Check briefly if an escape sequence follows
        ready, _, _ = select.select([fd], [], [], 0.06)
        if not ready:
            return "ESC"
        nxt = os.read(fd, 1)
        if nxt in (b"[", b"O"):
            ready2, _, _ = select.select([fd], [], [], 0.06)
            if not ready2:
                return "ESC"
            code = os.read(fd, 1)
            if code == b"A":
                return "UP"
            if code == b"B":
                return "DOWN"
            if code == b"C":
                return "RIGHT"
            if code == b"D":
                return "LEFT"
            # Consume trailing bytes of longer keys (Home/End/PgUp/PgDn)
            while select.select([fd], [], [], 0.01)[0]:
                extra = os.read(fd, 1)
                if extra.isalpha() or extra == b"~":
                    break
            return "OTHER"
        return "ESC"
    try:
        ch = raw.decode("utf-8", errors="ignore")
    except UnicodeDecodeError:
        return "OTHER"
    if ch in ("k", "K"):
        return "UP"
    if ch in ("j", "J"):
        return "DOWN"
    if ch in ("q", "Q"):
        return "QUIT"
    return ch


def _clear_block(line_count: int) -> None:
    if line_count <= 0:
        return
    # Move up to first rendered line and clear to end of screen
    sys.stdout.write(f"\033[{line_count}A\r\033[J")
    sys.stdout.flush()


def select_menu(
    title: str,
    items: list[MenuItem],
    style: Style,
    hint: str = "↑/↓ move · Enter select · q cancel",
    initial_index: int = 0,
) -> MenuItem | None:
    """
    Display an interactive arrow-key selector.
    Falls back cleanly to a numbered prompt if stdin is not a TTY.
    """
    if not items:
        return None
    selected = max(0, min(initial_index, len(items) - 1))

    if not _can_use_raw_tty():
        print(f"\n{style.bold(title)}")
        for idx, item in enumerate(items, start=1):
            badge = f"[{item.badge}] " if item.badge else ""
            detail = f" — {item.detail}" if item.detail else ""
            print(f"  {idx:>2}. {badge}{item.label}{detail}")
        print(f"  {style.dim('Enter number (or q to cancel): ')}", end="", flush=True)
        try:
            answer = sys.stdin.readline()
        except KeyboardInterrupt:
            raise
        if not answer:
            return None
        answer = answer.strip().lower()
        if answer in ("q", "quit", "exit", ""):
            return None
        if answer.isdigit():
            num = int(answer)
            if 1 <= num <= len(items):
                return items[num - 1]
        return None

    width = terminal_width()
    rendered_lines = 0

    def _render() -> None:
        nonlocal rendered_lines
        if rendered_lines > 0:
            _clear_block(rendered_lines)
        lines: list[str] = [
            f"  {style.bold(title)}",
            f"  {style.dim(_truncate_plain(hint, width - 4))}",
        ]
        for idx, item in enumerate(items):
            is_sel = idx == selected
            pointer = style.bright_cyan("❯") if is_sel else " "
            badge_raw = f"[{item.badge}] " if item.badge else ""
            badge = style.yellow(badge_raw) if item.badge else ""
            max_label = max(16, width - 8 - len(badge_raw))
            label_text = _truncate_plain(item.label, max_label)
            if is_sel:
                row = f"  {pointer} {badge}{style.bright_cyan(style.bold(label_text))}"
            else:
                row = f"  {pointer} {badge}{label_text}"
            if item.detail:
                left_over = width - _visible_len(row) - 4
                if left_over >= 10:
                    detail_text = _truncate_plain(item.detail, left_over)
                    row += f"  {style.dim(detail_text)}"
            lines.append(row)
        output = "\n".join(lines) + "\n"
        sys.stdout.write(output)
        sys.stdout.flush()
        rendered_lines = len(lines)

    sys.stdout.write("\033[?25l")
    sys.stdout.flush()
    fd, old_settings = _raw_cbreak_session()
    try:
        _render()
        while True:
            key = _read_next_key()
            if key == "UP":
                selected = (selected - 1) % len(items)
                _render()
            elif key == "DOWN":
                selected = (selected + 1) % len(items)
                _render()
            elif key == "ENTER":
                chosen = items[selected]
                _clear_block(rendered_lines)
                print(f"  {style.dim(title)} {style.bright_green('→')} {style.bold(chosen.label)}")
                return chosen
            elif key in ("QUIT", "ESC", "EOF"):
                _clear_block(rendered_lines)
                return None
    finally:
        _restore_tty_session(fd, old_settings)
        sys.stdout.write("\033[?25h")
        sys.stdout.flush()


def toggle_menu(
    title: str,
    options: list[ToggleItem],
    style: Style,
    confirm_label: str = "Continue with these settings",
) -> list[ToggleItem] | None:
    """
    Interactive multi-select checklist using ↑/↓ to move, Space to toggle, Enter to confirm.
    Returns updated list, or None if cancelled.
    """
    if not options:
        return options
    state = [ToggleItem(o.key, o.label, o.checked, o.detail) for o in options]
    # Last virtual row is the confirm action button
    confirm_row = len(state)
    selected = 0

    if not _can_use_raw_tty():
        print(f"\n{style.bold(title)}")
        for idx, opt in enumerate(state, start=1):
            mark = "[x]" if opt.checked else "[ ]"
            detail = f" — {opt.detail}" if opt.detail else ""
            print(f"  {idx:>2}. {mark} {opt.label}{detail}")
        print(
            f"  {style.dim('Type numbers separated by spaces to toggle, Enter to continue, or q to cancel: ')}",
            end="",
            flush=True,
        )
        line = sys.stdin.readline()
        if not line:
            return None
        line = line.strip().lower()
        if line in ("q", "quit"):
            return None
        if line:
            for tok in line.split():
                if tok.isdigit():
                    num = int(tok)
                    if 1 <= num <= len(state):
                        state[num - 1].checked = not state[num - 1].checked
        return state

    width = terminal_width()
    rendered_lines = 0

    def _render() -> None:
        nonlocal rendered_lines
        if rendered_lines > 0:
            _clear_block(rendered_lines)
        lines: list[str] = [
            f"  {style.bold(title)}",
            f"  {style.dim(_truncate_plain('↑/↓ move · Space toggle · Enter confirm · q skip', width - 4))}",
        ]
        for idx, opt in enumerate(state):
            is_sel = idx == selected
            pointer = style.bright_cyan("❯") if is_sel else " "
            box = style.bright_green("[x]") if opt.checked else style.dim("[ ]")
            max_label = max(18, width - 10)
            label_text = _truncate_plain(opt.label, max_label)
            if is_sel:
                row = f"  {pointer} {box} {style.bright_cyan(style.bold(label_text))}"
            else:
                row = f"  {pointer} {box} {label_text}"
            lines.append(row)
            if opt.detail and is_sel:
                lines.append(f"        {style.dim(_truncate_plain(opt.detail, width - 10))}")
        is_confirm = selected == confirm_row
        pointer = style.bright_green("❯") if is_confirm else " "
        btn_text = f"  → {confirm_label}"
        lines.append("")
        if is_confirm:
            lines.append(f"  {pointer} {style.bright_green(style.bold(btn_text))}")
        else:
            lines.append(f"  {pointer} {style.green(btn_text)}")

        sys.stdout.write("\n".join(lines) + "\n")
        sys.stdout.flush()
        rendered_lines = len(lines)

    sys.stdout.write("\033[?25l")
    sys.stdout.flush()
    fd, old_settings = _raw_cbreak_session()
    try:
        _render()
        while True:
            key = _read_next_key()
            if key == "UP":
                selected = (selected - 1) % (len(state) + 1)
                _render()
            elif key == "DOWN":
                selected = (selected + 1) % (len(state) + 1)
                _render()
            elif key == "SPACE":
                if selected < len(state):
                    state[selected].checked = not state[selected].checked
                    _render()
                else:
                    _clear_block(rendered_lines)
                    return state
            elif key == "ENTER":
                if selected == confirm_row:
                    _clear_block(rendered_lines)
                    return state
                state[selected].checked = not state[selected].checked
                _render()
            elif key in ("QUIT", "ESC", "EOF"):
                _clear_block(rendered_lines)
                return None
    finally:
        _restore_tty_session(fd, old_settings)
        sys.stdout.write("\033[?25h")
        sys.stdout.flush()


def confirm(question: str, style: Style, default: bool = False) -> bool:
    """Ask a friendly human Yes/No question."""
    suffix = "[Y/n]" if default else "[y/N]"
    while True:
        try:
            raw = input(f"\n  {style.bright_yellow('?')} {style.bold(question)} {style.dim(suffix)} ").strip().lower()
        except EOFError:
            return default
        if not raw:
            return default
        if raw in ("y", "yes", "yeah", "yep", "sure", "ok", "okay"):
            return True
        if raw in ("n", "no", "nope", "nah", "cancel"):
            return False
        print(f"    {style.dim('Just type y for yes or n for no.')}")


def prompt_path(question: str, style: Style) -> str | None:
    try:
        raw = input(f"\n  {style.cyan('›')} {style.bold(question)} ").strip()
    except EOFError:
        return None
    if not raw or raw.lower() in ("q", "quit", "cancel"):
        return None
    if (raw.startswith("'") and raw.endswith("'")) or (raw.startswith('"') and raw.endswith('"')):
        raw = raw[1:-1]
    return raw


def pause_step(style: Style, message: str = "Press Enter to continue...") -> None:
    """Pause gently between phases in interactive TTY sessions so output stays readable."""
    if not _can_use_raw_tty():
        return
    try:
        input(f"\n  {style.dim(message)}")
    except (EOFError, KeyboardInterrupt):
        raise


def pager_view(
    title: str,
    rows: list[str],
    style: Style,
    page_size: int = 8,
    summary_line: str = "",
) -> None:
    """
    Display long lists in bite-sized pages (default 8 rows) instead of dumping
    everything at once. Supports ↑/↓ or n/p or ←/→ to browse, Enter/q to continue.
    """
    if not rows:
        return
    total_pages = max(1, (len(rows) + page_size - 1) // page_size)

    # Non-TTY or single short page: print compactly without blocking
    if not _can_use_raw_tty() or total_pages == 1:
        print(f"\n  {style.bold(title)}" + (f"  {style.dim(summary_line)}" if summary_line else ""))
        for row in rows[:page_size]:
            print(f"    {row}")
        if len(rows) > page_size:
            print(f"    {style.dim(f'… {len(rows) - page_size} more item(s) omitted (run interactively or check full report).')}")
        return

    page = 0
    width = terminal_width()
    rendered_lines = 0

    def _render() -> None:
        nonlocal rendered_lines
        if rendered_lines > 0:
            _clear_block(rendered_lines)
        start = page * page_size
        end = min(len(rows), start + page_size)
        header = f"  {style.bold(title)}  {style.cyan(f'[Page {page + 1}/{total_pages}]')}"
        if summary_line:
            header += f"  {style.dim(summary_line)}"
        lines: list[str] = [header]
        for r in rows[start:end]:
            display = _truncate_plain(r, width - 6) if "\x1b" not in r else r
            lines.append(f"    {display}")
        lines.append(
            f"  {style.dim('←/→ or p/n page · Enter continue · q close')}"
        )
        sys.stdout.write("\n".join(lines) + "\n")
        sys.stdout.flush()
        rendered_lines = len(lines)

    sys.stdout.write("\033[?25l")
    sys.stdout.flush()
    fd, old_settings = _raw_cbreak_session()
    try:
        _render()
        while True:
            key = _read_next_key()
            if key in ("RIGHT", "DOWN", "n", "N", "SPACE"):
                if page < total_pages - 1:
                    page += 1
                    _render()
            elif key in ("LEFT", "UP", "p", "P"):
                if page > 0:
                    page -= 1
                    _render()
            elif key in ("ENTER", "QUIT", "ESC", "EOF"):
                _clear_block(rendered_lines)
                print(f"  {style.dim(title)} {style.dim(f'(reviewed {len(rows)} items)')}")
                return
    finally:
        _restore_tty_session(fd, old_settings)
        sys.stdout.write("\033[?25h")
        sys.stdout.flush()

