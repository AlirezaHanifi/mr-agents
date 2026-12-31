"""The model loop: show the hits, let the model look around, collect its verdicts."""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from typing import Any

from ..llm import AssistantMessage, ChatClient, ToolCall
from ..models import Change, ChangeKind, DocLine, Finding, Hit, MergeRequest, Verdict
from . import prompts
from .docs import DocStore, mentions
from .replace import is_literal

# Sized for an 8192-token context: see the limits below before raising any of them.
BATCH_SIZE = 8
_TITLE_LIMIT = 200
_DESCRIPTION_LIMIT = 400
_HIT_LINE_LIMIT = 600
_CONTEXT_LINE_LIMIT = 160
_TOOL_OUTPUT_LIMIT = 1500
_SEARCH_LIMIT = 15
_WINDOW_SIZE = 20
_CALLS_PER_STEP = 3
_HISTORY_CHAR_BUDGET = 16000
_ANSWERS = ("same_setting", "past_words", "says")


class AgentError(Exception):
    """The model never produced a usable submit."""


class _ToolError(Exception):
    """A bad tool call: told to the model, which may try again."""


@dataclass(frozen=True)
class AgentResult:
    findings: list[Finding]
    steps: int
    undecided: int = 0  # hit lines the model never gave a verdict for


@dataclass(frozen=True)
class _Line:
    """One doc line to judge, with every change that led to it."""

    doc: DocLine
    changes: tuple[Change, ...]

    @property
    def change(self) -> Change:
        """The change a finding on this line is filed under: a literal one if any."""
        return next((c for c in self.changes if is_literal(self.doc.text, c)), self.changes[0])


def _group(hits: list[Hit]) -> list[_Line]:
    found: dict[DocLine, list[Change]] = {}
    for hit in hits:
        found.setdefault(hit.doc, []).append(hit.change)
    # Keep the lines of one document together.
    order = {path: index for index, path in enumerate(dict.fromkeys(d.path for d in found))}
    return [
        _Line(doc, tuple(found[doc]))
        for doc in sorted(found, key=lambda d: (order[d.path], d.line))
    ]


def run_agent(
    mr: MergeRequest,
    changes: list[Change],
    hits: list[Hit],
    store: DocStore,
    client: ChatClient,
    max_steps: int,
) -> AgentResult:
    lines = _group(hits)
    findings: list[Finding] = []
    steps = undecided = 0
    for start in range(0, len(lines), BATCH_SIZE):
        conversation = _Conversation(mr, changes, lines[start : start + BATCH_SIZE], store)
        steps += conversation.run(client, max_steps)
        findings += conversation.findings
        undecided += len(conversation.missing)
    return AgentResult(findings, steps, undecided)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + " [cut]"


def _describe(number: int, change: Change) -> str:
    where = f"{number}. {change.path}: {change.full_key}"
    if change.kind == ChangeKind.KEY_RENAMED:
        return f"{where} renamed to {change.new_key} (value {_clip(change.old_value, 100)})"
    if change.kind == ChangeKind.KEY_REMOVED:
        return f"{where} removed (was {_clip(change.old_value, 100)})"
    return f"{where}: {_clip(change.old_value, 100)} -> {_clip(change.new_value or '', 100)}"


class _Conversation:
    """One short conversation about one batch of lines. Hit ids are 1..n inside it."""

    def __init__(
        self, mr: MergeRequest, changes: list[Change], lines: list[_Line], store: DocStore
    ) -> None:
        self._changes = changes
        self._lines = dict(enumerate(lines, 1))
        self._store = store
        self._nonce = secrets.token_hex(4)
        self._by_hit: dict[int, Finding] = {}
        self._extra: list[Finding] = []
        self._submitted = False
        self._messages: list[dict[str, Any]] = [
            {"role": "system", "content": prompts.SYSTEM.format(nonce=self._nonce)},
            {"role": "user", "content": self._data(self._task(mr))},
        ]

    @property
    def findings(self) -> list[Finding]:
        return [self._by_hit[i] for i in sorted(self._by_hit)] + self._extra

    @property
    def missing(self) -> list[int]:
        return [i for i in self._lines if i not in self._by_hit]

    def _data(self, text: str) -> str:
        return f"<<DATA-{self._nonce}>>\n{text}\n<<END-{self._nonce}>>"

    def _number(self, change: Change) -> int:
        return self._changes.index(change) + 1

    def _task(self, mr: MergeRequest) -> str:
        relevant = dict.fromkeys(c for line in self._lines.values() for c in line.changes)
        parts = [
            f"Merge request: {_clip(mr.title, _TITLE_LIMIT)}",
            _clip(mr.description, _DESCRIPTION_LIMIT),
            "Changes:",
            *[_describe(self._number(c), c) for c in relevant],
            "Lines to judge (marked >):",
        ]
        for hit_id, line in self._lines.items():
            parts.append(self._show(hit_id, line))
        return "\n".join(parts)

    def _show(self, hit_id: int, line: _Line) -> str:
        path, number = line.doc.path, line.doc.line
        about = ", ".join(str(self._number(c)) for c in line.changes)
        heading = _clip(self._store.heading(path, number), 80)
        block = [f"hit {hit_id} (change {about}) {path}:{number} {heading}".rstrip()]
        if (
            not is_literal(line.doc.text, line.change)
            and line.change.kind != ChangeKind.KEY_REMOVED
        ):
            block.append(prompts.NEEDS_REPLACEMENT)
        for offset in (-1, 0, 1):
            doc = self._store.line(path, number + offset)
            if doc is None or (offset and not doc.text.strip()):
                continue
            mark, limit = (">", _HIT_LINE_LIMIT) if not offset else (" ", _CONTEXT_LINE_LIMIT)
            block.append(f"{mark} {doc.line}: {_clip(doc.text, limit)}")
        return "\n".join(block)

    def run(self, client: ChatClient, max_steps: int) -> int:
        """Ask until every line has a verdict or the steps run out; returns model calls."""
        for step in range(1, max_steps + 1):
            size = sum(len(json.dumps(m)) for m in self._messages)
            forced = step == max_steps or size > _HISTORY_CHAR_BUDGET
            choice = None
            if forced:
                choice = {"type": "function", "function": {"name": "submit"}}
                if step > 1:
                    self._messages.append({"role": "user", "content": prompts.LAST_STEP})
            reply = client.chat(self._messages, prompts.TOOLS, tool_choice=choice)
            done = self._handle(reply, last=forced)
            if done or (forced and self._submitted):
                return step
            if forced:
                break
        if self._submitted:
            return step
        raise AgentError(f"no usable submit within {max_steps} steps")

    def _handle(self, reply: AssistantMessage, *, last: bool) -> bool:
        """Run the tool calls; True when the conversation is finished."""
        if not reply.tool_calls:
            self._messages.append({"role": "assistant", "content": _clip(reply.content, 500)})
            self._messages.append({"role": "user", "content": prompts.NEED_TOOL})
            return False
        submits = [c for c in reply.tool_calls if c.name == "submit"]
        calls = submits[:1] or list(reply.tool_calls[:_CALLS_PER_STEP])
        self._messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.name, "arguments": _clip(c.arguments, 2000)},
                    }
                    for c in calls
                ],
            }
        )
        for call in calls:
            try:
                arguments = _arguments(call)
                if call.name == "submit":
                    output = self._submit(arguments, last)
                    if output is None:
                        return True
                else:
                    text = self._tool(call.name, arguments)
                    output = self._data(_clip(text, _TOOL_OUTPUT_LIMIT))
            except _ToolError as error:
                output = f"Error: {error}"
            self._messages.append({"role": "tool", "tool_call_id": call.id, "content": output})
        return False

    def _tool(self, name: str, arguments: dict[str, Any]) -> str:
        if name == "search_docs":
            query = arguments.get("query")
            if not isinstance(query, str) or not query.strip():
                raise _ToolError("search_docs needs a non-empty string 'query'")
            found = self._store.search(query, _SEARCH_LIMIT + 1)
            lines = [f"{d.path}:{d.line}: {_clip(d.text, 200)}" for d in found[:_SEARCH_LIMIT]]
            if len(found) > _SEARCH_LIMIT:
                lines.append("(more matches: use a longer query)")
            return "\n".join(lines) or "no matches"
        if name == "read_file":
            return self._read(arguments)
        raise _ToolError(f"unknown tool {name!r}; use search_docs, read_file or submit")

    def _read(self, arguments: dict[str, Any]) -> str:
        path, start = arguments.get("path"), _integer(arguments.get("start_line", 1))
        if path not in self._store.paths:
            names = _clip(", ".join(self._store.paths), 800)
            raise _ToolError(f"no such document; documents: {names}")
        if start is None:
            raise _ToolError("'start_line' must be an integer")
        lines: list[str] = []
        used = 0
        for doc in self._store.window(path, start, _WINDOW_SIZE):
            text = f"{doc.line}: {_clip(doc.text, _HIT_LINE_LIMIT)}"
            used += len(text) + 1
            if lines and used > _TOOL_OUTPUT_LIMIT - 40:
                lines.append(f"(continue with start_line={doc.line})")
                break
            lines.append(text)
        return "\n".join(lines) or "past the end of the file"

    def _submit(self, arguments: dict[str, Any], last: bool) -> str | None:
        """Record the verdicts. Returns what is still wanted from the model, if anything."""
        items = arguments.get("findings")
        if isinstance(items, str):
            items = _json(items)
        if not isinstance(items, list):
            raise _ToolError("submit needs a 'findings' array")
        decided = len(self._by_hit)
        bad = [n for n, item in enumerate(items, 1) if not self._record(item)]
        stuck = self._submitted and len(self._by_hit) == decided
        self._submitted = self._submitted or not bad or len(bad) < len(items)
        if not bad and not self.missing:
            return None
        if last or stuck:  # asking again would only repeat the same answer
            return None if self._submitted else "Error: nothing usable"
        answer = [prompts.BAD_ITEMS.format(items=bad[:10])] if bad else []
        if self.missing:
            answer.append(prompts.MISSING.format(ids=self.missing))
        return "\n".join(answer)

    def _record(self, item: Any) -> bool:
        if not isinstance(item, dict):
            return False
        hit_id = self._hit_id(item)
        line = self._lines.get(hit_id) if hit_id is not None else None
        if line is not None:
            change, doc = line.change, line.doc
        else:
            path, quote = item.get("path"), item.get("quote")
            number = _integer(item.get("line"))
            if not isinstance(path, str) or not isinstance(quote, str) or number is None:
                return False
            change = self._change_for(item.get("change"), quote)
            doc = DocLine(path, number, quote)  # the quote as claimed; validate compares it
        verdict = _verdict(item, change, doc.text)
        if verdict is None:
            return False
        replacement = item.get("replacement")
        if isinstance(replacement, str) and verdict == Verdict.STALE:
            replacement = self._only_this_line(doc, replacement)
        else:
            replacement = None
        answers = ", ".join(str(item.get(k, "")) for k in ("subject", *_ANSWERS))[:200]
        finding = Finding(change, doc, verdict, replacement, answers)
        if line is not None:
            self._by_hit[hit_id] = finding
        else:
            self._extra.append(finding)
        return True

    def _hit_id(self, item: dict[str, Any]) -> int | None:
        """The shown line a finding is about. Small models often name it by path and line."""
        path, number = item.get("path"), _integer(item.get("line"))
        for hit_id, line in self._lines.items():
            if (line.doc.path, line.doc.line) == (path, number):
                return hit_id
        return _integer(item.get("hit")) if number is None or not path else None

    def _only_this_line(self, doc: DocLine, replacement: str) -> str:
        """Cut neighbours off again: the model tends to complete a sentence that wraps."""
        text = " ".join(replacement.split())
        before = self._store.line(doc.path, doc.line - 1)
        after = self._store.line(doc.path, doc.line + 1)
        if before and before.text.strip():
            text = text.removeprefix(" ".join(before.text.split())).lstrip()
        if after and after.text.strip():
            text = text.removesuffix(" ".join(after.text.split())).rstrip()
        return text

    def _change_for(self, number: Any, quote: str) -> Change:
        index = _integer(number)
        if index is not None and 1 <= index <= len(self._changes):
            return self._changes[index - 1]
        fallback = self._lines[1].changes[0]
        return next((c for c in self._changes if mentions(c, quote)), fallback)


def _verdict(item: dict[str, Any], change: Change, text: str) -> Verdict | None:
    """The model answers simple questions; what follows from them is decided here."""
    same, says = str(item.get("same_setting")).lower(), item.get("says")
    if same not in ("true", "false") or says not in ("value", "support", "neither"):
        return None
    if same == "false" or _is_past(item.get("past_words"), change, text):
        return Verdict.HISTORICAL
    if change.kind != ChangeKind.VALUE_CHANGED:
        return Verdict.STALE  # the name is gone, so any present mention of it is wrong
    if says == "neither":
        return Verdict.HISTORICAL
    return Verdict.REVERIFY if says == "support" else Verdict.STALE


def _is_past(words: Any, change: Change, text: str) -> bool:
    """Only words that are really in the line count, and naming the change proves nothing."""
    if not isinstance(words, str) or not words.strip():
        return False
    return words.strip().lower() in text.lower() and not mentions(change, words)


def _integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdecimal() and len(value.strip()) < 10:
        return int(value)
    return None


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as error:
        raise _ToolError(f"arguments are not valid JSON ({_clip(str(error), 100)})") from error


def _arguments(call: ToolCall) -> dict[str, Any]:
    arguments = _json(call.arguments or "{}")
    if not isinstance(arguments, dict):
        raise _ToolError("arguments must be a JSON object")
    return arguments
