"""Zero-dependency REST adapters & live model fetchers for Cohere, Gemini, Groq, OpenRouter & custom providers."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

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
    raw_content: Any = None  # Provider-specific assistant turn payload for clean history round-tripping


class ProviderError(RuntimeError):
    """Raised when an AI provider API call fails cleanly."""


class RateLimitError(ProviderError):
    """Raised on HTTP 429 or explicit per-minute/token rate limits."""


class QuotaExhaustedError(ProviderError):
    """Raised on HTTP 402 or exhausted API credits / token quota."""


def _classify_http_error(code: int, body: str, reason: str) -> ProviderError:
    msg = f"HTTP {code}: {body or reason}"
    low = (body or reason or "").lower()
    if code == 402 or any(k in low for k in ("insufficient", "quota exceeded", "billing", "credit", "out of tokens", "trial key")):
        return QuotaExhaustedError(msg)
    if code == 429 or any(k in low for k in ("rate limit", "too many requests", "resource_exhausted", "tokens per minute")):
        return RateLimitError(msg)
    return ProviderError(msg)


HttpPostFn = Callable[[str, dict[str, str], dict[str, Any], float], dict[str, Any]]
HttpGetFn = Callable[[str, dict[str, str], float], dict[str, Any]]


def default_http_post(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float = 90.0) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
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
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        raise ProviderError(f"Network/response error: {exc}") from exc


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
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        raise ProviderError(f"Network/response error: {exc}") from exc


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


def fetch_models(
    provider: str,
    api_key: str = "",
    base_url: str = "",
    http_get: HttpGetFn = default_http_get,
    timeout: float = 10.0,
) -> list[tuple[str, str]]:
    """
    Fetch live model IDs directly from the provider's API (never hardcoded!).
    Returns a sorted list of (model_id, detail) tuples.
    """
    pid = provider.lower()
    headers = {"Accept": "application/json", "User-Agent": "DysFunc/2.4.0"}

    if pid == "cohere":
        url = "https://api.cohere.com/v1/models?endpoint=chat"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        data = http_get(url, headers, timeout)
        models_out: list[tuple[str, str]] = []
        for item in data.get("models") or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            mid = str(item["name"])
            parts = []
            ctx_lbl = _fmt_ctx(item.get("context_length"))
            if ctx_lbl:
                parts.append(ctx_lbl)
            feats = item.get("features") or []
            if isinstance(feats, list) and "reasoning" in feats:
                parts.append("reasoning")
            if isinstance(feats, list) and "tools" in feats:
                parts.append("tools")
            models_out.append((mid, " · ".join(parts) or "Cohere live model"))
        models_out.sort(key=lambda x: x[0])
        return models_out

    if pid == "gemini":
        url = "https://generativelanguage.googleapis.com/v1beta/models"
        if api_key:
            headers["x-goog-api-key"] = api_key
        data = http_get(url, headers, timeout)
        models_out = []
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
            parts = []
            disp = str(item.get("displayName", "")).strip()
            if disp and disp.lower() != mid.lower():
                parts.append(disp)
            ctx_lbl = _fmt_ctx(item.get("inputTokenLimit"))
            if ctx_lbl:
                parts.append(ctx_lbl)
            models_out.append((mid, " · ".join(parts) or "Gemini live model"))
        models_out.sort(key=lambda x: x[0])
        return models_out

    if pid == "groq":
        url = (base_url.rstrip("/") if base_url else "https://api.groq.com/openai/v1") + "/models"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        data = http_get(url, headers, timeout)
        models_out = []
        for item in data.get("data") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            mid = str(item["id"])
            parts = []
            owned = str(item.get("owned_by", "")).strip()
            if owned:
                parts.append(owned)
            ctx_lbl = _fmt_ctx(item.get("context_window"))
            if ctx_lbl:
                parts.append(ctx_lbl)
            models_out.append((mid, " · ".join(parts) or "Groq live model"))
        models_out.sort(key=lambda x: x[0])
        return models_out

    if pid == "openrouter":
        url = (base_url.rstrip("/") if base_url else "https://openrouter.ai/api/v1") + "/models"
        headers["HTTP-Referer"] = "https://github.com/SimplStudios/DysFunc"
        headers["X-Title"] = "DysFunc"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        data = http_get(url, headers, timeout)
        models_out = []
        for item in data.get("data") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            mid = str(item["id"])
            parts = []
            pricing = item.get("pricing") or {}
            if isinstance(pricing, dict):
                try:
                    p_in = float(pricing.get("prompt", "1"))
                    p_out = float(pricing.get("completion", "1"))
                    if p_in == 0.0 and p_out == 0.0:
                        parts.append("FREE")
                except (TypeError, ValueError):
                    pass
            ctx_lbl = _fmt_ctx(item.get("context_length"))
            if ctx_lbl:
                parts.append(ctx_lbl)
            name = str(item.get("name", "")).strip()
            if name and len(name) <= 44 and name.lower() != mid.lower():
                parts.append(name)
            models_out.append((mid, " · ".join(parts) or "OpenRouter live model"))
        # Bubble free models to the top cleanly while keeping alphabetical order inside each group
        models_out.sort(key=lambda x: (0 if x[1].startswith("FREE") else 1, x[0]))
        return models_out

    # Custom OpenAI-compatible provider
    norm = base_url.strip().rstrip("/")
    if not norm:
        raise ProviderError(f"No base_url configured for custom provider '{provider}'.")
    if norm.endswith("/chat/completions"):
        norm = norm[: -len("/chat/completions")].rstrip("/")
    url = norm if norm.endswith("/models") else f"{norm}/models"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    data = http_get(url, headers, timeout)
    raw_list = data.get("data") if isinstance(data.get("data"), list) else (data.get("models") if isinstance(data.get("models"), list) else [])
    models_out = []
    for item in raw_list:
        if isinstance(item, str):
            models_out.append((item, "Live model"))
            continue
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or item.get("name") or "").strip()
        if not mid:
            continue
        parts = []
        ctx_lbl = _fmt_ctx(item.get("context_window") or item.get("context_length"))
        if ctx_lbl:
            parts.append(ctx_lbl)
        owned = str(item.get("owned_by", "")).strip()
        if owned:
            parts.append(owned)
        models_out.append((mid, " · ".join(parts) or "Live model"))
    models_out.sort(key=lambda x: x[0])
    return models_out


def build_cohere_tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in TOOL_SPECS
    ]


def build_openai_tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in TOOL_SPECS
    ]


def build_gemini_tools() -> list[dict[str, Any]]:
    decls = []
    for t in TOOL_SPECS:
        decls.append({
            "name": t.name,
            "description": t.description,
            "parameters": t.parameters,
        })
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
) -> AIResponse:
    """Call Cohere v2 Chat API with tool calling and optional thinking block support."""
    url = "https://api.cohere.com/v2/chat"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "tools": build_cohere_tools(),
    }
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
) -> AIResponse:
    """Call Gemini REST generateContent API with function declarations & optional thinking thoughts."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "tools": build_gemini_tools(),
        "generationConfig": {
            "thinkingConfig": {"includeThoughts": bool(thinking_enabled)},
        },
    }

    data = http_post(url, headers, payload, 90.0)
    candidates = data.get("candidates") or []
    if not candidates:
        raise ProviderError("Gemini returned no candidates.")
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


def call_openai_compat(
    chat_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    extra_headers: dict[str, str] | None = None,
    auth_required: bool = True,
) -> AIResponse:
    """
    Call any OpenAI-compatible Chat Completions endpoint
    (Groq, OpenRouter, Ollama, LM Studio, vLLM, Mistral, Together, DeepSeek, etc.).
    """
    if auth_required and not api_key:
        raise ProviderError("API key is required for this provider.")
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "DysFunc/2.4.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        headers.update(extra_headers)

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "tools": build_openai_tools(),
        "tool_choice": "auto",
    }

    data = http_post(chat_url, headers, payload, 90.0)
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError("Provider returned no choices.")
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
            "function": {
                "name": name,
                "arguments": json.dumps(args),
            },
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
) -> AIResponse:
    return call_openai_compat(
        chat_url="https://api.groq.com/openai/v1/chat/completions",
        api_key=api_key,
        model=model,
        messages=messages,
        http_post=http_post,
        thinking_enabled=thinking_enabled,
        auth_required=True,
    )


def call_openrouter(
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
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
            "X-Title": "DysFunc",
        },
        auth_required=True,
    )


def call_custom(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
    thinking_enabled: bool = True,
    auth_required: bool = True,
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
    )
