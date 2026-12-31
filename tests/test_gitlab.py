import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mr_agents.gitlab import GitLabClient, GitLabError

TOKEN = "glpat-secret-value-that-must-not-leak"


class Handler(BaseHTTPRequestHandler):
    # path without query -> list of (status, headers, body), one per call
    routes: dict[str, list] = {}
    seen: list[tuple[str, str, str | None, bytes]] = []

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        Handler.seen.append((self.command, self.path, self.headers.get("PRIVATE-TOKEN"), body))
        queue = Handler.routes.get(self.path.split("?")[0], [])
        status, headers, data = queue.pop(0) if queue else (404, {}, b"{}")
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = _answer

    def log_message(self, *args) -> None:
        pass


class GitLabClientTest(unittest.TestCase):
    base = "/api/v4/projects/platform%2Fdemo-cluster"

    def setUp(self) -> None:
        Handler.routes, Handler.seen = {}, []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        url = f"http://127.0.0.1:{self.server.server_port}"
        self.client = GitLabClient(url, TOKEN, "platform/demo-cluster", timeout=5)

    def route(self, path: str, *answers) -> None:
        Handler.routes[self.base + path] = list(answers)

    def test_lists_follow_pages(self) -> None:
        self.route(
            "/pipelines/3/jobs",
            (200, {"X-Next-Page": "2"}, b'[{"name": "a"}]'),
            (200, {"X-Next-Page": ""}, b'[{"name": "b"}]'),
        )
        self.assertEqual([j["name"] for j in self.client.pipeline_jobs(3)], ["a", "b"])
        self.assertIn("page=2", Handler.seen[1][1])
        self.assertEqual(Handler.seen[0][2], TOKEN)

    def test_create_and_update_note(self) -> None:
        self.route("/merge_requests/1/notes", (201, {}, b'{"id": 9}'))
        self.route("/merge_requests/1/notes/9", (200, {}, b'{"id": 9}'))
        self.assertEqual(self.client.create_note(1, "hello")["id"], 9)
        self.client.update_note(1, 9, "bye")
        self.assertEqual([(s[0], json.loads(s[3])["body"]) for s in Handler.seen],
                         [("POST", "hello"), ("PUT", "bye")])  # fmt: skip

    def test_errors_carry_the_status_and_never_the_token(self) -> None:
        self.route("/merge_requests/1", (403, {}, TOKEN.encode()))
        with self.assertRaises(GitLabError) as caught:
            self.client.merge_request(1)
        self.assertEqual(caught.exception.status, 403)
        self.assertNotIn(TOKEN, str(caught.exception))

        # http.client quotes a bad header value in its error: it must not get through.
        bad = GitLabClient("http://127.0.0.1:9", TOKEN + "\n2", "a/b", timeout=1)
        with self.assertRaises(GitLabError) as caught:
            bad.current_user()
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)

    def test_redirects_are_not_followed(self) -> None:
        Handler.routes["/api/v4/user"] = [(302, {"Location": "/elsewhere"}, b"")]
        with self.assertRaises(GitLabError) as caught:
            self.client.current_user()
        self.assertEqual(caught.exception.status, 302)
        self.assertEqual(len(Handler.seen), 1)


if __name__ == "__main__":
    unittest.main()
