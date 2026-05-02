"""
Custom metrics sample app for GKE autoscaling demo.

Endpoints:
  GET  /metrics  - Prometheus text format metrics (app_queue_depth)
  GET  /healthz  - Health check
  POST /enqueue  - Increment queue_depth by 1 (simulates work arriving)
  POST /dequeue  - Decrement queue_depth by 1 (simulates work completed)
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

_lock = threading.Lock()
_queue_depth = 0


def _metrics_text() -> str:
    with _lock:
        depth = _queue_depth
    return (
        "# HELP app_queue_depth Current number of pending items in the queue\n"
        "# TYPE app_queue_depth gauge\n"
        f"app_queue_depth {depth}\n"
    )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # アクセスログを標準出力に出力（Pod ログとして残す）
        print(f"{self.address_string()} - {format % args}", flush=True)

    def _send_json(self, status: int, data: dict):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/metrics":
            body = _metrics_text().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/healthz":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        global _queue_depth
        if self.path == "/enqueue":
            with _lock:
                _queue_depth += 1
                depth = _queue_depth
            self._send_json(200, {"queue_depth": depth})
        elif self.path == "/dequeue":
            with _lock:
                _queue_depth = max(0, _queue_depth - 1)
                depth = _queue_depth
            self._send_json(200, {"queue_depth": depth})
        else:
            self._send_json(404, {"error": "not found"})


if __name__ == "__main__":
    server = HTTPServer(("0.0.0.0", 8080), Handler)
    print("queue-app started on :8080", flush=True)
    server.serve_forever()
