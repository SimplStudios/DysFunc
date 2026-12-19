"""ASCII banners, ANSI styling, step breadcrumbs, and crisp terminal headers."""

from __future__ import annotations

import os
import shutil
import sys


WELCOME_BANNER = r"""
  ____              _____
 |  _ \ _   _ ___  |  ___|   _ _ __   ___
 | | | | | | / __| | |_ | | | | '_ \ / __|
 | |_| | |_| \__ \ |  _|| |_| | | | | (__
 |____/ \__, |___/ |_|   \__,_|_| |_|\___|
        |___/
""".strip("\n")

COMPACT_BANNER = "=== DysFunc ==="

BYE_ART = r"""
   \o/  Clean exit (status 0)
    |
   / \
""".strip("\n")


class Style:
    """ANSI color helper respecting NO_COLOR, --no-color, and TTY capability."""

    def __init__(self, enabled: bool | None = None) -> None:
        if enabled is None:
            no_color = os.environ.get("NO_COLOR") is not None
            dumb = os.environ.get("TERM", "").lower() == "dumb"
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


def terminal_width(default: int = 80) -> int:
    try:
        return max(40, shutil.get_terminal_size((default, 24)).columns)
    except OSError:
        return default


def render_welcome(style: Style, version: str = "1.1.0") -> str:
    """Render welcome ASCII art with caption and subtle version tag."""
    width = terminal_width()
    lines: list[str] = []
    if width >= 48:
        lines.append(style.bright_cyan(WELCOME_BANNER))
    else:
        lines.append(style.bright_cyan(COMPACT_BANNER))
    lines.append("")
    lines.append(f"  {style.bold('Welcome to DysFunc!')}  {style.dim(f'v{version} · Linux CLI')}")
    lines.append(f"  {style.dim('Organize your digital life — run `dysfunc help` for commands')}")
    lines.append(f"  {style.dim('─' * min(58, max(24, width - 4)))}")
    return "\n".join(lines)


def render_goodbye(style: Style, message: str = "Have a wonderful day!") -> str:
    lines = [
        "",
        style.bright_green(BYE_ART),
        "",
        f"  {style.bright_green(message)}",
        f"  {style.dim('Thanks for using DysFunc.')}",
        "",
    ]
    return "\n".join(lines)


def render_phase_header(style: Style, step: int, total: int, title: str, subtitle: str) -> str:
    width = min(64, max(36, terminal_width() - 4))
    bar = "═" * width
    header = f"PHASE {step}/{total} · {title}"
    return "\n".join([
        "",
        style.cyan(f"╔{bar}╗"),
        style.cyan("║ ") + style.bold(header.ljust(width - 2)) + style.cyan(" ║"),
        style.cyan("║ ") + style.dim(subtitle[: width - 2].ljust(width - 2)) + style.cyan(" ║"),
        style.cyan(f"╚{bar}╝"),
        "",
    ])


def render_section_header(style: Style, title: str, meta: str = "") -> str:
    width = min(64, max(32, terminal_width() - 4))
    head = f"  {style.bright_cyan('◆')} {style.bold(title)}"
    if meta:
        head += f"  {style.dim(meta)}"
    rule = f"  {style.dim('─' * width)}"
    return f"\n{head}\n{rule}"
