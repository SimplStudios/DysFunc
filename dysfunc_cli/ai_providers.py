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

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        category: str = "rate_limited",
        cause: str = "",
        suggestion: str = "",
        retry_after: float | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            category=category,
            cause=cause,
            suggestion=suggestion,
        )
        self.retry_after = retry_after


class QuotaExhaustedError(ProviderError):
    """Raised on HTTP 402 or exhausted API credits / token quota."""


def _parse_retry_after(body: str, headers: Any = None) -> float | None:
    """Extract wait duration in seconds from Retry-After header or provider error body."""
    if headers is not None:
        try:
            raw_hdr = headers.get("Retry-After") or headers.get("retry-after")
        except Exception:
            raw_hdr = None
        if raw_hdr is not None:
            try:
                val = float(str(raw_hdr).strip())
                if val > 0:
                    return val
            except ValueError:
                pass
    if body:
        m_min_sec = re.search(r"try again in\s+(\d+)m(\d+(?:\.\d+)?)s", body, re.IGNORECASE)
        if m_min_sec:
            return int(m_min_sec.group(1)) * 60.0 + float(m_min_sec.group(2))
        m_single = re.search(
            r"try again in\s+(\d+(?:\.\d+)?)\s*(ms|s|sec|secs|second|seconds|m|min|mins|minute|minutes)\b",
            body,
            re.IGNORECASE,
        )
        if m_single:
            num = float(m_single.group(1))
            unit = m_single.group(2).lower()
            if unit == "ms":
                return max(0.1, num / 1000.0)
            if unit.startswith("m"):
                return num * 60.0
            return num
    return None


def _classify_http_error(code: int, body: str, reason: str, headers: Any = None) -> ProviderError:
    snippet = re.sub(r"\s+", " ", (body or reason or "").strip())[:240]
    msg = f"HTTP {code}: {snippet}" if snippet else f"HTTP {code}"
    low = (body or reason or "").lower()

    if code == 402:
        return QuotaExhaustedError(
            msg,
            status_code=code,
            category="quota_exhausted",
            cause="This API key ran out of credits or hit its billing/token quota.",
            suggestion="Add a backup key with `/keys`, switch provider with `/provider`, or use `dysfunc manual` (0 tokens).",
        )
    # Check HTTP 429 and explicit rate-limit phrases BEFORE fuzzy quota keywords so Groq 429
    # upsell URLs (e.g. https://console.groq.com/settings/billing) are never misclassified as 402.
    if code == 429 or any(
        k in low
        for k in (
            "rate limit",
            "rate_limit_exceeded",
            "too many requests",
            "resource_exhausted",
            "tokens per minute",
            "requests per minute",
            "try again in",
        )
    ):
        retry_after = _parse_retry_after(body or "", headers=headers)
        wait_hint = (
            f"Wait ~{max(1, int(round(retry_after)))} seconds and retry"
            if retry_after is not None and retry_after > 0
            else "Wait ~15–60 seconds and retry"
        )
        return RateLimitError(
            msg,
            status_code=code,
            category="rate_limited",
            cause="You hit the provider's requests-per-minute or tokens-per-minute limit.",
            suggestion=f"{wait_hint}, add a backup key with `/keys` for auto-rotation, or try `/think off`.",
            retry_after=retry_after,
        )
    if any(k in low for k in ("insufficient", "quota exceeded", "billing", "credit", "out of tokens", "trial key")):
        return QuotaExhaustedError(
            msg,
            status_code=code,
            category="quota_exhausted",
            cause="This API key ran out of credits or hit its billing/token quota.",
            suggestion="Add a backup key with `/keys`, switch provider with `/provider`, or use `dysfunc manual` (0 tokens).",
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
        if "5006" in low or ("required properties at '/'" in low and "messages" not in low):
            return ProviderError(
                msg,
                status_code=code,
                category="non_chat_model",
                cause="This model isn't a chat model — it expects a special structured input format instead of normal chat messages.",
                suggestion="Run `/model` and switch to a chat model (like Llama, Qwen, Gemma, Mistral, or DeepSeek).",
            )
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
        raise _classify_http_error(exc.code, err_body, str(exc.reason), headers=getattr(exc, "headers", None)) from exc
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
        raise _classify_http_error(exc.code, err_body, str(exc.reason), headers=getattr(exc, "headers", None)) from exc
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
        non_chat_markers = (
            "clef", "bge-", "embedding", "embed", "reranker", "whisper", "melotts",
            "tts", "deepgram", "aura", "flux", "sdxl", "stable-diffusion",
            "dreamshaper", "inpainting", "resnet", "detr", "yolo", "uform",
            "bart", "m2m100", "indictrans", "llama-guard", "prompt-guard",
            "guard-", "moderation", "classifier", "distilbert", "deberta",
            "roberta", "bert-", "sentiment", "pii", "vqa", "vit-", "clip",
            "siglip", "turn-detector", "smart-turn", "pipecat", "trocr",
            "got-ocr", "ocr", "sam-", "segment", "leonardo", "lucid", "phoenix",
            "llava", "eval", "judge",
        )
        cf_ranked: list[tuple[tuple[float, int, float, str], str, str]] = []
        for item in raw_cf:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("name") or item.get("id") or "").strip()
            if not mid:
                continue
            mid_low = mid.lower()
            if any(bad in mid_low for bad in non_chat_markers):
                continue
            task_obj = item.get("task")
            if isinstance(task_obj, dict):
                tname = str(task_obj.get("name") or "").lower()
                if tname and not any(ok in tname for ok in ("text generation", "chat", "instruction", "llm")):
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


_THINK_TAG_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)


def _strip_think_tags(text: str) -> tuple[str, list[str]]:
    """Extract <think>...</think> blocks so old reasoning chains are never re-sent in chat history."""
    if not text or "<think" not in text.lower():
        return text, []
    found: list[str] = []

    def _collect(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        if inner:
            found.append(inner)
        return ""

    cleaned = _THINK_TAG_RE.sub(_collect, text).strip()
    return cleaned, found


def _compact_tool_calls_list(raw_tcs: list[Any]) -> list[dict[str, Any]]:
    """Serialize assistant tool_calls with whitespace-free JSON arguments across providers."""
    clean_tcs: list[dict[str, Any]] = []
    for idx, tc in enumerate(raw_tcs):
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function", {}) if isinstance(tc.get("function"), dict) else {}
        name = str(fn.get("name", ""))
        args = _safe_parse_args(fn.get("arguments"))
        cid = str(tc.get("id") or f"call_{idx}_{name}")
        clean_tcs.append({
            "id": cid,
            "type": str(tc.get("type") or "function"),
            "function": {"name": name, "arguments": json.dumps(args, separators=(",", ":"), ensure_ascii=False)},
        })
    return clean_tcs


def _compact_json_str_if_json(text: str) -> str:
    s = text.strip()
    if not s or (not (s.startswith("{") and s.endswith("}")) and not (s.startswith("[") and s.endswith("]"))):
        return text
    try:
        parsed = json.loads(s)
        compacted = json.dumps(parsed, separators=(",", ":"), ensure_ascii=False)
        return compacted if len(compacted) < len(text) else text
    except json.JSONDecodeError:
        return text


def _prune_cohere_thinking_blocks(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop old thinking blocks, stale tool_plan text, and JSON whitespace on the wire (never mutates caller history)."""
    out: list[dict[str, Any]] = []
    recent_cutoff = max(0, len(messages) - 2)
    for idx, m in enumerate(messages):
        if not isinstance(m, dict):
            out.append(m)
            continue
        role = m.get("role")
        if role == "tool" and isinstance(m.get("content"), str):
            comp = _compact_json_str_if_json(m["content"])
            out.append({**m, "content": comp} if comp != m["content"] else m)
            continue
        if role != "assistant":
            out.append(m)
            continue
        nm = dict(m)
        changed = False
        if idx < recent_cutoff and "tool_plan" in nm:
            nm.pop("tool_plan", None)
            changed = True
        if isinstance(nm.get("tool_calls"), list):
            comp_tcs = _compact_tool_calls_list(nm["tool_calls"])
            if comp_tcs != nm["tool_calls"]:
                nm["tool_calls"] = comp_tcs
                changed = True
        content = nm.get("content")
        if isinstance(content, list):
            kept: list[Any] = []
            for b in content:
                if isinstance(b, dict) and b.get("type") == "thinking":
                    changed = True
                    continue
                if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) and "<think" in b["text"].lower():
                    cleaned, _ = _strip_think_tags(b["text"])
                    changed = True
                    if cleaned:
                        kept.append({**b, "text": cleaned})
                    continue
                kept.append(b)
            if changed:
                if kept:
                    nm["content"] = kept
                else:
                    nm.pop("content", None)
        elif isinstance(content, str) and "<think" in content.lower():
            cleaned, _ = _strip_think_tags(content)
            changed = True
            if cleaned:
                nm["content"] = cleaned
            else:
                nm.pop("content", None)
        if not nm.get("content") and not nm.get("tool_calls"):
            nm["content"] = "(ok)"
            changed = True
        out.append(nm if changed else m)
    return out


def call_cohere(
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    exclude_tools: set[str] | None = None,
) -> AIResponse:
    """Call Cohere v2 Chat API with tool calling, pruned prior thinking/tool_plan, compact args & thinking control."""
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
        "messages": _prune_cohere_thinking_blocks(messages),
    }
    if co_tools:
        payload["tools"] = co_tools
    if "reasoning" in model.lower():
        payload["thinking"] = {"type": "enabled" if thinking_enabled else "disabled"}

    data = http_post(url, headers, payload, 90.0)
    message = data.get("message", {}) if isinstance(data, dict) else {}

    thinking_parts: list[str] = []
    text_parts: list[str] = []
    clean_content: list[dict[str, Any]] = []
    content = message.get("content")
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "thinking" and block.get("thinking"):
                thinking_parts.append(str(block["thinking"]))
            elif btype == "text" and block.get("text"):
                cleaned, extracted = _strip_think_tags(str(block["text"]))
                thinking_parts.extend(extracted)
                if cleaned:
                    text_parts.append(cleaned)
                    clean_content.append({**block, "text": cleaned})
            else:
                clean_content.append(block)
    elif isinstance(content, str):
        cleaned, extracted = _strip_think_tags(content)
        thinking_parts.extend(extracted)
        if cleaned:
            text_parts.append(cleaned)

    tool_calls: list[ToolCall] = []
    raw_tcs = message.get("tool_calls") or []
    clean_tcs: list[dict[str, Any]] = []
    for idx, tc in enumerate(raw_tcs):
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function", {}) if isinstance(tc.get("function"), dict) else {}
        name = str(fn.get("name", ""))
        args = _safe_parse_args(fn.get("arguments"))
        cid = str(tc.get("id") or f"{name}_{idx}")
        tool_calls.append(ToolCall(call_id=cid, name=name, arguments=args))
        clean_tcs.append({
            "id": cid,
            "type": str(tc.get("type") or "function"),
            "function": {"name": name, "arguments": json.dumps(args, separators=(",", ":"), ensure_ascii=False)},
        })

    assistant_turn: dict[str, Any] = {"role": "assistant"}
    if message.get("tool_plan"):
        thinking_parts.append(str(message["tool_plan"]))
        assistant_turn["tool_plan"] = message["tool_plan"]
    if clean_tcs:
        assistant_turn["tool_calls"] = clean_tcs
    if isinstance(content, list) and clean_content:
        assistant_turn["content"] = clean_content
    elif isinstance(content, str) and text_parts:
        assistant_turn["content"] = "\n".join(text_parts).strip()

    return AIResponse(
        text="\n".join(text_parts).strip(),
        thinking="\n".join(thinking_parts).strip(),
        tool_calls=tool_calls,
        raw_content=assistant_turn,
    )


def _compact_gemini_wire_contents(contents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip bloated empty fields on Gemini wire turns while keeping thoughtSignature intact."""
    out: list[dict[str, Any]] = []
    for turn in contents:
        if not isinstance(turn, dict):
            out.append(turn)
            continue
        parts = turn.get("parts")
        if not isinstance(parts, list):
            out.append(turn)
            continue
        new_parts: list[Any] = []
        changed = False
        for p in parts:
            if not isinstance(p, dict):
                new_parts.append(p)
                continue
            if "text" in p and isinstance(p["text"], str) and "<think" in p["text"].lower() and not p.get("thought"):
                cleaned, _ = _strip_think_tags(p["text"])
                changed = True
                if cleaned:
                    new_parts.append({**p, "text": cleaned})
                elif "thoughtSignature" in p or "functionCall" in p:
                    np = {k: v for k, v in p.items() if k != "text"}
                    new_parts.append(np)
                continue
            new_parts.append(p)
        out.append({**turn, "parts": new_parts} if changed else turn)
    return out


def call_gemini(
    api_key: str,
    model: str,
    system_prompt: str,
    contents: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    exclude_tools: set[str] | None = None,
) -> AIResponse:
    """Call Gemini REST generateContent API with static prefix alignment & thinkingBudget=0 fallback when off."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
        "User-Agent": f"DysFunction/{__version__}",
    }
    ge_tools = build_gemini_tools(exclude_tools)
    wire_contents = _compact_gemini_wire_contents(contents)
    use_budget = (not thinking_enabled) and (model not in _NO_THINKING_BUDGET_MODELS)
    data: dict[str, Any] | None = None
    for _attempt in range(2):
        think_cfg: dict[str, Any] = {"includeThoughts": bool(thinking_enabled)}
        if use_budget:
            think_cfg["thinkingBudget"] = 0
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": wire_contents,
            "generationConfig": {"thinkingConfig": think_cfg},
        }
        if ge_tools and ge_tools[0].get("functionDeclarations"):
            payload["tools"] = ge_tools
        try:
            data = http_post(url, headers, payload, 90.0)
            break
        except ProviderError as exc:
            if use_budget and exc.status_code in (400, 422):
                _NO_THINKING_BUDGET_MODELS.add(model)
                use_budget = False
                continue
            raise
    if data is None:
        raise ProviderError("Gemini request failed.", category="bad_request")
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
            cleaned, extracted = _strip_think_tags(str(part["text"]))
            thinking_parts.extend(extracted)
            if cleaned:
                text_parts.append(cleaned)
        if "functionCall" in part:
            fc = part["functionCall"]
            name = str(fc.get("name", ""))
            args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
            tool_calls.append(ToolCall(call_id=f"{name}_{idx}", name=name, arguments=args))

    # Preserve parts verbatim for Gemini (keeps encrypted thoughtSignature/signature valid across turns).
    return AIResponse(
        text="\n".join(text_parts).strip(),
        thinking="\n".join(thinking_parts).strip(),
        tool_calls=tool_calls,
        raw_content={"role": "model", "parts": parts},
    )


_NO_CACHE_CONTROL_ENDPOINTS: set[tuple[str, str]] = set()
_NO_TOOLS_CACHE_CONTROL_ENDPOINTS: set[tuple[str, str]] = set()
_NO_MSG_CACHE_CONTROL_ENDPOINTS: set[tuple[str, str]] = set()
_NO_REASONING_EFFORT_ENDPOINTS: set[tuple[str, str]] = set()
_NO_REASONING_FORMAT_ENDPOINTS: set[tuple[str, str]] = set()
_NO_OPENROUTER_REASONING_ENDPOINTS: set[tuple[str, str]] = set()
_NO_THINKING_BUDGET_MODELS: set[str] = set()


def reset_provider_compat_caches() -> None:
    """Clear learned endpoint fallback caches (useful in tests or after proxy changes)."""
    _NO_CACHE_CONTROL_ENDPOINTS.clear()
    _NO_TOOLS_CACHE_CONTROL_ENDPOINTS.clear()
    _NO_MSG_CACHE_CONTROL_ENDPOINTS.clear()
    _NO_REASONING_EFFORT_ENDPOINTS.clear()
    _NO_REASONING_FORMAT_ENDPOINTS.clear()
    _NO_OPENROUTER_REASONING_ENDPOINTS.clear()
    _NO_THINKING_BUDGET_MODELS.clear()


def _is_reasoning_model(model: str) -> bool:
    low = (model or "").lower()
    return any(
        tok in low
        for tok in (
            "gpt-oss",
            "o1-",
            "o3-",
            "o4-",
            "/o1",
            "/o3",
            "/o4",
            "gpt-5",
            "-r1",
            "deepseek-r1",
            "qwq",
            "qwen3",
            "gemini-2.5",
            "claude-3.7",
            "claude-4",
            "sonnet-4",
            "opus-4",
            "magistral",
            "nemotron",
            "glm-4.5",
            "glm-5",
            "reasoner",
            "thinking",
        )
    )


def _compact_openai_wire_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compact tool_call JSON arguments, strip stray <think> tags & compact JSON tool outputs without mutating history."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if not isinstance(m, dict):
            out.append(m)
            continue
        role = m.get("role")
        nm = dict(m)
        changed = False
        if role == "assistant":
            if isinstance(nm.get("tool_calls"), list):
                comp_tcs = _compact_tool_calls_list(nm["tool_calls"])
                if comp_tcs != nm["tool_calls"]:
                    nm["tool_calls"] = comp_tcs
                    changed = True
            if isinstance(nm.get("content"), str) and "<think" in nm["content"].lower():
                cleaned, _ = _strip_think_tags(nm["content"])
                nm["content"] = cleaned if cleaned else None
                changed = True
        elif role == "tool" and isinstance(nm.get("content"), str):
            comp_c = _compact_json_str_if_json(nm["content"])
            if comp_c != nm["content"]:
                nm["content"] = comp_c
                changed = True
        out.append(nm if changed else m)
    return out


def _with_cache_control(
    messages: list[dict[str, Any]],
    chat_url: str,
    *,
    attach_sys_bp: bool = True,
    attach_msg_bp: bool = False,
) -> tuple[list[dict[str, Any]], bool, bool]:
    """
    Attach ephemeral cache_control on system text block (and optional penultimate history turn on OpenRouter).
    Never mutates caller's messages list. Returns (payload_messages, sys_applied, msg_applied).
    """
    if not messages:
        return messages, False, False
    out = list(messages)
    sys_applied = False
    msg_applied = False
    first = out[0]
    host_l = (chat_url or "").lower()
    if attach_sys_bp and isinstance(first, dict) and first.get("role") == "system" and isinstance(first.get("content"), str):
        sys_text = first["content"]
        should_attach = ("openrouter.ai" in host_l) or ("anthropic" in host_l) or (len(sys_text) >= 1200)
        if should_attach:
            out[0] = {
                **first,
                "content": [
                    {
                        "type": "text",
                        "text": sys_text,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
            }
            sys_applied = True
    if attach_msg_bp and len(out) >= 5:
        for idx in range(len(out) - 2, 0, -1):
            m = out[idx]
            if isinstance(m, dict) and m.get("role") in ("user", "tool") and isinstance(m.get("content"), str) and m["content"]:
                out[idx] = {
                    **m,
                    "content": [
                        {
                            "type": "text",
                            "text": m["content"],
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                }
                msg_applied = True
                break
    return out, sys_applied, msg_applied


def _with_tools_cache_control(tools: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """Attach ephemeral cache_control on the trailing static tool schema so system+tools prefix caches together."""
    if not tools:
        return tools, False
    copied = list(tools)
    last = dict(copied[-1])
    last["cache_control"] = {"type": "ephemeral"}
    copied[-1] = last
    return copied, True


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
    """Call any OpenAI-compatible Chat Completions endpoint with multi-point cache_control, compact wire JSON, reasoning & <think> stripping + 400/422 fallbacks."""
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
    wire_msgs = _compact_openai_wire_messages(messages)
    ep_key = (chat_url, model)
    host_l = (chat_url or "").lower()
    is_openrouter = "openrouter.ai" in host_l
    is_anthropic = "anthropic" in host_l
    is_groq = "api.groq.com" in host_l
    is_reasoner = _is_reasoning_model(model)

    use_cc = ep_key not in _NO_CACHE_CONTROL_ENDPOINTS
    use_tools_cc = (is_openrouter or is_anthropic) and bool(oa_tools) and (ep_key not in _NO_TOOLS_CACHE_CONTROL_ENDPOINTS)
    use_msg_cc = is_openrouter and (len(wire_msgs) >= 5) and (ep_key not in _NO_MSG_CACHE_CONTROL_ENDPOINTS)
    use_or_reasoning = is_openrouter and (not thinking_enabled) and is_reasoner and (ep_key not in _NO_OPENROUTER_REASONING_ENDPOINTS)
    use_re = (not use_or_reasoning) and (not thinking_enabled) and is_reasoner and (ep_key not in _NO_REASONING_EFFORT_ENDPOINTS)
    use_rf = is_groq and is_reasoner and (ep_key not in _NO_REASONING_FORMAT_ENDPOINTS)

    data: dict[str, Any] | None = None
    for _attempt in range(7):
        send_msgs, applied_cc, applied_msg_cc = _with_cache_control(
            wire_msgs,
            chat_url,
            attach_sys_bp=use_cc,
            attach_msg_bp=use_msg_cc,
        )
        send_tools = oa_tools
        applied_tools_cc = False
        if send_tools and use_tools_cc:
            send_tools, applied_tools_cc = _with_tools_cache_control(send_tools)

        payload: dict[str, Any] = {
            "model": model,
            "messages": send_msgs,
        }
        if send_tools:
            payload["tools"] = send_tools
            payload["tool_choice"] = "auto"
        if use_or_reasoning:
            payload["reasoning"] = {"effort": "low", "exclude": True}
        elif use_re:
            payload["reasoning_effort"] = "low"
        if use_rf:
            payload["reasoning_format"] = "parsed"
        try:
            data = http_post(chat_url, headers, payload, 90.0)
            break
        except ProviderError as exc:
            if exc.status_code not in (400, 422) or exc.category == "non_chat_model":
                raise
            err_l = (str(exc) + " " + (exc.cause or "")).lower()
            no_reasoning_pending = (not use_re and not use_or_reasoning and not use_rf)
            if applied_tools_cc and ("tool" in err_l or "function" in err_l):
                _NO_TOOLS_CACHE_CONTROL_ENDPOINTS.add(ep_key)
                use_tools_cc = False
                continue
            if applied_msg_cc and (
                "cache_control" in err_l
                or "content" in err_l
                or "string" in err_l
                or "array" in err_l
                or no_reasoning_pending
            ):
                _NO_MSG_CACHE_CONTROL_ENDPOINTS.add(ep_key)
                use_msg_cc = False
                continue
            if applied_tools_cc and (
                "cache_control" in err_l
                or "additional" in err_l
                or "extra" in err_l
                or no_reasoning_pending
            ):
                _NO_TOOLS_CACHE_CONTROL_ENDPOINTS.add(ep_key)
                use_tools_cc = False
                continue
            if applied_cc and (
                "cache_control" in err_l
                or "content" in err_l
                or "string" in err_l
                or "array" in err_l
                or no_reasoning_pending
            ):
                _NO_CACHE_CONTROL_ENDPOINTS.add(ep_key)
                use_cc = False
                continue
            if use_rf and ("reasoning_format" in err_l or (not use_re and not use_or_reasoning)):
                _NO_REASONING_FORMAT_ENDPOINTS.add(ep_key)
                use_rf = False
                continue
            if use_or_reasoning:
                _NO_OPENROUTER_REASONING_ENDPOINTS.add(ep_key)
                use_or_reasoning = False
                if ep_key not in _NO_REASONING_EFFORT_ENDPOINTS:
                    use_re = True
                continue
            if use_re:
                _NO_REASONING_EFFORT_ENDPOINTS.add(ep_key)
                use_re = False
                continue
            if use_rf:
                _NO_REASONING_FORMAT_ENDPOINTS.add(ep_key)
                use_rf = False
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
        cleaned, extracted = _strip_think_tags(raw_content)
        thinking_parts.extend(extracted)
        if cleaned:
            text_parts.append(cleaned)
    elif isinstance(raw_content, list):
        for block in raw_content:
            if isinstance(block, dict):
                if block.get("type") in ("reasoning", "thinking") and block.get("text"):
                    thinking_parts.append(str(block["text"]))
                elif block.get("type") == "text" and block.get("text"):
                    cleaned, extracted = _strip_think_tags(str(block["text"]))
                    thinking_parts.extend(extracted)
                    if cleaned:
                        text_parts.append(cleaned)
    if not text_parts and isinstance(choices[0], dict) and isinstance(choices[0].get("text"), str):
        cleaned, extracted = _strip_think_tags(choices[0]["text"])
        thinking_parts.extend(extracted)
        if cleaned:
            text_parts.append(cleaned)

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
