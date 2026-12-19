"""Zero-dependency REST adapters for Cohere (v2 Chat API) and Gemini (REST generateContent)."""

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


HttpPostFn = Callable[[str, dict[str, str], dict[str, Any], float], dict[str, Any]]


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
        raise ProviderError(f"HTTP {exc.code}: {err_body or exc.reason}") from exc
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        raise ProviderError(f"Network/response error: {exc}") from exc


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


def build_gemini_tools() -> list[dict[str, Any]]:
    decls = []
    for t in TOOL_SPECS:
        decls.append({
            "name": t.name,
            "description": t.description,
            "parameters": t.parameters,
        })
    return [{"functionDeclarations": decls}]


def call_cohere(
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    http_post: HttpPostFn = default_http_post,
) -> AIResponse:
    """Call Cohere v2 Chat API with tool calling and thinking block support."""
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
    # Enable native reasoning blocks on reasoning-capable Cohere models
    if "reasoning" in model.lower():
        payload["thinking"] = {"type": "enabled"}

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
        raw_args = fn.get("arguments", "{}")
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError:
                args = {}
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            args = {}
        tool_calls.append(ToolCall(call_id=str(tc.get("id", name)), name=name, arguments=args))

    # Preserve assistant message cleanly for Cohere multi-turn tool loop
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
) -> AIResponse:
    """Call Gemini REST generateContent API with function declarations & thinking thoughts."""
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
            "thinkingConfig": {"includeThoughts": True},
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
