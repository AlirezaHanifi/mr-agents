"""A scripted ChatClient shared by the agent and pipeline tests."""

import copy
import json

from doc_drift_agent.llm import AssistantMessage, ToolCall


def call(name, arguments):
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return AssistantMessage("", (ToolCall("c1", name, raw),))


ANSWERS = {
    "stale": {"same_setting": True, "past_words": "", "says": "value"},
    "reverify": {"same_setting": True, "past_words": "", "says": "support"},
    "historical": {"same_setting": False, "past_words": "", "says": "value"},
}


def submit(*findings):
    """A submit call. A "verdict" is written as the answers that lead to it."""
    return call("submit", {"findings": [_answered(f) for f in findings]})


def _answered(finding):
    if not isinstance(finding, dict) or finding.get("verdict") not in ANSWERS:
        return finding
    rest = {key: value for key, value in finding.items() if key != "verdict"}
    return {**rest, **ANSWERS[finding["verdict"]]}


class FakeClient:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def chat(self, messages, tools, tool_choice=None):
        self.requests.append((copy.deepcopy(messages), tool_choice))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def last_message(self):
        return self.requests[-1][0][-1]["content"]
