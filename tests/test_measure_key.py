"""measure_throughput.py sends MEASURE_API_KEY only as X-API-Key and refuses to run without it."""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "measure_throughput.py"


class _Gateway(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.seen.append((self.path, self.headers.get("X-API-Key"), raw.decode()))
        data = json.dumps({"text": "ok", "blocked": False, "output_tokens": 4, "thinking_tokens": 0,
                           "ttft_ms": 5, "total_ms": 50, "tokens_per_second": 20.0}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _measure(**env):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Gateway)
    httpd.seen = []
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    child = {k: v for k, v in os.environ.items() if k not in ("MEASURE_API_KEY", "ALB_DNS")}
    child.update(env)
    try:
        r = subprocess.run([sys.executable, str(SCRIPT), "--url", "http://127.0.0.1:%d" % httpd.server_address[1],
                            "--slots", "2", "--repeats", "1", "--max-tokens", "4"],
                           cwd=str(ROOT), env=child, capture_output=True, text=True, timeout=60)
    finally:
        httpd.shutdown()
        httpd.server_close()
    return r, httpd.seen


def test_key_sent_as_header_only():
    r, seen = _measure(MEASURE_API_KEY="measure-key-x1")
    assert r.returncode == 0, r.stderr
    assert len(seen) == 4
    for path, header, body in seen:
        assert path == "/v1/chat" and header == "measure-key-x1"
        assert "measure-key-x1" not in body
    assert "measure-key-x1" not in r.stdout + r.stderr


def test_missing_key_exits_2_without_requests():
    r, seen = _measure()
    assert r.returncode == 2 and "MEASURE_API_KEY" in r.stderr
    assert seen == []
