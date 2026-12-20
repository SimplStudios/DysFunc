"""Tavily web search integration, site inspector (Tavily extract + stdlib HTML fallback), and native-search detection."""

from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any, Callable

from . import __version__


HttpPostFn = Callable[[str, dict[str, str], dict[str, Any], float], dict[str, Any]]
HttpRawGetFn = Callable[[str, dict[str, str], float], tuple[str, str]]

TAVILY_SEARCH_URL = "https://api.tavily.com/search"
TAVILY_EXTRACT_URL = "https://api.tavily.com/extract"


def provider_has_native_search(provider: str, model: str = "") -> bool:
    """
    Return True only when the selected provider/model already performs built-in web search natively.
    When True, DysFunction omits Tavily `search_tool` so it doesn't collide; otherwise `search_tool` is default.
    """
    pid = (provider or "").lower()
    mid = (model or "").lower()
    if pid == "openrouter" and (mid.endswith(":online") or "perplexity/" in mid):
        return True
    if "sonar" in mid and "perplexity" in pid:
        return True
    return False


def _default_post(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float = 20.0) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except OSError:
            pass
        raise RuntimeError(_format_tavily_error(exc.code, err_body)) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error contacting Tavily (check your internet connection): {exc.reason}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Tavily response error: {exc}") from exc


def _default_raw_get(url: str, headers: dict[str, str], timeout: float = 15.0) -> tuple[str, str]:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "text/html")
            raw = resp.read(2_000_000).decode("utf-8", errors="replace")
            return raw, ctype
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Site returned HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach site (no internet, bad domain, or blocked): {exc.reason}") from exc
    except OSError as exc:
        raise RuntimeError(f"Network error loading site: {exc}") from exc


def _format_tavily_error(code: int, body: str) -> str:
    low = (body or "").lower()
    if code == 401:
        return "Tavily HTTP 401: Invalid API key — check your key in `dysfunc settings` or `/tavily`."
    if code in (429, 432, 433) or "quota" in low or "limit" in low:
        return f"Tavily HTTP {code}: Rate limit or monthly search credit limit reached."
    if code == 400:
        return f"Tavily HTTP 400: Bad search request ({body[:180]})."
    return f"Tavily HTTP {code}: {body[:200]}"


class _ReadableHTMLParser(HTMLParser):
    """Pure-stdlib HTML-to-text extractor (strips scripts, styles, SVGs, and boilerplate tags)."""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "template"})
    _BLOCK_TAGS = frozenset({
        "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
        "section", "article", "header", "footer", "blockquote", "pre",
    })

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.chunks: list[str] = []
        self.link_count = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if t == "title":
            self._in_title = True
        elif t == "a":
            self.link_count += 1
        elif t in self._BLOCK_TAGS and self._skip_depth == 0:
            self.chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False
        elif t in self._BLOCK_TAGS and self._skip_depth == 0:
            self.chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
        else:
            self.chunks.append(data)

    def extracted_title(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.title_parts)).strip()

    def extracted_text(self) -> str:
        raw = html.unescape("".join(self.chunks))
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
        clean_lines = [ln for ln in lines if ln]
        return "\n".join(clean_lines)


def _domain_of(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).netloc or "").removeprefix("www.")
    except Exception:
        return ""


def tavily_search(
    api_key: str,
    query: str,
    search_depth: str = "basic",
    max_results: int = 6,
    topic: str = "general",
    include_answer: bool = True,
    include_domains: list[str] | None = None,
    exclude_domains: list[str] | None = None,
    http_post: HttpPostFn = _default_post,
) -> dict[str, Any]:
    """Run a Tavily web search and return cleanly organized results."""
    key = api_key.strip()
    if not key:
        return {
            "ok": False,
            "error": (
                "No Tavily API key saved yet. Get a free key at tavily.com and add it via "
                "`dysfunc settings` → Web Search (Tavily) or `/tavily` in chat (or set TAVILY_API_KEY)."
            ),
        }
    q = query.strip()
    if not q:
        return {"ok": False, "error": "Search query cannot be empty."}

    depth = "advanced" if str(search_depth).lower() == "advanced" else "basic"
    top = "news" if str(topic).lower() == "news" else "general"
    limit = min(12, max(1, int(max_results or 6)))

    payload: dict[str, Any] = {
        "api_key": key,
        "query": q,
        "search_depth": depth,
        "topic": top,
        "max_results": limit,
        "include_answer": bool(include_answer),
    }
    if include_domains:
        payload["include_domains"] = [str(d).strip() for d in include_domains if str(d).strip()]
    if exclude_domains:
        payload["exclude_domains"] = [str(d).strip() for d in exclude_domains if str(d).strip()]

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"DysFunction/{__version__}",
    }

    try:
        data = http_post(TAVILY_SEARCH_URL, headers, payload, 20.0)
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}

    results_out: list[dict[str, Any]] = []
    for idx, item in enumerate(data.get("results") or [], start=1):
        if not isinstance(item, dict):
            continue
        url = str(item.get("url", "")).strip()
        title = re.sub(r"\s+", " ", str(item.get("title", "")).strip()) or url
        snippet = re.sub(r"\s+", " ", str(item.get("content", "")).strip())
        if len(snippet) > 320:
            snippet = snippet[:317].rsplit(" ", 1)[0] + "..."
        score = item.get("score")
        entry: dict[str, Any] = {
            "rank": idx,
            "title": title,
            "domain": _domain_of(url),
            "url": url,
            "snippet": snippet,
        }
        if isinstance(score, (int, float)):
            entry["score"] = round(float(score), 2)
        if item.get("published_date"):
            entry["published_date"] = str(item["published_date"])
        results_out.append(entry)

    return {
        "ok": True,
        "query": q,
        "answer": str(data.get("answer") or "").strip(),
        "count": len(results_out),
        "results": results_out,
    }


def inspect_site(
    url: str,
    tavily_api_key: str = "",
    extract_depth: str = "basic",
    max_chars: int = 8000,
    http_post: HttpPostFn = _default_post,
    http_get_raw: HttpRawGetFn = _default_raw_get,
) -> dict[str, Any]:
    """
    Inspect a specific URL and return clean readable text.
    Uses Tavily /extract when a Tavily key is set, falling back smoothly to stdlib HTML extraction.
    """
    target = url.strip()
    if not target:
        return {"ok": False, "error": "URL cannot be empty."}
    if not target.startswith(("http://", "https://")):
        target = "https://" + target

    cap = min(24000, max(500, int(max_chars or 8000)))
    key = tavily_api_key.strip()
    tav_note = ""

    if key:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"DysFunction/{__version__}",
        }
        payload = {
            "api_key": key,
            "urls": [target],
            "extract_depth": "advanced" if str(extract_depth).lower() == "advanced" else "basic",
        }
        try:
            data = http_post(TAVILY_EXTRACT_URL, headers, payload, 25.0)
            extracted = data.get("results") or []
            if extracted and isinstance(extracted[0], dict):
                raw_txt = str(extracted[0].get("raw_content") or extracted[0].get("content") or "").strip()
                if raw_txt:
                    truncated = len(raw_txt) > cap
                    return {
                        "ok": True,
                        "url": target,
                        "domain": _domain_of(target),
                        "source": "tavily_extract",
                        "title": str(extracted[0].get("title") or "").strip(),
                        "char_count": len(raw_txt),
                        "truncated": truncated,
                        "content": raw_txt[:cap],
                    }
        except RuntimeError as exc:
            tav_note = str(exc)

    # Clean pure-stdlib fallback HTML/text reader
    get_headers = {
        "User-Agent": f"Mozilla/5.0 (compatible; DysFunction/{__version__})",
        "Accept": "text/html,application/xhtml+xml,text/plain,application/json;q=0.9,*/*;q=0.5",
    }
    try:
        raw, ctype = http_get_raw(target, get_headers, 15.0)
    except RuntimeError as exc:
        extra = f" (Tavily extract also failed: {tav_note})" if tav_note else ""
        return {"ok": False, "url": target, "error": f"{exc}{extra}"}

    if "html" in ctype.lower() or "<html" in raw[:400].lower() or "<body" in raw[:1200].lower():
        parser = _ReadableHTMLParser()
        parser.feed(raw)
        title = parser.extracted_title()
        text = parser.extracted_text()
        links = parser.link_count
    else:
        title = ""
        text = raw.strip()
        links = 0

    truncated = len(text) > cap
    return {
        "ok": True,
        "url": target,
        "domain": _domain_of(target),
        "source": "direct_fetch",
        "title": title,
        "links_found": links,
        "char_count": len(text),
        "truncated": truncated,
        "content": text[:cap],
    }
