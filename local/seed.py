"""Demo data and results. Runs in the image of the agents, on the internal network.

project: create platform/demo-cluster with the base files and the pipeline of the agents.
merge-requests: open one merge request per demo case. Its pipeline starts by itself. Running
      either again changes nothing, unless ci/merge-request-agents.yml changed: then the
      project gets the new file and the demo branches are rebased onto it.
results: wait until every pipeline is finished, then print what happened.

Everything else in that project (runner, token, variables, labels, branch protection) is
OpenTofu code in infra/gitlab.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from mr_agents import scenarios
from mr_agents.code_review import scenarios as review_scenarios
from mr_agents.registry import AGENTS

ROOT = Path(__file__).resolve().parents[1] / "scenarios"
CI_SOURCE = ROOT.parent / "ci" / "merge-request-agents.yml"
CI_FILE = ".gitlab-ci.yml"
UNFINISHED = ("created", "waiting_for_resource", "preparing", "pending", "running")

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


def api(method: str, path: str, token: str, payload: dict[str, Any] | None = None) -> Any:
    url = os.environ["GITLAB_URL"].rstrip("/") + "/api/v4" + path
    request = urllib.request.Request(url, method=method, headers={"PRIVATE-TOKEN": token})
    if payload is not None:
        request.data = json.dumps(payload).encode()
        request.add_header("Content-Type", "application/json")
    try:
        with OPENER.open(request, timeout=90) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        detail = error.read(500).decode(errors="replace")
        raise ApiError(error.code, f"{method} {path.split('?')[0]}: {detail}") from None
    return json.loads(body) if body else None


def find(path: str, token: str) -> Any:
    try:
        return api("GET", path, token)
    except ApiError as error:
        if error.status == 404:
            return None
        raise


def quote(text: str) -> str:
    return urllib.parse.quote(text, safe="")


def commit_actions(before: dict[str, str], after: dict[str, str]) -> list[dict[str, str]]:
    actions = [
        {"action": "update" if path in before else "create", "file_path": path, "content": text}
        for path, text in after.items()
        if before.get(path) != text
    ]
    return actions + [{"action": "delete", "file_path": p} for p in before if p not in after]


def ensure_project(admin: str, full_path: str) -> int:
    project = find(f"/projects/{quote(full_path)}", admin)
    if project:
        return project["id"]
    group_path, _, name = full_path.rpartition("/")
    if not group_path or "/" in group_path:
        sys.exit(f"GITLAB_PROJECT must look like group/project, not {full_path!r}")
    group = find(f"/groups/{quote(group_path)}", admin) or api(
        "POST", "/groups", admin, {"name": group_path, "path": group_path}
    )
    project = api(
        "POST",
        "/projects",
        admin,
        {"name": name, "path": name, "namespace_id": group["id"], "default_branch": "main"},
    )
    print(f"created project {full_path}")
    return project["id"]


def ensure_branch(
    admin: str, project: int, branch: str, message: str, actions: list[dict[str, str]]
) -> None:
    if find(f"/projects/{project}/repository/branches/{quote(branch)}", admin):
        return
    payload: dict[str, Any] = {"branch": branch, "commit_message": message, "actions": actions}
    if branch != "main":
        payload["start_branch"] = "main"
    api("POST", f"/projects/{project}/repository/commits", admin, payload)
    print(f"committed branch {branch}")


def demo_cases() -> list[review_scenarios.ReviewCase]:
    """The demo cases of both agents. A doc case has nothing for the code review to report."""
    documents = [review_scenarios.ReviewCase(case, ()) for case in scenarios.load_cases(ROOT)]
    return [c for c in documents + review_scenarios.load_cases(ROOT) if c.case.demo]


def ensure_files(admin: str, project: int) -> None:
    base = scenarios.load_base(ROOT)
    ci = CI_SOURCE.read_text("utf-8")
    ensure_branch(
        admin,
        project,
        "main",
        "chore: initial import",
        commit_actions({}, {**base, CI_FILE: ci}),
    )
    current = file_at(admin, project, "main")
    if current != ci:
        action = "create" if current is None else "update"
        payload = {
            "branch": "main",
            "commit_message": "ci: run the AI agents on merge requests",
            "actions": [{"action": action, "file_path": CI_FILE, "content": ci}],
        }
        api("POST", f"/projects/{project}/repository/commits", admin, payload)
        print(f"{action}d {CI_FILE}")


def file_at(admin: str, project: int, ref: str) -> str | None:
    path = f"/projects/{project}/repository/files/{quote(CI_FILE)}?ref={quote(ref)}"
    found = find(path, admin)
    return base64.b64decode(found["content"]).decode() if found else None


def ensure_merge_requests(admin: str, project: int) -> None:
    base = scenarios.load_base(ROOT)
    ci = file_at(admin, project, "main")
    for case in (item.case for item in demo_cases()):
        branch = f"demo/{case.name}"
        existing = merge_request_of(admin, project, branch)
        if existing is None:
            after = scenarios.apply_edits(base, case)
            ensure_branch(admin, project, branch, case.title, commit_actions(base, after))
            created = api(
                "POST",
                f"/projects/{project}/merge_requests",
                admin,
                {
                    "source_branch": branch,
                    "target_branch": "main",
                    "title": case.title,
                    "description": case.description,
                },
            )
            print(f"opened !{created['iid']}: {case.title}")
        elif existing["state"] == "opened" and file_at(admin, project, branch) != ci:
            api("PUT", f"/projects/{project}/merge_requests/{existing['iid']}/rebase", admin)
            print(f"rebased !{existing['iid']} onto the new {CI_FILE}")


def merge_request_of(admin: str, project: int, branch: str) -> dict[str, Any] | None:
    query = f"/projects/{project}/merge_requests?state=all&source_branch={quote(branch)}"
    found = api("GET", query, admin)
    if not found:
        return None
    return api("GET", f"/projects/{project}/merge_requests/{found[0]['iid']}", admin)


def pipeline_of(admin: str, project: int, merge_request: dict[str, Any]) -> dict[str, Any] | None:
    """The newest pipeline of the head commit, without the ones of older commits."""
    path = f"/projects/{project}/merge_requests/{merge_request['iid']}/pipelines"
    return next(
        (
            p
            for p in api("GET", path, admin)
            if p["sha"] == merge_request["sha"] and p["source"] == "merge_request_event"
        ),
        None,
    )


def judge(base: dict[str, str], item: review_scenarios.ReviewCase, record: dict[str, Any]) -> str:
    """Compare a run with what the case expects. 'yes' or what differs."""
    if record["outcome"] in ("model_error", "error"):
        return "no: run failed"
    case = item.case
    if record["agent"] == "code-review":
        places = review_scenarios.expected_places(base, item)
        found = {(f["path"], f["line"], f["rule"]) for f in record["findings"]}
        missed, wrong = len(places - found), len(found - places)
        return "yes" if not missed and not wrong else f"no: {missed} missed, {wrong} wrong"
    docs = scenarios.to_merge_request(base, case).docs
    expected = scenarios.expected_lines(docs, case)
    reported = {(f["path"], f["line"]): f for f in record.get("findings", [])}
    missed = len(expected.keys() - reported.keys())
    wrong = sum(
        key not in expected
        or finding["verdict"] != expected[key].verdict
        or expected[key].must_include not in (finding["replacement"] or "")
        for key, finding in reported.items()
    )
    return "yes" if not missed and not wrong else f"no: {missed} missed, {wrong} extra or wrong"


def describe(record: dict[str, Any] | None) -> str:
    """What a person will see on the merge request."""
    if record is None:
        return "not handled yet"
    outcome = record["outcome"]
    if outcome == "commented":
        return f"found {len(record['findings'])} line(s)"
    if outcome in ("model_error", "error"):
        return f"failed ({outcome})"
    return f"nothing to do ({outcome})"


def results(admin: str, project: int, wait_seconds: float) -> int:
    cases = {f"demo/{item.name}": item for item in demo_cases()}
    demo = {branch: merge_request_of(admin, project, branch) for branch in cases}
    demo = {branch: found for branch, found in demo.items() if found}
    if not demo:
        print("no demo merge requests yet: run make demo")
        return 1
    deadline = time.monotonic() + wait_seconds
    shown = -1
    done: dict[str, dict[str, Any]] = {}  # branch -> finished pipeline
    while True:
        for branch in demo.keys() - done.keys():
            # Again each time: a rebase or a push changes the head commit.
            demo[branch] = merge_request_of(admin, project, branch)
            pipeline = pipeline_of(admin, project, demo[branch])
            if pipeline and pipeline["status"] not in UNFINISHED:
                done[branch] = pipeline
        if len(done) != shown and wait_seconds:
            print(f"  {len(done)}/{len(demo)} pipelines finished", flush=True)
            shown = len(done)
        if len(done) == len(demo) or time.monotonic() >= deadline:
            break
        time.sleep(3)

    base = scenarios.load_base(ROOT)
    ok = len(done) == len(demo)
    print(f"\n{'agent':<14}{'what it did':<36}{'as expected':<34}{'sec':>6}")
    for branch, merge_request in demo.items():
        print(f"\n!{merge_request['iid']} {merge_request['title']}")
        jobs = {}
        if branch in done:
            path = f"/projects/{project}/pipelines/{done[branch]['id']}/jobs"
            jobs = {job["name"]: job for job in api("GET", path, admin)}
            ok = ok and jobs.get("ai-report", {}).get("status") == "success"
        for agent in AGENTS:
            record = artifact(admin, project, jobs.get(agent), agent)
            expected = judge(base, cases[branch], record) if record else "-"
            seconds = f"{record['seconds']:.1f}" if record else "-"
            print(f"  {agent:<12}{describe(record):<36}{expected:<34}{seconds:>6}")
        print(f"  {merge_request['web_url']}")
    return 0 if ok else 1


def artifact(admin: str, project: int, job: dict[str, Any] | None, agent: str) -> Any:
    if job is None:
        return None
    return find(f"/projects/{project}/jobs/{job['id']}/artifacts/ai-result/{agent}.json", admin)


def main(argv: list[str]) -> int:
    admin = os.environ.get("GITLAB_ADMIN_TOKEN", "")
    if not admin:
        sys.exit("GITLAB_ADMIN_TOKEN is not set (see .env)")
    project = ensure_project(admin, os.environ["GITLAB_PROJECT"])
    if argv == ["project"]:
        ensure_files(admin, project)
    elif argv == ["merge-requests"]:
        ensure_merge_requests(admin, project)
    elif argv[:1] == ["results"]:
        return results(admin, project, float(argv[1]) if len(argv) > 1 else 0)
    else:
        print("usage: seed.py project | merge-requests | results [wait_seconds]", file=sys.stderr)
        return 2
    print("ready")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
