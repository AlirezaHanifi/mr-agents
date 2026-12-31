"""Demo data and results. Runs in the agent image, on the internal network.

seed: create platform/demo-cluster, one merge request per demo case and the agent's
      Reporter token. Running it again changes nothing that is already there.
results: wait until the agent has handled every demo MR, then print what happened.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from doc_drift_agent import scenarios

ROOT = Path(__file__).resolve().parents[1] / "scenarios"
TOKEN_NAME = "doc-drift-agent"
REPORTER = 20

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


def ensure_merge_requests(admin: str, project: int) -> list[dict[str, Any]]:
    base = scenarios.load_base(ROOT)
    ensure_branch(admin, project, "main", "chore: initial import", commit_actions({}, base))
    demo = []
    for case in scenarios.load_cases(ROOT):
        if not case.demo:
            continue
        branch = f"demo/{case.name}"
        query = f"/projects/{project}/merge_requests?state=all&source_branch={quote(branch)}"
        existing = api("GET", query, admin)
        if existing:
            merge_request = existing[0]
        else:
            after = scenarios.apply_edits(base, case)
            ensure_branch(admin, project, branch, case.title, commit_actions(base, after))
            merge_request = api(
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
            print(f"opened !{merge_request['iid']}: {case.title}")
        demo.append({"case": case.name, "iid": merge_request["iid"]})
    # The head commit appears a moment after the MR is created.
    for entry in demo:
        for _ in range(60):
            merge_request = api("GET", f"/projects/{project}/merge_requests/{entry['iid']}", admin)
            if merge_request.get("sha") and merge_request.get("prepared_at"):
                break
            time.sleep(1)
        entry["sha"] = merge_request["sha"]
    return demo


def token_works(token: str, project: int) -> bool:
    """True if the saved token is valid for at least another day."""
    try:
        own = api("GET", "/personal_access_tokens/self", token)
        api("GET", f"/projects/{project}", token)
    except (ApiError, ValueError):
        return False
    return str(own.get("expires_at", "")) > date.today().isoformat()


def ensure_token(admin: str, project: int, token_file: Path) -> None:
    if token_file.exists() and token_works(token_file.read_text().strip(), project):
        print("agent token is already valid")
        return
    expires = (
        date.today() + timedelta(days=int(os.environ.get("TOKEN_TTL_DAYS", "7")))
    ).isoformat()
    tokens = api("GET", f"/projects/{project}/access_tokens?state=active&per_page=100", admin)
    old = next((t for t in tokens if t["name"] == TOKEN_NAME and t.get("active")), None)
    if old:
        # Rotating keeps the same bot user, so the agent still owns its comments.
        path = f"/projects/{project}/access_tokens/{old['id']}/rotate"
        created = api("POST", path, admin, {"expires_at": expires})
    else:
        created = api(
            "POST",
            f"/projects/{project}/access_tokens",
            admin,
            {
                "name": TOKEN_NAME,
                "scopes": ["api"],
                "access_level": REPORTER,
                "expires_at": expires,
            },
        )
    temporary = token_file.with_suffix(".tmp")
    temporary.unlink(missing_ok=True)
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
        handle.write(created["token"] + "\n")
    os.replace(temporary, token_file)
    print(f"agent token {'rotated' if old else 'created'} (Reporter, expires {expires})")


def seed() -> None:
    admin = os.environ.get("GITLAB_ADMIN_TOKEN", "")
    if not admin:
        sys.exit("GITLAB_ADMIN_TOKEN is not set (see .env)")
    project = ensure_project(admin, os.environ["GITLAB_PROJECT"])
    demo = ensure_merge_requests(admin, project)
    ensure_token(admin, project, Path(os.environ["GITLAB_TOKEN_FILE"]))
    data = Path(os.environ["DATA_DIR"])
    (data / "demo.json").write_text(json.dumps(demo, indent=1))
    print(f"{len(demo)} demo merge requests are ready")


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default


def handled(state: dict[str, Any], project: str, entry: dict[str, Any]) -> bool:
    current = state.get(f"{project}!{entry['iid']}", {})
    return current.get("sha") == entry["sha"] and bool(current.get("done"))


def judge(base: dict[str, str], case: scenarios.Case, record: dict[str, Any]) -> str:
    """Compare a run with what the case expects. 'yes' or what differs."""
    if record["outcome"] in ("model_error", "error"):
        return "no: run failed"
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


def results(wait_seconds: float) -> int:
    data = Path(os.environ["DATA_DIR"])
    project = os.environ["GITLAB_PROJECT"]
    demo = read_json(data / "demo.json", [])
    if not demo:
        print("no demo data yet: run make demo")
        return 1
    deadline = time.monotonic() + wait_seconds
    shown = -1
    while True:
        state = read_json(data / "state.json", {})
        done = sum(handled(state, project, entry) for entry in demo)
        if done != shown and wait_seconds:
            print(f"  {done}/{len(demo)} merge requests handled", flush=True)
            shown = done
        if done == len(demo) or time.monotonic() >= deadline:
            break
        time.sleep(3)

    records: dict[tuple[int, str], dict[str, Any]] = {}
    try:
        for line in (data / "runs.jsonl").read_text("utf-8").splitlines():
            record = json.loads(line)
            records[record["iid"], record["sha"]] = record
    except (OSError, ValueError):
        pass
    base = scenarios.load_base(ROOT)
    cases = {case.name: case for case in scenarios.load_cases(ROOT)}
    public = os.environ.get("GITLAB_PUBLIC_URL", "http://localhost:8929")
    print(f"\n{'MR':<4}{'outcome':<20}{'as expected':<34}{'sec':>6}  title / link")
    for entry in demo:
        record = records.get((entry["iid"], entry["sha"]))
        case = cases.get(entry["case"])
        outcome = record["outcome"] if record else "not handled"
        expected = judge(base, case, record) if record and case else "-"
        seconds = f"{record['seconds']:.1f}" if record else "-"
        title = case.title if case else entry["case"]
        print(f"!{entry['iid']:<3}{outcome:<20}{expected:<34}{seconds:>6}  {title}")
        print(f"    {public}/{project}/-/merge_requests/{entry['iid']}")
    return 0 if all(handled(state, project, entry) for entry in demo) else 1


def main(argv: list[str]) -> int:
    if argv[:1] == ["seed"]:
        seed()
        return 0
    if argv[:1] == ["results"]:
        return results(float(argv[1]) if len(argv) > 1 else 0)
    print("usage: seed.py seed | results [wait_seconds]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
