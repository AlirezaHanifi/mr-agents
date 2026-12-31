"""What people read in the job log, with the conversation with the model in folded sections."""

from __future__ import annotations

import time
import unicodedata
from typing import Any

from .llm import AssistantMessage, ChatClient, LLMError


def say(text: str = "") -> None:
    print(plain(text), flush=True)


def plain(text: str) -> str:
    """Without control characters: repository text must not forge sections or colours."""
    return "".join(
        ch if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Cs") else "?"
        for ch in text
    )


def fold(name: str, title: str, text: str) -> None:
    """A section that GitLab shows as one line until someone opens it."""
    now = int(time.time())
    print(
        f"\x1b[0Ksection_start:{now}:{name}[collapsed=true]\r\x1b[0K{plain(title)}\n"
        f"{plain(text)}\n\x1b[0Ksection_end:{now}:{name}\r\x1b[0K",
        flush=True,
    )


class LoggedClient:
    """Passes calls on to the model and shows each question and answer."""

    def __init__(self, client: ChatClient) -> None:
        self._client = client
        self._shown: list[dict[str, Any]] = []
        self._calls = 0

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str | dict[str, Any] | None = None,
    ) -> AssistantMessage:
        self._calls += 1
        known = len(self._shown)
        new = messages[known:] if messages[:known] == self._shown else messages
        self._shown = list(messages)
        question = "\n\n".join(
            f"[{message['role']}]\n{message.get('content') or ''}"
            for message in new
            if message["role"] != "assistant"  # shown as the answer of the call before
        )
        fold(f"ask_{self._calls}", f"Model call {self._calls}: the question", question)
        started = time.monotonic()
        try:
            reply = self._client.chat(messages, tools, tool_choice=tool_choice)
        except LLMError as error:
            say(f"  failed after {time.monotonic() - started:.1f}s: {error}")
            raise
        say(f"  answer after {time.monotonic() - started:.1f}s:")
        if reply.content.strip():
            say(f"    {reply.content.strip()}")
        for call in reply.tool_calls:
            say(f"    {call.name}({call.arguments})")
        return reply
