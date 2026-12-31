"""A small GitLab REST client for one project. Standard library only."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

MAX_PAGES = 50
MAX_RESPONSE_BYTES = 10_000_000


class GitLabError(Exception):
    """A failed call. The message never contains the token or request headers."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the token to whatever host the answer names."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class GitLabClient:
    def __init__(self, url: str, token: str, project: str, timeout: float = 30) -> None:
        self._api = f"{url.rstrip('/')}/api/v4"
        self._project = f"/projects/{urllib.parse.quote(project, safe='')}"
        self._token = token
        self._timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)

    def current_user(self) -> dict[str, Any]:
        return self._json("GET", "/user")

    def notes(self, iid: int) -> list[dict[str, Any]]:
        return self._pages(f"{self._project}/merge_requests/{int(iid)}/notes", sort="asc")

    def create_note(self, iid: int, body: str) -> dict[str, Any]:
        return self._json(
            "POST", f"{self._project}/merge_requests/{int(iid)}/notes", {"body": body}
        )

    def update_note(self, iid: int, note_id: int, body: str) -> dict[str, Any]:
        path = f"{self._project}/merge_requests/{int(iid)}/notes/{int(note_id)}"
        return self._json("PUT", path, {"body": body})

    def merge_request(self, iid: int) -> dict[str, Any]:
        return self._json("GET", f"{self._project}/merge_requests/{int(iid)}")

    def set_labels(self, iid: int, add: list[str], remove: list[str]) -> dict[str, Any]:
        payload = {"add_labels": ",".join(add), "remove_labels": ",".join(remove)}
        return self._json("PUT", f"{self._project}/merge_requests/{int(iid)}", payload)

    def discussions(self, iid: int) -> list[dict[str, Any]]:
        return self._pages(f"{self._project}/merge_requests/{int(iid)}/discussions")

    def create_thread(
        self,
        iid: int,
        body: str,
        refs: dict[str, str],
        path: str,
        line: int,
        old_line: int | None,
    ) -> dict[str, Any]:
        """A thread at a line of the diff. `old_line` is only for an unchanged line."""
        position: dict[str, Any] = {
            "position_type": "text",
            "base_sha": refs["base_sha"],
            "start_sha": refs["start_sha"],
            "head_sha": refs["head_sha"],
            "new_path": path,
            "old_path": path,
            "new_line": line,
        }
        if old_line is not None:
            position["old_line"] = old_line
        return self._json(
            "POST",
            f"{self._project}/merge_requests/{int(iid)}/discussions",
            {"body": body, "position": position},
        )

    def resolve_thread(self, iid: int, discussion_id: str) -> dict[str, Any]:
        found = urllib.parse.quote(discussion_id, safe="")
        path = f"{self._project}/merge_requests/{int(iid)}/discussions/{found}"
        return self._json("PUT", path, {"resolved": True})

    def pipeline_jobs(self, pipeline_id: int) -> list[dict[str, Any]]:
        return self._pages(f"{self._project}/pipelines/{int(pipeline_id)}/jobs")

    def _pages(self, path: str, **params: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = "1"
        for _ in range(MAX_PAGES):
            query = urllib.parse.urlencode({**params, "per_page": "100", "page": page})
            data, next_page = self._request("GET", f"{path}?{query}")
            items.extend(self._decode(data, path))
            if not next_page:
                return items
            page = next_page
        raise GitLabError(f"too many pages: {path}")

    def _json(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        return self._decode(self._request(method, path, payload)[0], path)

    @staticmethod
    def _decode(data: bytes, path: str) -> Any:
        try:
            return json.loads(data)
        except ValueError:
            raise GitLabError(f"not JSON: {path}") from None

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[bytes, str]:
        """Return the body and the X-Next-Page header."""
        where = f"{method} {path.split('?')[0]}"
        try:
            request = urllib.request.Request(self._api + path, method=method)
            request.add_header("PRIVATE-TOKEN", self._token)
            if payload is not None:
                request.data = json.dumps(payload).encode()
                request.add_header("Content-Type", "application/json")
            with self._opener.open(request, timeout=self._timeout) as response:
                data = response.read(MAX_RESPONSE_BYTES + 1)
                next_page = response.headers.get("X-Next-Page", "")
        except urllib.error.HTTPError as error:
            error.close()
            raise GitLabError(f"{where}: HTTP {error.code}", error.code) from None
        except Exception as error:  # the text of some errors quotes header values
            raise GitLabError(f"{where}: {type(error).__name__}") from None
        if len(data) > MAX_RESPONSE_BYTES:
            raise GitLabError(f"{where}: response larger than {MAX_RESPONSE_BYTES} bytes")
        return data, next_page
