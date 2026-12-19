"""Lightweight zero-dependency ANSI Markdown renderer for DysFunc terminal output."""

from __future__ import annotations

import re

from .ascii_art import Style


_BOLD_RE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")


def _format_inline(line: str, style: Style) -> str:
    if not style.enabled:
        return line

    # Protect inline code spans first so ** inside `code` stays literal
    code_tokens: list[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        code = match.group(1)
        rendered = f"\033[36m{code}\033[39m"
        idx = len(code_tokens)
        code_tokens.append(rendered)
        return f"\x00CODE{idx}\x00"

    out = _INLINE_CODE_RE.sub(_stash_code, line)

    # Bold (**text** or __text__) -> real terminal bold (SGR 1 / 22)
    out = _BOLD_RE.sub(
        lambda m: f"\033[1m{m.group(1) if m.group(1) is not None else m.group(2)}\033[22m",
        out,
    )
    # Italic (*text*) -> real terminal italic (SGR 3 / 23)
    out = _ITALIC_RE.sub(lambda m: f"\033[3m{m.group(1)}\033[23m", out)

    for idx, token in enumerate(code_tokens):
        out = out.replace(f"\x00CODE{idx}\x00", token)
    return out


def render_markdown(text: str, style: Style, indent: str = "    ") -> list[str]:
    """
    Convert assistant Markdown into crisp ANSI-styled terminal lines:
    supports **bold**, *italic*, `inline code`, fenced code blocks, and # headings.
    """
    rendered: list[str] = []
    in_code = False
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            label = stripped[3:].strip() if in_code else ""
            if style.enabled:
                bar = f"─── {label} ───" if label else "──────────"
                rendered.append(f"{indent}{style.dim(bar)}")
            else:
                rendered.append(f"{indent}{raw_line}")
            continue

        if in_code:
            rendered.append(f"{indent}  {style.cyan(raw_line) if style.enabled else raw_line}")
            continue

        hm = _HEADING_RE.match(raw_line)
        if hm:
            heading = _format_inline(hm.group(2), style)
            if style.enabled:
                rendered.append(f"{indent}{style.bright_cyan(style.bold(heading))}")
            else:
                rendered.append(f"{indent}{hm.group(2)}")
            continue

        rendered.append(f"{indent}{_format_inline(raw_line, style)}")
    return rendered
