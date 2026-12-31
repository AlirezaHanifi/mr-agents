"""The two kinds of CI job: one per agent, and the one that reports.

An agent job reads the checkout, asks the model and leaves a result file as its artifact. The
report job turns those files into the comment, the label and the threads. Only it has a token.
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from . import checkout
from .config import GitLabSettings, LLMSettings, MergeRequestSettings
from .gitlab import GitLabClient
from .joblog import LoggedClient, say
from .llm import ChatClient, OpenAIClient
from .models import MergeRequest, Outcome
from .publish import Publisher, Thread
from .registry import Agent
from .report import Card, State

RESULTS = Path("ai-result")
FAILED = Card(
    State.FAILED,
    "The agent could not finish. Its job log says why.",
    "Review without it, or retry its job and then `ai-report`.",
)


def run_agent(
    agent: Agent,
    mr: MergeRequestSettings,
    llm: LLMSettings,
    root: Path,
    client: ChatClient | None = None,
) -> int:
    """The exit code of the job: 1 if the agent could not do its work."""
    started = time.monotonic()
    say(f"{agent.name}: {agent.purpose}")
    say(f"merge request !{mr.iid} {mr.title!r}, commit {mr.sha[:8]}, model {llm.model}\n")
    result: dict[str, Any] = {"agent": agent.name, "sha": mr.sha, "model": llm.model}
    try:
        merge_request = MergeRequest(
            title=mr.title,
            description=mr.description,
            head_sha=mr.sha,
            diffs=checkout.diffs(root, mr.base_sha, mr.sha),
            docs=checkout.markdown_files(root),
        )
        say(f"changed files: {', '.join(d.path for d in merge_request.diffs) or 'none'}")
        say(f"documents: {len(merge_request.docs)}\n")
        report = agent.analyze(
            merge_request, LoggedClient(client or OpenAIClient(llm)), llm.max_steps
        )
        failed = report.outcome is Outcome.MODEL_ERROR
        card = FAILED if failed else agent.card(report)
        threads = agent.threads(report) if agent.threads and not failed else []
        result |= {
            "outcome": str(report.outcome),
            "steps": report.steps,
            "error": report.error,
            **agent.describe(report),
        }
        say("\nresult")
        for line in agent.explain(report):
            say(f"  {line}")
        if report.error:
            say(f"  problem: {report.error}")
    except Exception as error:  # the report must still say that this agent failed
        failed, card, threads = True, FAILED, []
        result |= {"outcome": "error", "error": f"{type(error).__name__}: {error}"}
        say(f"\nfailed: {result['error']}")
    result |= {
        "seconds": round(time.monotonic() - started, 1),
        "card": card.to_json(),
        "threads": [asdict(thread) for thread in threads],
    }
    folder = root / RESULTS
    folder.mkdir(exist_ok=True)
    (folder / f"{agent.name}.json").write_text(json.dumps(result, indent=1), "utf-8")
    say(f"  {'could not finish' if failed else card.summary} ({result['seconds']}s)")
    return 1 if failed else 0


def run_report(
    agents: Sequence[Agent],
    mr: MergeRequestSettings,
    gitlab: GitLabClient,
    root: Path,
    model: str,
) -> int:
    info = gitlab.merge_request(mr.iid)
    if info["sha"] != mr.sha:
        say(f"!{mr.iid} has a newer commit, whose pipeline reports: nothing published")
        return 0
    results = {agent.name: _read(root, agent.name, mr.sha) for agent in agents}
    cards = {name: card for name, (card, _) in results.items()}
    logs = {job["name"]: job["web_url"] for job in gitlab.pipeline_jobs(mr.pipeline_id)}
    publisher = Publisher(
        gitlab=gitlab,
        bot_id=gitlab.current_user()["id"],
        model=model,
        purposes={agent.name: agent.purpose for agent in agents},
        logs=logs,
    )
    for name, card in cards.items():
        say(f"{name}: {card.state}. {card.summary}")
    say(f"report comment {publisher.show(info, cards)}")
    threads = [thread for _, found in results.values() for thread in found]
    # A failed agent says nothing about its old threads, so none is resolved then.
    complete = all(card.state is not State.FAILED for card in cards.values())
    publisher.threads(info, threads, resolve=complete)
    publisher.label(info, cards)
    say(f"read it: {info['web_url']}")
    return 0


def _read(root: Path, agent: str, sha: str) -> tuple[Card, list[Thread]]:
    """The result of an agent job. A job that left none must never look like "fine"."""
    try:
        data = json.loads((root / RESULTS / f"{agent}.json").read_text("utf-8"))
        if data["sha"] != sha:
            raise ValueError("it belongs to another commit")
        return Card.from_json(data["card"]), [Thread(**item) for item in data["threads"]]
    except (OSError, ValueError, KeyError, TypeError) as error:
        say(f"no usable result from {agent}: {type(error).__name__}: {error}")
        return FAILED, []


def agent_job(agent: Agent) -> int:
    return run_agent(agent, MergeRequestSettings.from_env(), LLMSettings.from_env(), Path.cwd())


def report_job(agents: Sequence[Agent]) -> int:
    settings = GitLabSettings.from_env()
    gitlab = GitLabClient(settings.url, settings.token, settings.project)
    model = LLMSettings.from_env().model
    return run_report(agents, MergeRequestSettings.from_env(), gitlab, Path.cwd(), model)
