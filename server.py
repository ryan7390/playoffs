"""Cloud Run entry point. Credentials are injected at runtime by Secret Manager."""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from scripts.sync_espn import fetch, sanitize

ROOT = Path(__file__).resolve().parent
INDEX = (ROOT / "index.html").read_bytes()
TTL = 300
RETRY = 60
lock = threading.Lock()
cached = None
checked = float("-inf")
attempted = float("-inf")

def league():
    global cached, checked, attempted
    with lock:
        now = time.monotonic()
        if now - checked >= TTL and now - attempted >= RETRY:
            attempted = now
            try:
                result = sanitize(fetch())
                cached = json.dumps(result, separators=(",", ":"), allow_nan=False).encode()
                checked = time.monotonic()
                print("ESPN synchronization succeeded", flush=True)
            except Exception:
                # Do not log raw responses, headers, cookies or exception messages.
                print("ESPN synchronization failed; retaining cached data if present", flush=True)
        return cached

class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Avoid recording arbitrary query strings.
        pass

    def reply(self, status, body, kind, cache="no-store", head=False):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def route(self, head=False):
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self.reply(200, INDEX, "text/html; charset=utf-8", head=head)
        elif path == "/healthz":
            self.reply(200, b'{"status":"ok"}', "application/json", head=head)
        elif path == "/league.json":
            data = league()
            if data is None:
                self.reply(503, b'{"error":"ESPN data temporarily unavailable"}', "application/json", head=head)
            else:
                self.reply(200, data, "application/json", head=head)
        else:
            self.reply(404, b"Not found", "text/plain", head=head)

    def do_GET(self):
        self.route()

    def do_HEAD(self):
        self.route(head=True)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
