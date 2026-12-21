"""Zero-dependency REST adapters, smart error diagnostics & recency-sorted live model fetchers."""

from __future__ import annotations

import json
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from . import __version__
from .ai_tools import TOOL_SPECS


@dataclass
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class AIResponse:
    text: str = ""
    thinking: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw_content: Any = None


class ProviderError(RuntimeError):
    """Structured error carrying likely cause and actionable next steps."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        category: str = "provider_error",
        cause: str = "",
        suggestion: str = "",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.category = category
        self.cause = cause or message
        self.suggestion = suggestion or "Try again in a moment, or switch provider/model with `/provider` or `/model`."


class RateLimitError(ProviderError):
    """Raised on HTTP 429 or explicit per-minute/token rate limits."""


class QuotaExhaustedError(ProviderError):
    """Raised on HTTP 402 or exhausted API credits / token quota."""


def _classify_http_error(code: int, body: str, reason: str) -> ProviderError:
    snippet = re.sub(r"\s+", " ", (body or reason or "").strip())[:240]
    msg = f"HTTP {code}: {snippet}" if snippet else f"HTTP {code}"
    low = (body or reason or "").lower()

    if code == 402 or any(k in low for k in ("insufficient", "quota exceeded", "billing", "credit", "out of tokens", "trial key")):
        return QuotaExhaustedError(
            msg,
            status_code=code,
            category="quota_exhausted",
            cause="This API key ran out of credits or hit its billing/token quota.",
            suggestion="Add a backup key with `/keys`, switch provider with `/provider`, or use `dysfunc manual` (0 tokens).",
        )
    if code == 429 or any(k in low for k in ("rate limit", "too many requests", "resource_exhausted", "tokens per minute")):
        return RateLimitError(
            msg,
            status_code=code,
            category="rate_limited",
            cause="You hit the provider's requests-per-minute or tokens-per-minute limit.",
            suggestion="Wait ~15–60 seconds, add a backup key with `/keys` for auto-rotation, or try `/think off`.",
        )
    if code == 401:
        if "10000" in low and ("authentication error" in low or "cloudflare" in low):
            return ProviderError(
                msg,
                status_code=401,
                category="invalid_api_key",
                cause=(
                    "Cloudflare rejected the token (code 10000). This usually means a Global API Key (`cfk_...`) "
                    "was used instead of a scoped Workers AI API Token (`cfut_...` / `cfat_...`), the token is "
                    "missing `Workers AI - Read + Edit`, or the Account ID doesn't match."
                ),
                suggestion="Create a scoped Workers AI API Token and re-enter it via `/cloudflare` or `dysfunc settings` (and leave AI Gateway ID blank if unused).",
            )
        return ProviderError(
            msg,
            status_code=401,
            category="invalid_api_key",
            cause="The API key is invalid, expired, revoked, or pasted with an extra space/typo.",
            suggestion="Check or replace your key with `/keys` (or `dysfunc settings`).",
        )
    if code == 403:
        return ProviderError(
            msg,
            status_code=403,
            category="forbidden",
            cause="Your key doesn't have access to this model, or access is restricted in your region/plan.",
            suggestion="Pick another model with `/model` or check permissions on your provider's dashboard.",
        )
    if code == 404:
        return ProviderError(
            msg,
            status_code=404,
            category="not_found",
            cause="This model ID was renamed/retired, or a custom provider's base URL is slightly off.",
            suggestion="Run `/model` to refresh the live model list, or double-check `PROVIDERS.md` for custom endpoints.",
        )
    if code == 408:
        return ProviderError(
            msg,
            status_code=408,
            category="timeout",
            cause="The AI provider timed out while processing this request.",
            suggestion="Retry the message or pick a faster model with `/model`.",
        )
    if code == 413:
        return ProviderError(
            msg,
            status_code=413,
            category="context_too_large",
            cause="The conversation or file content exceeded this model's maximum request size.",
            suggestion="Run `/clear` to start a fresh chat, or inspect smaller file slices.",
        )
    if code in (400, 422):
        return ProviderError(
            msg,
            status_code=code,
            category="bad_request",
            cause="The model rejected the request format (for example, unsupported tool-calling or reasoning flags).",
            suggestion="Try `/think off` or switch to a tool-capable model via `/model`.",
        )
    if code in (500, 502, 503, 504, 529):
        return ProviderError(
            msg,
            status_code=code,
            category="server_outage",
            cause="The AI provider is temporarily overloaded or having a server outage (not your fault!).",
            suggestion="Wait a few seconds and retry, or swap to another provider with `/provider`.",
        )
    return ProviderError(
        msg,
        status_code=code,
        category="http_error",
        cause=f"The provider returned an unexpected HTTP {code} error.",
        suggestion="Retry once; if it repeats, try `/model` or `/provider`.",
    )


def _classify_network_error(exc: Exception) -> ProviderError:
    raw = str(exc)
    low = raw.lower()
    if isinstance(exc, json.JSONDecodeError):
        return ProviderError(
            f"Invalid JSON from provider: {exc}",
            category="bad_response",
            cause="The server replied with non-JSON text (often a proxy page, login wall, or wrong custom endpoint).",
            suggestion="Check your internet/captive portal or verify the base URL in `PROVIDERS.md`.",
        )
    if isinstance(exc, (socket.timeout, TimeoutError)) or "timed out" in low:
        return ProviderError(
            f"Request timed out: {raw}",
            category="timeout",
            cause="The connection was too slow or the model took too long to answer.",
            suggestion="Check your connection speed, retry, or choose a faster model with `/model`.",
        )
    if isinstance(exc, ssl.SSLError) or "ssl" in low or "certificate" in low:
        return ProviderError(
            f"SSL/TLS error: {raw}",
            category="ssl_error",
            cause="TLS certificate verification failed (common on strict firewalls, wrong system clock, or MITM proxies).",
            suggestion="Check your system date/time and network firewall settings.",
        )
    if "connection refused" in low or "actively refused" in low:
        return ProviderError(
            f"Connection refused: {raw}",
            category="connection_refused",
            cause="No server is listening at that address (for local Ollama / LM Studio, it may not be started yet).",
            suggestion="Start your local AI server (e.g. `ollama serve`) or switch provider with `/provider`.",
        )
    if (
        isinstance(exc, socket.gaierror)
        or any(k in low for k in (
            "name or service not known",
            "temporary failure in name resolution",
            "network is unreachable",
            "nodename nor servname",
            "getaddrinfo failed",
            "no route to host",
        ))
    ):
        return ProviderError(
            f"No internet / DNS error: {raw}",
            category="no_internet",
            cause="No internet connection, Wi-Fi dropped, or DNS couldn't resolve the provider's server.",
            suggestion="Reconnect to Wi-Fi/Ethernet and retry — `dysfunc manual` also works 100% offline!",
        )
    return ProviderError(
        f"Network/response error: {raw}",
        category="network_error",
        cause="Couldn't complete the request to the AI provider.",
        suggestion="Check your internet connection and retry, or run `dysfunc manual` offline.",
    )


def format_error_diagnosis(exc: ProviderError) -> tuple[str, str, str]:
    """Return crisp (title, cause, suggestion) tuple for terminal error cards."""
    titles = {
        "no_internet": "NO INTERNET / DNS FAILURE",
        "connection_refused": "CONNECTION REFUSED",
        "timeout": "REQUEST TIMED OUT",
        "ssl_error": "SSL / TLS CERTIFICATE ERROR",
        "invalid_api_key": "INVALID API KEY (HTTP 401)",
        "missing_account_id": "CLOUDFLARE ACCOUNT ID MISSING",
        "quota_exhausted": "QUOTA / CREDITS DEPLETED",
        "rate_limited": "RATE LIMIT HIT (HTTP 429)",
        "forbidden": "ACCESS DENIED (HTTP 403)",
        "not_found": "MODEL / ENDPOINT NOT FOUND (HTTP 404)",
        "context_too_large": "CONTEXT TOO LARGE (HTTP 413)",
        "bad_request": "BAD REQUEST (HTTP 400/422)",
        "server_outage": "PROVIDER OUTAGE / OVERLOADED",
        "bad_response": "UNEXPECTED RESPONSE FORMAT",
    }
    label = titles.get(exc.category, f"API ERROR ({exc.status_code})" if exc.status_code else "API ERROR")
    return label, exc.cause, exc.suggestion


HttpPostFn = Callable[[str, dict[str, str], dict[str, Any], float], dict[str, Any]]
HttpGetFn = Callable[[str, dict[str, str], float], dict[str, Any]]


def default_http_post(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float = 90.0) -> dict[str, Any]:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="ignore")[:600]
        except OSError:
            pass
        raise _classify_http_error(exc.code, err_body, str(exc.reason)) from exc
    except (urllib.error.URLError, OSError, json.JSONDecodeError, ssl.SSLError, TimeoutError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, Exception) else exc
        raise _classify_network_error(reason) from exc


def default_http_get(url: str, headers: dict[str, str], timeout: float = 10.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="ignore")[:600]
        except OSError:
            pass
        raise _classify_http_error(exc.code, err_body, str(exc.reason)) from exc
    except (urllib.error.URLError, OSError, json.JSONDecodeError, ssl.SSLError, TimeoutError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, Exception) else exc
        raise _classify_network_error(reason) from exc


def _fmt_ctx(ctx: Any) -> str:
    try:
        n = int(ctx)
    except (TypeError, ValueError):
        return ""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M ctx"
    if n >= 1_000:
        return f"{round(n / 1_000)}k ctx"
    return f"{n} ctx" if n > 0 else ""


def _parse_created_ts(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        s = value.strip().replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(s).timestamp()
        except ValueError:
            pass
    return 0.0


_DATE_YYYYMMDD_RE = re.compile(r"(?<!\d)(202[3-9])[-_]?([01]\d)[-_]?([0-3]\d)(?!\d)")
_DATE_MMYYYY_RE = re.compile(r"(?<!\d)([01]\d)[-_](202[3-9])(?!\d)")
_DATE_YYYYMM_RE = re.compile(r"(?<!\d)(202[3-9])[-_]([01]\d)(?!\d)")
_VERSION_NUM_RE = re.compile(r"(?:^|[-_/v])(\d+(?:\.\d+)?)(?=$|[-_/a-z])")


def _model_recency_key(model_id: str, created_ts: float = 0.0) -> tuple[float, int, float, str]:
    """
    Sort newer / higher-version models to the TOP consistently across every provider.
    Uses real API `created` timestamp first, then embedded date stamps, then version numbers.
    """
    mid = model_id.lower()
    date_score = 0
    m = _DATE_YYYYMMDD_RE.search(mid)
    if m:
        date_score = int(m.group(1)) * 10000 + int(m.group(2)) * 100 + int(m.group(3))
    else:
        m2 = _DATE_MMYYYY_RE.search(mid)
        if m2:
            date_score = int(m2.group(2)) * 10000 + int(m2.group(1)) * 100
        else:
            m3 = _DATE_YYYYMM_RE.search(mid)
            if m3:
                date_score = int(m3.group(1)) * 10000 + int(m3.group(2)) * 100

    ver_score = 0.0
    for vm in _VERSION_NUM_RE.finditer(mid):
        try:
            v = float(vm.group(1))
            if v < 100:  # ignore huge numbers like 70b/405b/20250514
                ver_score = max(ver_score, v)
        except ValueError:
            pass

    return (-created_ts, -date_score, -ver_score, mid)


def fetch_models(
    provider: str,
    api_key: str = "",
    base_url: str = "",
    http_get: HttpGetFn = default_http_get,
    timeout: float = 10.0,
    *,
    account_id: str = "",
    gateway_id: str = "",
) -> list[tuple[str, str]]:
    """
    Fetch live model IDs directly from the provider's API, sorted with NEWER models at the top!
    Returns list of (model_id, detail) tuples.
    """
    pid = provider.lower()
    headers = {"Accept": "application/json", "User-Agent": f"DysFunction/{__version__}"}

    if pid == "cohere":
        url = "https://api.cohere.com/v1/models?endpoint=chat"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        data = http_get(url, headers, timeout)
        ranked: list[tuple[tuple[float, int, float, str], str, str]] = []
        for item in data.get("models") or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            mid = str(item["name"])
            ts = _parse_created_ts(item.get("created_at") or item.get("created"))
            parts = []
            ctx_lbl = _fmt_ctx(item.get("context_length"))
            if ctx_lbl:
                parts.append(ctx_lbl)
            feats = item.get("features") or []
            if isinstance(feats, list) and "reasoning" in feats:
                parts.append("reasoning")
            if isinstance(feats, list) and "tools" in feats:
                parts.append("tools")
            ranked.append((_model_recency_key(mid, ts), mid, " · ".join(parts) or "Cohere live model"))
        ranked.sort(key=lambda x: x[0])
        return [(mid, desc) for _, mid, desc in ranked]

    if pid == "gemini":
        url = "https://generativelanguage.googleapis.com/v1beta/models"
        if api_key:
            headers["x-goog-api-key"] = api_key
        data = http_get(url, headers, timeout)
        ranked = []
        for item in data.get("models") or []:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
            raw_name = str(item.get("name", ""))
            mid = raw_name.split("/", 1)[1] if raw_name.startswith("models/") else raw_name
            if not mid:
                continue
            ts = _parse_created_ts(item.get("created") or item.get("updateTime"))
            parts = []
            disp = str(item.get("displayName", "")).strip()
            if disp and disp.lower() != mid.lower():
                parts.append(disp)
            ctx_lbl = _fmt_ctx(item.get("inputTokenLimit"))
            if ctx_lbl:
                parts.append(ctx_lbl)
            ranked.append((_model_recency_key(mid, ts), mid, " · ".join(parts) or "Gemini live model"))
        ranked.sort(key=lambda x: x[0])
        return [(mid, desc) for _, mid, desc in ranked]

    if pid == "groq":
        url = (base_url.rstrip("/") if base_url else "https://api.groq.com/openai/v1") + "/models"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        data = http_get(url, headers, timeout)
        ranked = []
        for item in data.get("data") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            mid = str(item["id"])
            ts = _parse_created_ts(item.get("created"))
            parts = []
            owned = str(item.get("owned_by", "")).strip()
            if owned:
                parts.append(owned)
            ctx_lbl = _fmt_ctx(item.get("context_window"))
            if ctx_lbl:
                parts.append(ctx_lbl)
            ranked.append((_model_recency_key(mid, ts), mid, " · ".join(parts) or "Groq live model"))
        ranked.sort(key=lambda x: x[0])
        return [(mid, desc) for _, mid, desc in ranked]

    if pid == "openrouter":
        url = (base_url.rstrip("/") if base_url else "https://openrouter.ai/api/v1") + "/models"
        headers["HTTP-Referer"] = "https://github.com/SimplStudios/DysFunc"
        headers["X-Title"] = "DysFunction"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        data = http_get(url, headers, timeout)
        or_ranked: list[tuple[tuple[int, float, int, float, str], str, str]] = []
        for item in data.get("data") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            mid = str(item["id"])
            ts = _parse_created_ts(item.get("created"))
            is_free = False
            parts = []
            pricing = item.get("pricing") or {}
            if isinstance(pricing, dict):
                try:
                    p_in = float(pricing.get("prompt", "1"))
                    p_out = float(pricing.get("completion", "1"))
                    if p_in == 0.0 and p_out == 0.0:
                        is_free = True
                        parts.append("FREE")
                except (TypeError, ValueError):
                    pass
            ctx_lbl = _fmt_ctx(item.get("context_length"))
            if ctx_lbl:
                parts.append(ctx_lbl)
            name = str(item.get("name", "")).strip()
            if name and len(name) <= 44 and name.lower() != mid.lower():
                parts.append(name)
            rec = _model_recency_key(mid, ts)
            # Free models first, newest models at the top of both Free & Paid!
            or_ranked.append(((0 if is_free else 1,) + rec, mid, " · ".join(parts) or "OpenRouter live model"))
        or_ranked.sort(key=lambda x: x[0])
        return [(mid, desc) for _, mid, desc in or_ranked]

    if pid == "cloudflare":
        acct = account_id.strip()
        if not acct:
            raise ProviderError(
                "Cloudflare Account ID is required to fetch Workers AI models.",
                category="missing_account_id",
                cause="Cloudflare Workers AI needs both your scoped API Token and your Account ID.",
                suggestion="Set your Account ID with `/cloudflare`, `/provider`, or `dysfunc settings` (or export CLOUDFLARE_ACCOUNT_ID).",
            )
        safe_acct = urllib.parse.quote(acct, safe="")
        api_root = base_url.rstrip("/") if base_url else "https://api.cloudflare.com/client/v4"
        url = f"{api_root}/accounts/{safe_acct}/ai/models/search?task=Text%20Generation&per_page=100"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if gateway_id.strip():
            headers["cf-aig-gateway-id"] = gateway_id.strip()
        data = http_get(url, headers, timeout)
        if isinstance(data, dict) and data.get("success") is False:
            errs = data.get("errors") or []
            err_msg = "; ".join(str(e.get("message", e)) for e in errs if e) if isinstance(errs, list) else str(errs)
            raise ProviderError(
                f"Cloudflare API error: {err_msg or 'request unsuccessful'}",
                category="bad_request",
                cause="Cloudflare rejected the model catalog request.",
                suggestion="Verify your Account ID and make sure your scoped token has `Workers AI - Read` + `Workers AI - Edit`.",
            )
        raw_cf = data.get("result") if isinstance(data.get("result"), list) else []
        cf_ranked: list[tuple[tuple[float, int, float, str], str, str]] = []
        for item in raw_cf:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("name") or item.get("id") or "").strip()
            if not mid:
                continue
            ts = _parse_created_ts(item.get("created") or item.get("created_at") or item.get("modified_at"))
            parts = []
            props = item.get("properties")
            if isinstance(props, list):
                for pr in props:
                    if not isinstance(pr, dict):
                        continue
                    prop_id = str(pr.get("property_id", "")).lower()
                    pval = pr.get("value")
                    if prop_id == "context_window":
                        ctx_lbl = _fmt_ctx(pval)
                        if ctx_lbl:
                            parts.append(ctx_lbl)
                    elif prop_id == "function_calling" and str(pval).lower() in ("true", "1"):
                        parts.append("tools")
                    elif prop_id == "beta" and str(pval).lower() in ("true", "1"):
                        parts.append("beta")
            if not parts:
                desc = str(item.get("description", "")).strip()
                if desc:
                    short = desc if len(desc) <= 52 else desc[:49].rstrip() + "..."
                    parts.append(short)
            cf_ranked.append((_model_recency_key(mid, ts), mid, " · ".join(parts) or "Workers AI model"))
        cf_ranked.sort(key=lambda x: x[0])
        return [(mid, desc) for _, mid, desc in cf_ranked]

    # Custom OpenAI-compatible provider
    norm = base_url.strip().rstrip("/")
    if not norm:
        raise ProviderError(
            f"No base_url configured for custom provider '{provider}'.",
            category="not_found",
            cause=f"Custom provider '{provider}' is missing its endpoint URL.",
            suggestion="Set `base_url:` in `PROVIDERS.md`.",
        )
    if norm.endswith("/chat/completions"):
        norm = norm[: -len("/chat/completions")].rstrip("/")
    url = norm if norm.endswith("/models") else f"{norm}/models"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    data = http_get(url, headers, timeout)
    raw_list = data.get("data") if isinstance(data.get("data"), list) else (data.get("models") if isinstance(data.get("models"), list) else [])
    ranked = []
    for item in raw_list:
        if isinstance(item, str):
            ranked.append((_model_recency_key(item, 0.0), item, "Live model"))
            continue
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or item.get("name") or "").strip()
        if not mid:
            continue
        ts = _parse_created_ts(item.get("created") or item.get("modified_at") or item.get("created_at"))
        parts = []
        ctx_lbl = _fmt_ctx(item.get("context_window") or item.get("context_length"))
        if ctx_lbl:
            parts.append(ctx_lbl)
        owned = str(item.get("owned_by", "")).strip()
        if owned:
            parts.append(owned)
        ranked.append((_model_recency_key(mid, ts), mid, " · ".join(parts) or "Live model"))
    ranked.sort(key=lambda x: x[0])
    return [(mid, desc) for _, mid, desc in ranked]


def _filtered_specs(exclude_names: set[str] | None = None) -> list[Any]:
    if not exclude_names:
        return list(TOOL_SPECS)
    return [t for t in TOOL_SPECS if t.name not in exclude_names]


def _compact_schema(params: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(params, dict):
        return params
    if "required" in params and not params.get("required"):
        return {k: v for k, v in params.items() if k != "required"}
    return params


def build_cohere_tools(exclude_names: set[str] | None = None) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": _compact_schema(t.parameters),
            },
        }
        for t in _filtered_specs(exclude_names)
    ]


def build_openai_tools(exclude_names: set[str] | None = None) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": _compact_schema(t.parameters),
            },
        }
        for t in _filtered_specs(exclude_names)
    ]


def build_gemini_tools(exclude_names: set[str] | None = None) -> list[dict[str, Any]]:
    decls = [
        {
            "name": t.name,
            "description": t.description,
            "parameters": _compact_schema(t.parameters),
        }
        for t in _filtered_specs(exclude_names)
    ]
    return [{"functionDeclarations": decls}]


def _safe_parse_args(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def call_cohere(
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    exclude_tools: set[str] | None = None,
) -> AIResponse:
    """Call Cohere v2 Chat API with tool calling and optional thinking block support."""
    url = "https://api.cohere.com/v2/chat"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"DysFunction/{__version__}",
    }
    co_tools = build_cohere_tools(exclude_tools)
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
    }
    if co_tools:
        payload["tools"] = co_tools
    if "reasoning" in model.lower():
        payload["thinking"] = {"type": "enabled" if thinking_enabled else "disabled"}

    data = http_post(url, headers, payload, 90.0)
    message = data.get("message", {}) if isinstance(data, dict) else {}

    thinking_parts: list[str] = []
    text_parts: list[str] = []
    content = message.get("content")
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "thinking" and block.get("thinking"):
                thinking_parts.append(str(block["thinking"]))
            elif btype == "text" and block.get("text"):
                text_parts.append(str(block["text"]))
    elif isinstance(content, str):
        text_parts.append(content)

    tool_calls: list[ToolCall] = []
    raw_tcs = message.get("tool_calls") or []
    for tc in raw_tcs:
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function", {})
        name = str(fn.get("name", ""))
        args = _safe_parse_args(fn.get("arguments"))
        tool_calls.append(ToolCall(call_id=str(tc.get("id", name)), name=name, arguments=args))

    assistant_turn: dict[str, Any] = {"role": "assistant"}
    if message.get("tool_plan"):
        thinking_parts.append(str(message["tool_plan"]))
        assistant_turn["tool_plan"] = message["tool_plan"]
    if raw_tcs:
        assistant_turn["tool_calls"] = raw_tcs
    if content:
        assistant_turn["content"] = content

    return AIResponse(
        text="\n".join(text_parts).strip(),
        thinking="\n".join(thinking_parts).strip(),
        tool_calls=tool_calls,
        raw_content=assistant_turn,
    )


def call_gemini(
    api_key: str,
    model: str,
    system_prompt: str,
    contents: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    exclude_tools: set[str] | None = None,
) -> AIResponse:
    """Call Gemini REST generateContent API with function declarations & optional thinking thoughts."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
        "User-Agent": f"DysFunction/{__version__}",
    }
    ge_tools = build_gemini_tools(exclude_tools)
    payload: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {
            "thinkingConfig": {"includeThoughts": bool(thinking_enabled)},
        },
    }
    if ge_tools and ge_tools[0].get("functionDeclarations"):
        payload["tools"] = ge_tools

    data = http_post(url, headers, payload, 90.0)
    candidates = data.get("candidates") or []
    if not candidates:
        raise ProviderError(
            "Gemini returned no candidates.",
            category="bad_response",
            cause="Gemini returned an empty response (possibly safety-filtered or temporary hiccup).",
            suggestion="Rephrase slightly or retry.",
        )
    content_obj = candidates[0].get("content", {})
    parts = content_obj.get("parts") or []

    thinking_parts: list[str] = []
    text_parts: list[str] = []
    tool_calls: list[ToolCall] = []

    for idx, part in enumerate(parts):
        if not isinstance(part, dict):
            continue
        if part.get("thought") and part.get("text"):
            thinking_parts.append(str(part["text"]))
        elif "text" in part and part.get("text"):
            text_parts.append(str(part["text"]))
        if "functionCall" in part:
            fc = part["functionCall"]
            name = str(fc.get("name", ""))
            args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
            tool_calls.append(ToolCall(call_id=f"{name}_{idx}", name=name, arguments=args))

    return AIResponse(
        text="\n".join(text_parts).strip(),
        thinking="\n".join(thinking_parts).strip(),
        tool_calls=tool_calls,
        raw_content={"role": "model", "parts": parts},
    )


_NO_CACHE_CONTROL_ENDPOINTS: set[tuple[str, str]] = set()
_NO_REASONING_EFFORT_ENDPOINTS: set[tuple[str, str]] = set()


def reset_provider_compat_caches() -> None:
    """Clear learned endpoint fallback caches (useful in tests or after proxy changes)."""
    _NO_CACHE_CONTROL_ENDPOINTS.clear()
    _NO_REASONING_EFFORT_ENDPOINTS.clear()


def _is_reasoning_model(model: str) -> bool:
    low = (model or "").lower()
    return any(tok in low for tok in ("gpt-oss", "o1-", "o3-", "o4-", "/o1", "/o3", "/o4", "-r1", "deepseek-r1", "qwq", "reasoner", "thinking"))


def _with_cache_control(messages: list[dict[str, Any]], chat_url: str) -> tuple[list[dict[str, Any]], bool]:
    """
    Attach ephemeral cache_control on system text block for caching providers or long prompts.
    Never mutates the caller's messages list. Returns (payload_messages, applied).
    """
    if not messages:
        return messages, False
    first = messages[0]
    if not isinstance(first, dict) or first.get("role") != "system" or not isinstance(first.get("content"), str):
        return messages, False
    sys_text = first["content"]
    host_l = (chat_url or "").lower()
    should_attach = ("openrouter.ai" in host_l) or ("anthropic" in host_l) or (len(sys_text) >= 1200)
    if not should_attach:
        return messages, False
    updated_first = {
        **first,
        "content": [
            {
                "type": "text",
                "text": sys_text,
                "cache_control": {"type": "ephemeral"},
            }
        ],
    }
    return [updated_first, *messages[1:]], True


def call_openai_compat(
    chat_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    extra_headers: dict[str, str] | None = None,
    auth_required: bool = True,
    exclude_tools: set[str] | None = None,
) -> AIResponse:
    """Call any OpenAI-compatible Chat Completions endpoint with automatic cache_control & reasoning_effort 400/422 fallback."""
    if auth_required and not api_key:
        raise ProviderError(
            "API key is required for this provider.",
            category="invalid_api_key",
            cause="No API key is saved for the active provider.",
            suggestion="Add your API key with `/keys` or `dysfunc settings`.",
        )
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"DysFunction/{__version__}",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        headers.update(extra_headers)

    oa_tools = build_openai_tools(exclude_tools)
    ep_key = (chat_url, model)
    use_cc = ep_key not in _NO_CACHE_CONTROL_ENDPOINTS
    use_re = (not thinking_enabled) and _is_reasoning_model(model) and (ep_key not in _NO_REASONING_EFFORT_ENDPOINTS)

    data: dict[str, Any] | None = None
    for _attempt in range(3):
        send_msgs = messages
        applied_cc = False
        if use_cc:
            send_msgs, applied_cc = _with_cache_control(messages, chat_url)
        payload: dict[str, Any] = {
            "model": model,
            "messages": send_msgs,
        }
        if oa_tools:
            payload["tools"] = oa_tools
            payload["tool_choice"] = "auto"
        if use_re:
            payload["reasoning_effort"] = "low"
        try:
            data = http_post(chat_url, headers, payload, 90.0)
            break
        except ProviderError as exc:
            if exc.status_code not in (400, 422):
                raise
            err_l = (str(exc) + " " + (exc.cause or "")).lower()
            if applied_cc and (
                "cache_control" in err_l
                or "content" in err_l
                or "string" in err_l
                or "array" in err_l
                or not use_re
            ):
                _NO_CACHE_CONTROL_ENDPOINTS.add(ep_key)
                use_cc = False
                continue
            if use_re:
                _NO_REASONING_EFFORT_ENDPOINTS.add(ep_key)
                use_re = False
                continue
            raise
    if data is None:
        raise ProviderError("Provider request failed.", category="bad_request")
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError(
            "Provider returned no choices.",
            category="bad_response",
            cause="The API responded with an empty choices list.",
            suggestion="Retry or pick another model with `/model`.",
        )
    message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}

    thinking_parts: list[str] = []
    for key in ("reasoning_content", "reasoning"):
        val = message.get(key)
        if isinstance(val, str) and val.strip():
            thinking_parts.append(val.strip())

    raw_content = message.get("content")
    text_parts: list[str] = []
    if isinstance(raw_content, str):
        text_parts.append(raw_content)
    elif isinstance(raw_content, list):
        for block in raw_content:
            if isinstance(block, dict):
                if block.get("type") in ("reasoning", "thinking") and block.get("text"):
                    thinking_parts.append(str(block["text"]))
                elif block.get("type") == "text" and block.get("text"):
                    text_parts.append(str(block["text"]))

    tool_calls: list[ToolCall] = []
    raw_tcs = message.get("tool_calls") or []
    clean_tcs: list[dict[str, Any]] = []
    for idx, tc in enumerate(raw_tcs):
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function", {}) if isinstance(tc.get("function"), dict) else {}
        name = str(fn.get("name", ""))
        args = _safe_parse_args(fn.get("arguments"))
        cid = str(tc.get("id") or f"call_{idx}_{name}")
        tool_calls.append(ToolCall(call_id=cid, name=name, arguments=args))
        clean_tcs.append({
            "id": cid,
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, separators=(",", ":"), ensure_ascii=False)},
        })

    assistant_turn: dict[str, Any] = {"role": "assistant"}
    text_joined = "\n".join(text_parts).strip()
    if text_joined:
        assistant_turn["content"] = text_joined
    elif clean_tcs:
        assistant_turn["content"] = None
    if clean_tcs:
        assistant_turn["tool_calls"] = clean_tcs

    return AIResponse(
        text=text_joined,
        thinking="\n".join(thinking_parts).strip(),
        tool_calls=tool_calls,
        raw_content=assistant_turn,
    )


def call_groq(
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    exclude_tools: set[str] | None = None,
) -> AIResponse:
    return call_openai_compat(
        chat_url="https://api.groq.com/openai/v1/chat/completions",
        api_key=api_key,
        model=model,
        messages=messages,
        http_post=http_post,
        thinking_enabled=thinking_enabled,
        auth_required=True,
        exclude_tools=exclude_tools,
    )


def call_openrouter(
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    exclude_tools: set[str] | None = None,
) -> AIResponse:
    return call_openai_compat(
        chat_url="https://openrouter.ai/api/v1/chat/completions",
        api_key=api_key,
        model=model,
        messages=messages,
        http_post=http_post,
        thinking_enabled=thinking_enabled,
        extra_headers={
            "HTTP-Referer": "https://github.com/SimplStudios/DysFunc",
            "X-Title": "DysFunction",
        },
        auth_required=True,
        exclude_tools=exclude_tools,
    )


def call_cloudflare(
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    *,
    account_id: str,
    gateway_id: str = "",
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    exclude_tools: set[str] | None = None,
) -> AIResponse:
    """Call Cloudflare Workers AI via its OpenAI-compatible Chat Completions endpoint."""
    acct = account_id.strip()
    if not acct:
        raise ProviderError(
            "Cloudflare Account ID is required.",
            category="missing_account_id",
            cause="Cloudflare Workers AI needs your Account ID in addition to your scoped API Token.",
            suggestion="Run `/cloudflare`, `/provider`, or `dysfunc settings` (or export CLOUDFLARE_ACCOUNT_ID).",
        )
    safe_acct = urllib.parse.quote(acct, safe="")
    chat_url = f"https://api.cloudflare.com/client/v4/accounts/{safe_acct}/ai/v1/chat/completions"
    extra: dict[str, str] | None = None
    gw = gateway_id.strip()
    if gw:
        extra = {"cf-aig-gateway-id": gw}
    return call_openai_compat(
        chat_url=chat_url,
        api_key=api_key,
        model=model,
        messages=messages,
        http_post=http_post,
        thinking_enabled=thinking_enabled,
        extra_headers=extra,
        auth_required=True,
        exclude_tools=exclude_tools,
    )


def call_custom(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    auth_required: bool = True,
    exclude_tools: set[str] | None = None,
) -> AIResponse:
    norm = base_url.strip().rstrip("/")
    if not norm:
        raise ProviderError("No base_url configured for custom provider.")
    chat_url = norm if norm.endswith("/chat/completions") else f"{norm}/chat/completions"
    return call_openai_compat(
        chat_url=chat_url,
        api_key=api_key,
        model=model,
        messages=messages,
        http_post=http_post,
        thinking_enabled=thinking_enabled,
        auth_required=auth_required,
        exclude_tools=exclude_tools,
    )
