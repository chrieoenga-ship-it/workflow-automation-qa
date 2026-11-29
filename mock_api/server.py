"""Local mock of the order-fulfilment REST API (standard library only).

Behaviour per order is scripted in a scenarios file:

    {"ORD-000012": ["503", "503", "ok"], "ORD-000020": ["timeout", "ok"]}

Each request for that order consumes the next step; after the last step the
last one repeats. Steps:

    ok       accept the order: 201 with a confirmation_id (200 + duplicate=true
             if the Idempotency-Key was already accepted)
    timeout  accept the order but answer only after `slow_response` seconds,
             so the client times out although the order now exists
    drop     close the connection without answering (order not created)
    429 500 502 503 504   answer with that status (order not created)
    400 409 422           answer with that permanent error (order not created)

Orders without a scenario always get "ok". Endpoints:
    GET  /health      liveness check
    POST /orders      submit an order (requires an Idempotency-Key header)
    GET  /stats       counters used by tests and the demo
"""

from __future__ import annotations

import argparse
import hashlib
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REQUIRED = ("order_id", "customer_email", "product_sku", "quantity", "unit_price", "currency", "order_date", "total")
STATUS_STEPS = {"400", "409", "422", "429", "500", "502", "503", "504"}
VALID_STEPS = STATUS_STEPS | {"ok", "timeout", "drop"}
ERROR_TEXT = {
    "400": "E_BAD_REQUEST", "409": "E_CONFLICT", "422": "E_PRODUCT_DISCONTINUED",
    "429": "E_TOO_MANY_REQUESTS", "500": "E_INTERNAL_ERROR", "502": "E_BAD_GATEWAY",
    "503": "E_SERVICE_UNAVAILABLE", "504": "E_GATEWAY_TIMEOUT",
}


def load_scenarios(path: str | Path | None) -> dict[str, list[str]]:
    if not path:
        return {}
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    data = data.get("scenarios", data)
    scenarios = {}
    for order_id, steps in data.items():
        if order_id.startswith("_"):
            continue  # comments
        if isinstance(steps, str):
            steps = [steps]
        bad = [s for s in steps if s not in VALID_STEPS]
        if bad or not steps:
            raise ValueError(f"Invalid scenario steps for {order_id}: {steps}")
        scenarios[order_id] = list(steps)
    return scenarios


class MockState:
    def __init__(self, scenarios: dict[str, list[str]], slow_response: float, state_file: str | Path | None = None):
        self.scenarios = scenarios
        self.slow_response = slow_response
        self.lock = threading.Lock()
        self.attempts: dict[str, int] = {}
        self.accepted: dict[str, dict] = {}  # idempotency key -> stored order
        self.requests = 0
        self.created = 0
        self.duplicates = 0
        # Optional durable storage, like a real API's database: accepted orders survive restarts.
        self.state_file = Path(state_file) if state_file else None
        if self.state_file and self.state_file.exists():
            self.accepted = json.loads(self.state_file.read_text(encoding="utf-8"))

    def _save(self) -> None:
        if self.state_file:
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.accepted), encoding="utf-8")
            tmp.replace(self.state_file)

    def next_step(self, order_id: str) -> str:
        with self.lock:
            n = self.attempts.get(order_id, 0)
            self.attempts[order_id] = n + 1
            self.requests += 1
        steps = self.scenarios.get(order_id, ["ok"])
        return steps[min(n, len(steps) - 1)]

    def accept(self, key: str, payload: dict) -> tuple[int, dict]:
        with self.lock:
            if key in self.accepted:
                self.duplicates += 1
                stored = self.accepted[key]
                return 200, {"confirmation_id": stored["confirmation_id"], "status": "accepted", "duplicate": True}
            confirmation = "CNF-" + hashlib.sha256(key.encode()).hexdigest()[:10].upper()
            self.accepted[key] = {"confirmation_id": confirmation, "order": payload}
            self.created += 1
            self._save()
            return 201, {"confirmation_id": confirmation, "status": "accepted", "duplicate": False}

    def stats(self) -> dict:
        with self.lock:
            return {"requests": self.requests, "created": self.created, "duplicates": self.duplicates,
                    "accepted_keys": sorted(self.accepted)}


class Handler(BaseHTTPRequestHandler):
    server_version = "MockOrderAPI/1.0"
    state: MockState  # set by the server factory

    def log_message(self, fmt, *args):  # keep test output quiet
        pass

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client gave up (timeout); the order is still stored

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        elif self.path == "/stats":
            self._send(200, self.state.stats())
        else:
            self._send(404, {"error": "E_NOT_FOUND"})

    def do_POST(self):
        if self.path != "/orders":
            self._send(404, {"error": "E_NOT_FOUND"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"null")
        except json.JSONDecodeError:
            self._send(400, {"error": "E_BAD_JSON"})
            return
        if not isinstance(payload, dict) or any(k not in payload for k in REQUIRED):
            self._send(400, {"error": "E_MISSING_FIELDS"})
            return
        key = self.headers.get("Idempotency-Key")
        if not key:
            self._send(400, {"error": "E_MISSING_IDEMPOTENCY_KEY"})
            return

        step = self.state.next_step(str(payload["order_id"]))
        if step == "drop":
            self.close_connection = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return
        if step in STATUS_STEPS:
            self._send(int(step), {"error": ERROR_TEXT[step]})
            return
        status, body = self.state.accept(key, payload)
        if step == "timeout":
            time.sleep(self.state.slow_response)
        self._send(status, body)


class MockApiServer:
    """Runs the mock API in a background thread. Use as a context manager."""

    def __init__(self, scenarios: dict[str, list[str]] | None = None, slow_response: float = 1.5,
                 host: str = "127.0.0.1", port: int = 0, state_file: str | Path | None = None):
        self.state = MockState(scenarios or {}, slow_response, state_file)
        handler = type("BoundHandler", (Handler,), {"state": self.state})
        self.httpd = ThreadingHTTPServer((host, port), handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> MockApiServer:
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def __enter__(self) -> MockApiServer:
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the mock order API in the foreground.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8085)
    parser.add_argument("--scenarios", help="JSON file of scripted responses per order_id")
    parser.add_argument("--slow-response", type=float, default=1.5, help="seconds before answering 'timeout' steps")
    parser.add_argument("--state-file", help="JSON file that keeps accepted orders between restarts")
    args = parser.parse_args(argv)
    server = MockApiServer(load_scenarios(args.scenarios), args.slow_response, args.host, args.port, args.state_file)
    print(f"Mock order API listening on {server.url} (Ctrl+C to stop)")
    try:
        server.httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.httpd.server_close()


if __name__ == "__main__":
    main()
