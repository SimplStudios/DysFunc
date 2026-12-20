"""Lightweight zero-dependency ANSI Markdown renderer with emoji-accurate display width wrapping."""

from __future__ import annotations

import re
import unicodedata

from .ascii_art import Style


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")
_BULLET_RE = re.compile(r"^(\s*)[-*]\s+(.*)$")
_NUMBERED_RE = re.compile(r"^(\s*)(\d+[.)])\s+(.*)$")
_CODE_SPAN_SPLIT_RE = re.compile(r"(```[\s\S]*?```|`[^`\n]+`)")
_ESCAPED_HINT_RE = re.compile(r'\\n\\n|\\n[-*#]\s|\\n\d+[.)]\s|\\"|\\r\\n')


def _char_display_width(ch: str) -> int:
    """Estimate terminal column width of a single Unicode code point."""
    cp = ord(ch)
    if cp == 0x200D or (0xFE00 <= cp <= 0xFE0F) or (0x1F3FB <= cp <= 0x1F3FF):
        return 0
    if unicodedata.combining(ch):
        return 0
    ea = unicodedata.east_asian_width(ch)
    if ea in ("W", "F"):
        return 2
    # Common emoji / pictograph ranges render as 2 cells in modern terminals
    if (
        0x1F000 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x2300 <= cp <= 0x23FF
    ):
        return 2
    return 1


def display_width(text: str) -> int:
    """Return accurate printable terminal column width ignoring ANSI codes and accounting for wide chars/emojis."""
    plain = _ANSI_RE.sub("", text)
    return sum(_char_display_width(ch) for ch in plain)


def visible_len(text: str) -> int:
    """Return printable terminal column width ignoring ANSI SGR escape sequences."""
    return display_width(text)


def _unescape_segment(seg: str) -> str:
    """Unescape double-escaped literal newlines, tabs, and quotes inside prose."""
    out = seg.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "  ")
    out = out.replace('\\"', '"')
    return out


def _unescape_prose(text: str) -> str:
    """
    Repair double-escaped model prose (e.g. Cohere emitting literal '\\n\\n' and '\\\"')
    without altering code blocks or inline code spans.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if "\\n" not in normalized and '\\"' not in normalized:
        return normalized

    parts = _CODE_SPAN_SPLIT_RE.split(normalized)
    prose_only = "".join(p for i, p in enumerate(parts) if i % 2 == 0)
    real_newlines = prose_only.count("\n")
    lit_newlines = prose_only.count("\\n")
    should_unescape = bool(
        (lit_newlines >= 1 and real_newlines == 0)
        or _ESCAPED_HINT_RE.search(prose_only)
    )
    if not should_unescape:
        return normalized

    rebuilt: list[str] = []
    for i, part in enumerate(parts):
        rebuilt.append(_unescape_segment(part) if i % 2 == 0 else part)
    return "".join(rebuilt)


def _format_inline(line: str, style: Style) -> str:
    if not style.enabled:
        return line

    code_tokens: list[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        code = match.group(1)
        rendered = f"\033[36m{code}\033[39m"
        idx = len(code_tokens)
        code_tokens.append(rendered)
        return f"\x00CODE{idx}\x00"

    out = _INLINE_CODE_RE.sub(_stash_code, line)
    out = _BOLD_RE.sub(
        lambda m: f"\033[1m{m.group(1) if m.group(1) is not None else m.group(2)}\033[22m",
        out,
    )
    out = _ITALIC_RE.sub(lambda m: f"\033[3m{m.group(1)}\033[23m", out)

    for idx, token in enumerate(code_tokens):
        out = out.replace(f"\x00CODE{idx}\x00", token)
    return out


def _apply_sgr_state(active: list[str], code: str) -> list[str]:
    """Track active SGR codes so wrapped continuation lines preserve styling cleanly."""
    params = code[2:-1]
    if not params or params == "0":
        return []
    parts = params.split(";")
    nxt = list(active)
    for p in parts:
        if p == "0":
            nxt = []
        elif p == "22":
            nxt = [c for c in nxt if c not in ("1", "2")]
        elif p == "23":
            nxt = [c for c in nxt if c != "3"]
        elif p == "39":
            nxt = [c for c in nxt if not (c.startswith("3") and len(c) == 2)]
        elif p == "49":
            nxt = [c for c in nxt if not (c.startswith("4") and len(c) == 2)]
        else:
            nxt.append(p)
    return nxt


def _tokenize_ansi_words(text: str) -> list[str]:
    """Split line into whitespace & non-whitespace tokens while keeping ANSI codes attached."""
    tokens: list[str] = []
    cur = ""
    in_space: bool | None = None
    i = 0
    n = len(text)
    while i < n:
        m = _ANSI_RE.match(text, i)
        if m:
            cur += m.group(0)
            i = m.end()
            continue
        ch = text[i]
        ch_space = ch == " "
        if in_space is None or ch_space == in_space:
            cur += ch
            in_space = ch_space
        else:
            tokens.append(cur)
            cur = ch
            in_space = ch_space
        i += 1
    if cur:
        tokens.append(cur)
    return tokens


def _hard_wrap_token(token: str, width: int, active: list[str]) -> tuple[list[str], list[str]]:
    """Split only a genuinely overlong single token (e.g. long URL/path) to fit within `width`."""
    chunks: list[str] = []
    cur = ""
    cur_len = 0
    state = list(active)
    i = 0
    n = len(token)
    while i < n:
        m = _ANSI_RE.match(token, i)
        if m:
            seq = m.group(0)
            cur += seq
            state = _apply_sgr_state(state, seq)
            i = m.end()
            continue
        ch = token[i]
        cw = _char_display_width(ch)
        if cur_len + cw > width and cur_len > 0:
            if state:
                chunks.append(cur + "\033[0m")
                cur = f"\033[{';'.join(state)}m"
            else:
                chunks.append(cur)
                cur = ""
            cur_len = 0
        cur += ch
        cur_len += cw
        i += 1
    if cur:
        chunks.append(cur)
    return chunks, state


def wrap_ansi_line(text: str, max_width: int, cont_indent: str = "") -> list[str]:
    """
    Wrap an ANSI-styled line cleanly on WORD boundaries to `max_width` terminal columns
    (accounting for wide chars/emojis so sentences NEVER chop mid-word near the window wall).
    """
    if max_width <= 8 or visible_len(text) <= max_width:
        return [text]

    tokens = _tokenize_ansi_words(text)
    lines: list[str] = []
    cur = ""
    cur_len = 0
    active: list[str] = []
    cont_len = visible_len(cont_indent)
    first_line = True

    def _flush() -> None:
        nonlocal cur, cur_len, first_line
        trimmed = cur.rstrip(" ")
        if active and trimmed:
            lines.append(trimmed + "\033[0m")
        else:
            lines.append(trimmed)
        cur = cont_indent + (f"\033[{';'.join(active)}m" if active else "")
        cur_len = cont_len
        first_line = False

    for tok in tokens:
        t_vis = visible_len(tok)
        is_space = _ANSI_RE.sub("", tok).strip() == "" and t_vis > 0

        if is_space:
            if not first_line and cur_len == cont_len:
                for m in _ANSI_RE.finditer(tok):
                    active = _apply_sgr_state(active, m.group(0))
                    cur += m.group(0)
                continue
            if cur_len + t_vis <= max_width:
                cur += tok
                cur_len += t_vis
                for m in _ANSI_RE.finditer(tok):
                    active = _apply_sgr_state(active, m.group(0))
            else:
                for m in _ANSI_RE.finditer(tok):
                    active = _apply_sgr_state(active, m.group(0))
                _flush()
            continue

        if cur_len + t_vis <= max_width:
            cur += tok
            cur_len += t_vis
            for m in _ANSI_RE.finditer(tok):
                active = _apply_sgr_state(active, m.group(0))
            continue

        has_content = cur_len > (0 if first_line else cont_len)
        if has_content:
            _flush()

        avail = max(8, max_width - cur_len)
        if t_vis <= avail:
            cur += tok
            cur_len += t_vis
            for m in _ANSI_RE.finditer(tok):
                active = _apply_sgr_state(active, m.group(0))
        else:
            pieces, new_state = _hard_wrap_token(tok, avail, active)
            for idx, piece in enumerate(pieces):
                cur += piece
                cur_len = visible_len(cur)
                if idx < len(pieces) - 1:
                    lines.append(cur)
                    cur = cont_indent
                    cur_len = cont_len
                    first_line = False
            active = new_state

    if cur and (cur_len > 0 or not lines):
        final = cur.rstrip(" ")
        if visible_len(final) > 0 or not lines:
            lines.append(final)
    return lines or [text]


def _append_wrapped(
    rendered: list[str],
    line: str,
    indent: str,
    max_width: int | None,
    cont_extra: str = "",
) -> None:
    if max_width is None or not line:
        rendered.append(f"{indent}{line}")
        return
    inner_max = max(12, max_width - visible_len(indent))
    for part in wrap_ansi_line(line, inner_max, cont_indent=cont_extra):
        rendered.append(f"{indent}{part}")


def render_markdown(
    text: str,
    style: Style,
    indent: str = "    ",
    max_width: int | None = None,
) -> list[str]:
    """
    Convert assistant Markdown into crisp ANSI-styled terminal lines:
    repairs double-escaped prose, supports **bold**, *italic*, `inline code`,
    fenced code blocks, # headings, bullet/numbered lists, and emoji-safe word wrapping.
    """
    cleaned = _unescape_prose(text)
    rendered: list[str] = []
    in_code = False

    for raw_line in cleaned.splitlines():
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
            code_line = f"  {style.cyan(raw_line) if style.enabled else raw_line}"
            _append_wrapped(rendered, code_line, indent, max_width, cont_extra="  ")
            continue

        if not stripped:
            rendered.append(f"{indent}")
            continue

        hm = _HEADING_RE.match(raw_line)
        if hm:
            heading = _format_inline(hm.group(2), style)
            if style.enabled:
                heading_clean = heading.replace("\033[22m", "")
                styled_heading = style.bright_cyan(heading_clean)
            else:
                styled_heading = hm.group(2)
            _append_wrapped(rendered, styled_heading, indent, max_width)
            continue

        bm = _BULLET_RE.match(raw_line)
        if bm:
            lead, body = bm.group(1), bm.group(2)
            marker = f"{style.cyan('•')} " if style.enabled else "- "
            line = f"{lead}{marker}{_format_inline(body, style)}"
            _append_wrapped(rendered, line, indent, max_width, cont_extra=lead + "  ")
            continue

        nm = _NUMBERED_RE.match(raw_line)
        if nm:
            lead, num, body = nm.group(1), nm.group(2), nm.group(3)
            marker = f"{style.cyan(num)} " if style.enabled else f"{num} "
            line = f"{lead}{marker}{_format_inline(body, style)}"
            _append_wrapped(rendered, line, indent, max_width, cont_extra=lead + (" " * (len(num) + 1)))
            continue

        _append_wrapped(rendered, _format_inline(raw_line, style), indent, max_width)

    return rendered
