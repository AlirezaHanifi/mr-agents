"""Minimal OpenAI-compatible chat client on urllib."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol

from .config import LLMSettings

MAX_TOKENS = 1536
_ERROR_TEXT_LIMIT = 300


class LLMError(Exception):
    """The model server failed or answered with something unusable."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text, as the model wrote it


@dataclass(frozen=True)
class AssistantMessage:
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()


class ChatClient(Protocol):
    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str | dict[str, Any] | None = None,
    ) -> AssistantMessage: ...


class OpenAIClient:
    def __init__(self, settings: LLMSettings) -> None:
        self._settings = settings

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str | dict[str, Any] | None = None,
    ) -> AssistantMessage:
        body: dict[str, Any] = {
            "model": self._settings.model,
            "messages": messages,
            "tools": tools,
            "temperature": 0,
            "max_tokens": MAX_TOKENS,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if tool_choice is not None:
            body["tool_choice"] = tool_choice
        return _parse(self._post(json.dumps(body).encode()))

    def _post(self, data: bytes, retry: bool = True) -> bytes:
        headers = {"Content-Type": "application/json"}
        if self._settings.api_key:
            headers["Authorization"] = f"Bearer {self._settings.api_key}"
        url = f"{self._settings.base_url}/chat/completions"
        try:
            request = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(request, timeout=self._settings.timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            raise LLMError(f"HTTP {error.code}: {_server_message(error)}") from error
        except (OSError, http.client.HTTPException, ValueError) as error:
            cause = error.reason if isinstance(error, urllib.error.URLError) else error
            if isinstance(cause, ConnectionResetError) and retry:
                return self._post(data, retry=False)
            if isinstance(cause, TimeoutError):
                raise LLMError(f"timeout after {self._settings.timeout:g}s") from error
            raise LLMError(f"request failed: {cause}"[:_ERROR_TEXT_LIMIT]) from error


def _server_message(error: urllib.error.HTTPError) -> str:
    try:
        text = error.read(4096).decode(errors="replace")
    except (OSError, http.client.HTTPException):
        return str(error.reason)
    try:
        payload = json.loads(text)
        detail = payload.get("error", payload)
        text = str(detail.get("message", detail)) if isinstance(detail, dict) else str(detail)
    except (ValueError, AttributeError):
        pass
    return text.strip()[:_ERROR_TEXT_LIMIT]


def _parse(raw: bytes) -> AssistantMessage:
    try:
        message = json.loads(raw)["choices"][0]["message"]
        calls = []
        for index, call in enumerate(message.get("tool_calls") or []):
            function = call["function"]
            arguments = function.get("arguments") or ""
            if not isinstance(arguments, str):
                arguments = json.dumps(arguments)
            call_id = str(call.get("id") or f"call_{index}")
            calls.append(ToolCall(call_id, str(function["name"]), arguments))
        return AssistantMessage(str(message.get("content") or ""), tuple(calls))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError) as error:
        snippet = raw[:_ERROR_TEXT_LIMIT].decode(errors="replace")
        raise LLMError(f"malformed response: {snippet}") from error
