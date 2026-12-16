"""A real HTTP server on a free localhost port that speaks the llama-server API.

Each connection gets its own thread (no connection limit), so held requests
never block new ones. Endpoints: POST /v1/chat/completions (OpenAI SSE, usage
on the last JSON chunk), GET /slots, GET /metrics, POST /tokenize, GET /health.
"""
import json
import select
import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests.mock_llama.control import MockControl

N_SLOTS = 4


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "mock-llama/1"

    def log_message(self, format, *args):  # keep test output quiet
        return

    @property
    def control(self) -> MockControl:
        return self.server.control

    # ---- helpers
    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            return {}

    def _send(self, status, payload, ctype="application/json"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _peer_gone(self):
        """True when the client closed its side of the connection."""
        try:
            readable, _, _ = select.select([self.connection], [], [], 0)
            if not readable:
                return False
            return self.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def _chunk(self, obj):
        self.wfile.write(("data: " + json.dumps(obj) + "\n\n").encode())
        self.wfile.flush()

    # ---- routes
    def do_GET(self):
        self.control.record_request(self.path, self.headers, None)
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        elif self.path.startswith("/slots"):
            busy = self.control.snapshot()["in_flight"]
            slots = [{"id": i, "is_processing": i < busy} for i in range(N_SLOTS)]
            self._send(200, slots)
        elif self.path.startswith("/metrics"):
            busy = self.control.snapshot()["in_flight"]
            text = (
                "llamacpp:requests_processing {}\n"
                "llamacpp:requests_deferred {}\n".format(min(busy, N_SLOTS), max(busy - N_SLOTS, 0))
            )
            self._send(200, text.encode(), "text/plain; version=0.0.4")
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        body = self._body()
        self.control.record_request(self.path, self.headers, body)
        if self.path == "/tokenize":
            self.control.count_tokenize()
            words = str(body.get("content", "")).split() or [""]
            self._send(200, {"tokens": list(range(1, len(words) + 1))})
        elif self.path == "/v1/chat/completions":
            self._completion()
        else:
            self._send(404, {"error": "not found"})

    def _completion(self):
        ctl = self.control
        ctl.begin()
        completed = False
        try:
            completed = self._stream_reply(ctl)
        except OSError:
            completed = False
        finally:
            ctl.finish(completed)

    def _stream_reply(self, ctl):
        cfg = ctl.snapshot()
        n = int(cfg["tokens_per_reply"])
        hold_after = cfg["hold_after_tokens"]
        first_batch = 0 if hold_after is None else min(int(hold_after), n)
        if cfg["mode"] == "hold" and hold_after is None:
            if not ctl.take_permit(self._peer_gone):
                return False
            cfg = ctl.snapshot()
        if cfg["fail_status"]:
            self._send(int(cfg["fail_status"]), {"error": {"message": "mock failure"}})
            return True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        breaking = ctl.take_break()
        for i in range(n):
            if i == first_batch and breaking:
                # reset (RST), as a broken connection does; a clean close would read as a normal end of body
                self.wfile.flush()
                self.close_connection = True
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                self.connection.close()
                return False
            if i == first_batch and hold_after is not None and cfg["mode"] == "hold":
                if not ctl.take_permit(self._peer_gone):
                    return False
            self._chunk({"choices": [{"index": 0, "delta": {"content": "tok%d " % i}}]})
        self._chunk(
            {
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"completion_tokens": n, "prompt_tokens": 1, "total_tokens": n + 1},
            }
        )
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        return True


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # many held requests may connect at once


class MockLlama:
    """Handle returned by start_mock_llama(): base_url, control, stop()."""

    def __init__(self, control=None):
        self.control = control or MockControl()
        self._httpd = _Server(("127.0.0.1", 0), _Handler)
        self._httpd.control = self.control
        host, port = self._httpd.server_address[:2]
        self.base_url = "http://{}:{}".format(host, port)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self):
        self.control.mode = "auto"
        self.control.release(10_000)
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


def start_mock_llama(control=None):
    return MockLlama(control)
