"""ASCII banners, ANSI styling, step breadcrumbs, and crisp double-line terminal headers."""

from __future__ import annotations

import os
import platform
import shutil
import sys
import textwrap


WELCOME_BANNER = r"""
  ____              _____                 _   _
 |  _ \ _   _ ___  |  ___|   _ _ __   ___| |_(_) ___  _ __
 | | | | | | / __| | |_ | | | | '_ \ / __| __| |/ _ \| '_ \
 | |_| | |_| \__ \ |  _|| |_| | | | | (__| |_| | (_) | | | |
 |____/ \__, |___/ |_|   \__,_|_| |_|\___|\__|_|\___/|_| |_|
        |___/
""".strip("\n")

COMPACT_BANNER = "=== DysFunction ==="

BYE_ART = r"""
   \o/  All set!
    |
   / \
""".strip("\n")


from . import __version__
from .platform_check import enable_windows_ansi, is_windows


class Style:
    """ANSI color helper respecting NO_COLOR, --no-color, Windows VT100, and TTY capability."""

    def __init__(self, enabled: bool | None = None) -> None:
        if enabled is None:
            no_color = os.environ.get("NO_COLOR") is not None
            dumb = os.environ.get("TERM", "").lower() == "dumb"
            if is_windows():
                vt_ok = enable_windows_ansi()
                enabled = sys.stdout.isatty() and not no_color and not dumb and (
                    vt_ok or bool(os.environ.get("WT_SESSION") or os.environ.get("ANSICON") or os.environ.get("TERM_PROGRAM"))
                )
            else:
                enabled = sys.stdout.isatty() and not no_color and not dumb
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"\033[{code}m{text}\033[0m"

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def cyan(self, text: str) -> str:
        return self._wrap("36", text)

    def bright_cyan(self, text: str) -> str:
        return self._wrap("1;36", text)

    def blue(self, text: str) -> str:
        return self._wrap("34", text)

    def bright_blue(self, text: str) -> str:
        return self._wrap("1;34", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def bright_green(self, text: str) -> str:
        return self._wrap("1;32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def bright_yellow(self, text: str) -> str:
        return self._wrap("1;33", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)

    def bright_red(self, text: str) -> str:
        return self._wrap("1;31", text)

    def magenta(self, text: str) -> str:
        return self._wrap("35", text)

    def bright_magenta(self, text: str) -> str:
        return self._wrap("1;35", text)


def terminal_width(default: int = 80) -> int:
    try:
        return max(40, shutil.get_terminal_size((default, 24)).columns)
    except OSError:
        return default


def _detected_os_label() -> str:
    s = platform.system().lower()
    if s == "darwin":
        return "macOS"
    if s == "windows":
        return "Windows"
    return "Linux"


def render_welcome(style: Style, version: str = __version__) -> str:
    """Render DysFunction's clean two-line double-bordered startup box."""
    width = terminal_width()
    os_label = _detected_os_label()
    lines: list[str] = []

    if width >= 66:
        inner = 60
        top = "╔" + ("═" * inner) + "╗"
        mid = "╠" + ("═" * inner) + "╣"
        bot = "╚" + ("═" * inner) + "╝"
        lines.append(style.bright_cyan(WELCOME_BANNER))
        lines.append("")
        line1 = f"  Welcome to DysFunction  ·  v{version}  ·  {os_label}"
        line2 = "  by SimplStudios  ·  Organize your digital life"
        lines.append(style.cyan("  " + top))
        lines.append(style.cyan("  ║") + style.bold(line1.ljust(inner)) + style.cyan("║"))
        lines.append(style.cyan("  " + mid))
        lines.append(style.cyan("  ║") + style.dim(line2.ljust(inner)) + style.cyan("║"))
        lines.append(style.cyan("  " + bot))
        lines.append(style.dim("  Free & open-source · Linux / macOS / Windows"))
    else:
        inner = max(32, min(52, width - 6))
        top = "╔" + ("═" * inner) + "╗"
        bot = "╚" + ("═" * inner) + "╝"
        lines.append(style.cyan("  " + top))
        l1 = f" Welcome to DysFunction · v{version}"[:inner].ljust(inner)
        l2 = " Organize your digital life"[:inner].ljust(inner)
        lines.append(style.cyan("  ║") + style.bold(l1) + style.cyan("║"))
        lines.append(style.cyan("  ║") + style.dim(l2) + style.cyan("║"))
        lines.append(style.cyan("  " + bot))
        lines.append(style.dim(f"  by SimplStudios · {os_label}"))

    return "\n".join(lines)


def render_goodbye(style: Style, message: str = "Have a wonderful day!") -> str:
    lines = [
        "",
        style.bright_green(BYE_ART),
        "",
        f"  {style.bright_green(message)}",
        f"  {style.dim('Thanks for using DysFunction.')}",
        "",
    ]
    return "\n".join(lines)


def render_phase_header(style: Style, step: int, total: int, title: str, subtitle: str) -> str:
    width = min(68, max(38, terminal_width() - 4))
    bar = "═" * width
    header = f"PHASE {step}/{total} · {title}"
    return "\n".join([
        "",
        style.cyan(f"╔{bar}╗"),
        style.cyan("║ ") + style.bold(header[: width - 2].ljust(width - 2)) + style.cyan(" ║"),
        style.cyan("║ ") + style.dim(subtitle[: width - 2].ljust(width - 2)) + style.cyan(" ║"),
        style.cyan(f"╚{bar}╝"),
        "",
    ])


def render_section_header(style: Style, title: str, subtitle: str = "") -> str:
    width = min(68, max(38, terminal_width() - 4))
    inner = width - 2
    bar = "─" * width
    out = [
        "",
        style.cyan(f"╭{bar}╮"),
    ]
    title_lines = textwrap.wrap(title, width=inner, break_long_words=True, break_on_hyphens=False) or [""]
    for ln in title_lines:
        out.append(style.cyan("│ ") + style.bold(ln.ljust(inner)) + style.cyan(" │"))
    if subtitle:
        sub_lines = textwrap.wrap(subtitle, width=inner, break_long_words=True, break_on_hyphens=False) or [""]
        for ln in sub_lines:
            out.append(style.cyan("│ ") + style.dim(ln.ljust(inner)) + style.cyan(" │"))
    out.append(style.cyan(f"╰{bar}╯"))
    return "\n".join(out)


def render_step_progress(
    style: Style,
    step: int,
    total: int,
    label: str,
    subtitle: str = "",
) -> str:
    """Render a calm, unmistakable step progress bar box for Manual Mode."""
    width = min(68, max(40, terminal_width() - 4))
    bar_w = 18
    filled = max(0, min(bar_w, int(round((step / max(1, total)) * bar_w))))
    meter = style.bright_green("█" * filled) + style.dim("░" * (bar_w - filled))
    title_raw = f"STEP {step} OF {total} · {label}"
    inner = width - 2
    pad = max(1, inner - len(title_raw) - bar_w)
    line1 = style.bold(title_raw[: max(12, inner - bar_w - 1)]) + (" " * pad) + meter
    border = "─" * width
    out = [
        "",
        style.cyan(f"╭{border}╮"),
        style.cyan("│ ") + line1 + style.cyan(" │"),
    ]
    if subtitle:
        out.append(style.cyan("│ ") + style.dim(subtitle[:inner].ljust(inner)) + style.cyan(" │"))
    out.append(style.cyan(f"╰{border}╯"))
    return "\n".join(out)


def render_info_box(
    style: Style,
    title: str,
    rows: list[tuple[str, str]],
    accent: str = "cyan",
) -> str:
    """Render a tidy two-column key/value box for dashboards, previews, and summaries."""
    width = min(68, max(40, terminal_width() - 4))
    inner = width - 2
    col_fn = getattr(style, accent, style.cyan)
    title_line = f" {title} "
    fill = max(2, width - len(title_line) - 1)
    out = [
        "",
        col_fn("╭─") + style.bold(title_line[: width - 4]) + col_fn(("─" * max(0, fill - 1)) + "╮"),
    ]
    key_w = min(20, max((len(k) for k, _ in rows), default=8) + 2)
    for k, v in rows:
        k_txt = style.dim(k.ljust(key_w))
        val_cap = max(10, inner - key_w)
        v_raw = str(v)
        if len(v_raw) > val_cap:
            v_raw = v_raw[: val_cap - 1] + "…"
        pad = " " * max(0, val_cap - len(v_raw))
        out.append(col_fn("│ ") + k_txt + v_raw + pad + col_fn(" │"))
    out.append(col_fn(f"╰{'─' * width}╯"))
    return "\n".join(out)
