import json
import socket
import struct
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from doc_drift_agent.config import LLMSettings
from doc_drift_agent.llm import MAX_TOKENS, LLMError, OpenAIClient

OK = {
    "choices": [
        {
            "message": {
                "content": None,
                "tool_calls": [{"id": "a", "function": {"name": "submit", "arguments": "{}"}}],
            }
        }
    ]
}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.seen.append((self.path, self.headers.get("Authorization"), json.loads(body)))
        action = self.server.script.pop(0)
        if action == "reset":
            linger = struct.pack("ii", 1, 0)  # close with RST
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
            self.connection.close()
            return
        if action == "slow":
            time.sleep(0.5)
            return
        status, payload = action
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.server = Server(("127.0.0.1", 0), Handler)
        self.server.seen, self.server.script = [], []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def chat(self, *script, timeout=5.0, **kwargs):
        self.server.script = list(script)
        url = f"http://127.0.0.1:{self.server.server_port}/v1"
        client = OpenAIClient(LLMSettings(url, "m", "k", timeout, 8))
        return client.chat([{"role": "user", "content": "x"}], [], **kwargs)

    def test_request_and_reply(self):
        reply = self.chat((200, OK), tool_choice="auto")
        self.assertEqual((reply.content, reply.tool_calls[0].name), ("", "submit"))
        path, auth, body = self.server.seen[0]
        self.assertEqual((path, auth), ("/v1/chat/completions", "Bearer k"))
        self.assertEqual((body["temperature"], body["max_tokens"]), (0, MAX_TOKENS))
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(body["tool_choice"], "auto")

    def test_errors(self):
        for script, text in [
            ((400, {"error": {"message": "context too long"}}), "HTTP 400: context too long"),
            ((200, b"<html>"), "malformed"),
            ((200, {"choices": []}), "malformed"),
        ]:
            with self.subTest(text=text), self.assertRaisesRegex(LLMError, text):
                self.chat(script)

    def test_timeout(self):
        with self.assertRaisesRegex(LLMError, "timeout"):
            self.chat("slow", timeout=0.1)
        self.assertEqual(len(self.server.seen), 1)

    def test_one_retry_on_reset(self):
        self.assertEqual(self.chat("reset", (200, OK)).tool_calls[0].id, "a")
        with self.assertRaises(LLMError):
            self.chat("reset", "reset", (200, OK))
        self.assertEqual(len(self.server.seen), 4)


if __name__ == "__main__":
    unittest.main()
