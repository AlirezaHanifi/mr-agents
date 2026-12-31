"""The loop: poll GitLab, analyze new head commits, keep at most one comment per MR."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import GitLabSettings, LLMSettings
from .gitlab import GitLabClient
from .llm import OpenAIClient
from .models import Finding, MergeRequest, Outcome, Report
from .pipeline import analyze
from .render import MARKER, read_marker, render_comment, render_resolved

MAX_RETRIES = 3
# Outcomes that show the drift is gone. The others (model error, rejected findings,
# diff too large) say nothing about the documents, so an old comment stays.
RESOLVING = {Outcome.NO_DRIFT, Outcome.NO_DOC_MENTIONS, Outcome.NO_CONFIG_CHANGE}


@dataclass
class Service:
    gitlab: GitLabClient
    client: Any  # llm.OpenAIClient, passed to analyze
    project: str
    bot_id: int
    data_dir: Path
    model: str
    max_steps: int
    state: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.state = json.loads((self.data_dir / "state.json").read_text("utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            log(f"ignoring unreadable state.json: {error}")

    def poll(self) -> bool:
        """Handle every open MR once. False if any of them failed."""
        ok = True
        for info in self.gitlab.open_merge_requests():
            ok = process_mr(self, info) and ok
        return ok


def process_mr(service: Service, info: Mapping[str, Any]) -> bool:
    """Analyze one MR if its head commit is new. Never raises for a failing MR."""
    iid, sha = info["iid"], info.get("sha")
    key = f"{service.project}!{iid}"
    previous = service.state.get(key, {})
    same = previous.get("sha") == sha
    # GitLab fills in the diff asynchronously; prepared_at is null until then.
    if not sha or (same and previous.get("done")) or info.get("prepared_at", "") is None:
        return True
    attempt = previous.get("attempts", 0) + 1 if same else 1
    started = time.monotonic()
    record: dict[str, Any] = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "project": service.project,
        "iid": iid,
        "sha": sha,
        "title": info.get("title", ""),
        "model": service.model,
        "attempt": attempt,
    }
    log(f"!{iid} {sha[:8]} analyzing (attempt {attempt}): {info.get('title', '')!r}")
    try:
        report, withheld = _analyze(service, info)
        record |= _describe(report)
        if withheld:
            record["withheld_diffs"] = withheld
            log(f"!{iid} GitLab withheld the diff of {withheld}: not analyzed")
        failed = report.outcome is Outcome.MODEL_ERROR
        if not failed:
            record["comment"] = _comment(service, iid, sha, report)
    except Exception as error:  # one bad MR must not stop the loop
        failed = True
        record |= {"outcome": "error", "error": f"{type(error).__name__}: {error}"}
    record.setdefault("seconds", round(time.monotonic() - started, 1))
    record["final"] = not failed or attempt > MAX_RETRIES
    _append(service.data_dir / "runs.jsonl", record)
    service.state[key] = {"sha": sha, "attempts": attempt, "done": record["final"]}
    _write_atomically(service.data_dir / "state.json", json.dumps(service.state, indent=1))
    detail = record.get("error") or f"comment {record.get('comment', 'none')}"
    retry = "" if record["final"] else "; will retry"
    log(f"!{iid} {record['outcome']}: {detail} ({record['seconds']}s){retry}")
    return not failed


def _analyze(service: Service, info: Mapping[str, Any]) -> tuple[Report, list[str]]:
    diffs, withheld = service.gitlab.mr_diffs(info["iid"])
    mr = MergeRequest(
        title=info.get("title") or "",
        description=info.get("description") or "",
        head_sha=info["sha"],
        diffs=diffs,
        docs=service.gitlab.markdown_files(info["sha"]),
    )
    return analyze(mr, service.client, service.max_steps), withheld


def _comment(service: Service, iid: int, sha: str, report: Report) -> str:
    """Create or update the one comment. Returns what was done."""
    # The marker alone is not enough: anyone can paste it into their own comment.
    mine = next(
        (
            note
            for note in service.gitlab.notes(iid)
            if not note.get("system")
            and note["author"]["id"] == service.bot_id
            and MARKER in note["body"]
        ),
        None,
    )
    if report.findings:
        body = render_comment(report, sha)
        if mine is None:
            service.gitlab.create_note(iid, body)
            return "created"
    elif mine is None or report.outcome not in RESOLVING or _is_resolved(mine["body"]):
        return "none"
    else:
        body = render_resolved(sha)
    if mine["body"].strip() == body.strip():
        return "unchanged"
    service.gitlab.update_note(iid, mine["id"], body)
    return "updated" if report.findings else "resolved"


def _is_resolved(body: str) -> bool:
    sha = read_marker(body)
    return sha is not None and body.strip() == render_resolved(sha).strip()


def _describe(report: Report) -> dict[str, Any]:
    """The log fields of a report. Model reasons go here and nowhere else."""
    return {
        "outcome": str(report.outcome),
        "findings": [_finding(finding) for finding in report.findings],
        "rejections": [{"rule": r.rule, **_finding(r.finding)} for r in report.rejected],
        "seconds": round(report.seconds, 1),
        "steps": report.steps,
        **({"error": report.error} if report.error else {}),
    }


def _finding(finding: Finding) -> dict[str, Any]:
    return {
        "path": finding.doc.path,
        "line": finding.doc.line,
        "text": finding.doc.text,
        "key": finding.change.key,
        "verdict": str(finding.verdict),
        "replacement": finding.replacement,
        "reason": finding.reason,
    }


def _append(path: Path, record: Mapping[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def _write_atomically(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def log(message: str) -> None:
    print(f"{datetime.now(UTC):%H:%M:%S} {message}", flush=True)


def run(once: bool = False) -> int:
    settings = GitLabSettings.from_env()
    llm = LLMSettings.from_env()
    gitlab = GitLabClient(settings.url, settings.token, settings.project)
    service: Service | None = None
    log(f"watching {settings.project} on {settings.url} with model {llm.model}")
    while True:
        ok = False
        try:
            if service is None:
                user = gitlab.current_user()
                log(f"signed in as {user.get('username')} (id {user['id']})")
                service = Service(
                    gitlab=gitlab,
                    client=OpenAIClient(llm),
                    project=settings.project,
                    bot_id=user["id"],
                    data_dir=settings.data_dir,
                    model=llm.model,
                    max_steps=llm.max_steps,
                )
            ok = service.poll()
        except Exception as error:  # GitLab down or restarting: try again
            log(f"poll failed: {type(error).__name__}: {error}")
        if once:
            return 0 if ok else 1
        time.sleep(settings.poll_seconds)
