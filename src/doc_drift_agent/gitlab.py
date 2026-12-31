"""A small GitLab REST client for one project. Standard library only."""

from __future__ import annotations

import io
import json
import tarfile
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any

from .models import FileDiff

MAX_PAGES = 50
MAX_RESPONSE_BYTES = 10_000_000
MAX_ARCHIVE_BYTES = 20_000_000  # compressed download
MAX_UNPACKED_BYTES = 200_000_000  # all members, guards against archive bombs
MAX_MEMBERS = 20_000
MAX_DOC_BYTES = 500_000  # one Markdown file
MAX_DOCS_BYTES = 5_000_000  # all Markdown files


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

    def open_merge_requests(self) -> list[dict[str, Any]]:
        return self._pages(f"{self._project}/merge_requests", state="opened")

    def mr_diffs(self, iid: int) -> tuple[tuple[FileDiff, ...], list[str]]:
        """The diffs, and the paths whose diff GitLab withheld as too large."""
        diffs: list[FileDiff] = []
        withheld: list[str] = []
        for item in self._pages(f"{self._project}/merge_requests/{int(iid)}/diffs"):
            path = item["old_path"] if item.get("deleted_file") else item["new_path"]
            diffs.append(FileDiff(path=path, diff=item.get("diff") or ""))
            if not item.get("diff") and (item.get("too_large") or item.get("collapsed")):
                withheld.append(path)
        return tuple(diffs), withheld

    def markdown_files(self, sha: str) -> dict[str, str]:
        """Every *.md file at a commit, read from one in-memory archive."""
        query = urllib.parse.urlencode({"sha": sha})
        data, _ = self._request(
            "GET", f"{self._project}/repository/archive.tar.gz?{query}", limit=MAX_ARCHIVE_BYTES
        )
        try:
            return read_markdown(data)
        except (tarfile.TarError, OSError, EOFError, zlib.error) as error:
            raise GitLabError(f"bad repository archive: {type(error).__name__}") from None

    def notes(self, iid: int) -> list[dict[str, Any]]:
        return self._pages(f"{self._project}/merge_requests/{int(iid)}/notes", sort="asc")

    def create_note(self, iid: int, body: str) -> dict[str, Any]:
        return self._json(
            "POST", f"{self._project}/merge_requests/{int(iid)}/notes", {"body": body}
        )

    def update_note(self, iid: int, note_id: int, body: str) -> dict[str, Any]:
        path = f"{self._project}/merge_requests/{int(iid)}/notes/{int(note_id)}"
        return self._json("PUT", path, {"body": body})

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
        limit: int = MAX_RESPONSE_BYTES,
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
                data = response.read(limit + 1)
                next_page = response.headers.get("X-Next-Page", "")
        except urllib.error.HTTPError as error:
            error.close()
            raise GitLabError(f"{where}: HTTP {error.code}", error.code) from None
        except Exception as error:  # the text of some errors quotes header values
            raise GitLabError(f"{where}: {type(error).__name__}") from None
        if len(data) > limit:
            raise GitLabError(f"{where}: response larger than {limit} bytes")
        return data, next_page


def read_markdown(archive: bytes) -> dict[str, str]:
    """Read *.md members of a tar.gz. Nothing is written to disk; links are skipped."""
    docs: dict[str, str] = {}
    unpacked = read = 0
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for count, member in enumerate(tar, 1):
            unpacked += member.size
            if count > MAX_MEMBERS or unpacked > MAX_UNPACKED_BYTES:
                raise GitLabError("repository archive is too large")
            # GitLab puts everything under one "<project>-<sha>/" folder.
            path = member.name.partition("/")[2]
            if not member.isreg() or not path.lower().endswith(".md"):
                continue
            if member.size > MAX_DOC_BYTES or read + member.size > MAX_DOCS_BYTES:
                print(f"skipping {path!r}: over the document size cap", flush=True)
                continue
            handle = tar.extractfile(member)
            if handle is not None:
                docs[path] = handle.read().decode("utf-8", errors="replace")
                read += member.size
    return docs
