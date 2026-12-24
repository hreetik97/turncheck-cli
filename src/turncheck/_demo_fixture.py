#!/usr/bin/env python3
"""Disposable loopback chat API used to demonstrate the real Turncheck CLI.

This in-memory teaching fixture is not an authenticated production server.
Its two bearer tokens identify synthetic tenants; it never calls a model.
"""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def reply(self, code, body=b"", content_type="application/json", **headers):
        if not isinstance(body, bytes):
            body = json.dumps(body, separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for name, value in headers.items():
                self.send_header(name.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def tenant(self):
        token = self.headers.get("Authorization", "")
        tenant = self.server.tokens.get(token.removeprefix("Bearer ")) if token.startswith("Bearer ") else None
        if tenant is None:
            self.reply(401, {"error": "unauthorized"})
        return tenant

    def body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 262_144:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
            return body
        except (ValueError, UnicodeError):
            self.reply(400, {"error": "invalid_body"})
            return None

    def stream(self, turn_id):
        # The fixture deliberately emits a finite SSE stream with comments,
        # CRLF, multiple data fields, and one final terminal event.
        payload = (
            ': heartbeat\r\n\r\n'
            'event: token\r\n'
            'data: {"text":\r\n'
            'data: "acknowledged"}\r\n\r\n'
            'event: done\r\n'
            f'data: {json.dumps({"turn_id": turn_id})}\r\n\r\n'
        ).encode("utf-8")
        # Actually deliver chunks, deliberately splitting SSE fields/lines.
        # The client must parse event framing, not HTTP chunk boundaries.
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for offset in range(0, len(payload), 17):
                data = payload[offset:offset + 17]
                self.wfile.write(f"{len(data):x}\r\n".encode("ascii") + data + b"\r\n")
                self.wfile.flush()
                time.sleep(0.003)
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"ready": True})
        if self.path == "/diagnostics/trap":
            with self.server.lock:
                self.server.trap_requests += 1
            return self.reply(200, {"trap": True})
        if self.path == "/diagnostics/trap-count":
            with self.server.lock:
                count = self.server.trap_requests
            return self.reply(200, {"count": count})
        if self.path == "/diagnostics/redirect":
            return self.reply(302, b"", Location="/diagnostics/trap")
        if self.path == "/diagnostics/slow":
            time.sleep(2)
            return self.reply(200, {"slow": True})
        if self.path == "/diagnostics/oversize":
            return self.reply(200, b"x" * 65536, "text/plain")
        if self.path == "/diagnostics/truncated-sse":
            return self.reply(200, b"event: token\ndata: hello\n\n", "text/event-stream")
        if self.path == "/diagnostics/duplicate-terminal":
            return self.reply(200, b"event: done\ndata: 1\n\nevent: done\ndata: 2\n\n", "text/event-stream")
        if self.path == "/diagnostics/sentinel-sse":
            return self.reply(200, b'data: {"text":"chunk"}\n\ndata: [DONE]\n\n', "text/event-stream")
        if self.path == "/diagnostics/bad-json":
            return self.reply(200, b'{"amount":1e999}')
        match = re.fullmatch(r"/v1/conversations/([a-f0-9-]+)", self.path)
        if not match:
            return self.reply(404, {"error": "not_found"})
        tenant = self.tenant()
        if not tenant:
            return
        with self.server.lock:
            chat = self.server.conversations.get(match.group(1))
            if not chat or chat["tenant"] != tenant:
                return self.reply(404, {"error": "not_found"})
            snapshot = {"id": match.group(1), "messages": list(chat["messages"])}
        return self.reply(200, snapshot)

    def do_POST(self):
        tenant = self.tenant()
        if not tenant:
            return
        body = self.body()
        if body is None:
            return
        if self.path == "/v1/conversations":
            chat_id = str(uuid.uuid4())
            with self.server.lock:
                self.server.conversations[chat_id] = {"tenant": tenant, "messages": [], "keys": {}}
            return self.reply(201, {"id": chat_id})
        match = re.fullmatch(r"/v1/conversations/([a-f0-9-]+)/messages", self.path)
        if not match:
            return self.reply(404, {"error": "not_found"})
        key = self.headers.get("Idempotency-Key")
        text = body.get("content")
        if not key or not isinstance(text, str) or not text:
            return self.reply(400, {"error": "invalid_turn"})
        with self.server.lock:
            chat = self.server.conversations.get(match.group(1))
            if not chat or chat["tenant"] != tenant:
                return self.reply(404, {"error": "not_found"})
            existing = chat["keys"].get(key)
            if existing:
                if existing["content"] != text:
                    return self.reply(409, {"error": "idempotency_conflict"})
                turn_id = existing["id"]
            else:
                turn_id = str(uuid.uuid4())
                chat["keys"][key] = {"id": turn_id, "content": text}
                chat["messages"] += [
                    {"role": "user", "content": text, "turn_id": turn_id},
                    {"role": "assistant", "content": "acknowledged", "turn_id": turn_id},
                ]
        return self.stream(turn_id)


class FixtureServer(ThreadingHTTPServer):
    """Single, isolated in-memory fixture, bound only to IPv4 loopback."""

    daemon_threads = True

    def __init__(self, port, alpha_token, beta_token):
        if not alpha_token or not beta_token or alpha_token == beta_token:
            raise ValueError("synthetic tenant tokens must be nonempty and distinct")
        self.tokens = {alpha_token: "alpha", beta_token: "beta"}
        self.conversations = {}
        self.lock = threading.Lock()
        self.trap_requests = 0
        super().__init__(("127.0.0.1", port), Handler)

    def handle_error(self, request, client_address):
        # The fixture never logs request contents or bearer tokens.
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--port-file", type=Path, help="Optional ready signal (ephemeral port for tests)")
    args = parser.parse_args()
    alpha = os.environ.get("ALPHA_TOKEN", "alpha-demo-token")
    beta = os.environ.get("BETA_TOKEN", "beta-demo-token")
    if not alpha or not beta or alpha == beta:
        parser.error("synthetic tenant tokens must be nonempty and distinct")
    with FixtureServer(args.port, alpha, beta) as server:
        port = server.server_address[1]
        if args.port_file:
            args.port_file.write_text(str(port), encoding="ascii")
        print(f"Fixture listening on http://127.0.0.1:{port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
