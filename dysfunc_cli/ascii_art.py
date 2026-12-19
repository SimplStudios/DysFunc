"""ASCII banners, colors, and friendly sign-off art for DysFunc."""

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
   \o/  All tidy!
    |
   / \
""".strip("\n")


class Style:
    """ANSI color helper that respects NO_COLOR, --no-color, and TTY state."""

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


def render_welcome(style: Style) -> str:
    """Render the welcome ASCII art with caption, fitting smaller terminals."""
    width = terminal_width()
    lines: list[str] = []
    if width >= 48:
        lines.append(style.bright_cyan(WELCOME_BANNER))
    else:
        lines.append(style.bright_cyan(COMPACT_BANNER))
    lines.append("")
    lines.append(f"  {style.bold('Welcome to DysFunc!')}")
    lines.append(f"  {style.dim('Organize your digital life')}")
    lines.append(f"  {style.dim('─' * min(44, max(20, width - 4)))}")
    return "\n".join(lines)


def render_goodbye(style: Style, message: str = "Have a wonderful day!") -> str:
    """Render a warm closing banner."""
    lines = [
        "",
        style.bright_green(BYE_ART),
        "",
        f"  {style.bright_green(message)}",
        f"  {style.dim('Thanks for trusting DysFunc with your digital life.')}",
        "",
    ]
    return "\n".join(lines)


def render_phase_header(style: Style, step: int, title: str, subtitle: str) -> str:
    width = min(64, max(32, terminal_width() - 4))
    bar = "═" * width
    return "\n".join([
        "",
        style.cyan(f"╔{bar}╗"),
        style.cyan("║ ") + style.bold(f"PHASE {step} · {title}".ljust(width - 2)) + style.cyan(" ║"),
        style.cyan("║ ") + style.dim(subtitle[: width - 2].ljust(width - 2)) + style.cyan(" ║"),
        style.cyan(f"╚{bar}╝"),
        "",
    ])
