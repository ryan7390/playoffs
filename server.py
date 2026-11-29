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
# Share-card fonts, loaded only when the Share dialog opens. Only these exact files are served.
FONTS = {f"/fonts/{path.name}": path.read_bytes() for path in (ROOT / "fonts").glob("*.woff2")}
TTL = 300
RETRY = 60
lock = threading.Lock()
cached = None
checked = float("-inf")
attempted = float("-inf")

def league():
    global cached, checked, attempted
    if not lock.acquire(blocking=False):
        previous = cached
        if previous is not None:
            return previous
        # On first load, wait for the instance's initial fetch to finish.
        with lock:
            return cached
    try:
        now = time.monotonic()
        if now - checked >= TTL and now - attempted >= RETRY:
            attempted = now
            try:
                result = sanitize(fetch())
                cached = json.dumps(result, separators=(",", ":"), allow_nan=False).encode()
                checked = time.monotonic()
                print("ESPN synchronization succeeded", flush=True)
            except Exception as exc:
                # Only log known, developer-defined error messages, never raw payloads or credentials.
                known = {
                    "Missing ESPN_S2 or SWID repository secret.": "ESPN secrets missing from runtime environment",
                    "Cookie format invalid. Enter values only.": "Invalid cookie formatting",
                    "ESPN request failed or returned invalid JSON.": "ESPN network or JSON response failure",
                    "Unexpected league or season response.": "Unexpected league or season response",
                    "ESPN matchup period is missing or predates Week 12.": "Unexpected matchup period",
                    "League rules differ from calculator assumptions.": "League rule validation failed",
                    "Schedule differs from the original export.": "Schedule validation failed",
                    "Past matchup has no official result yet; retaining previous feed.": "Past matchup result not finalized",
                    "Completed matchup has invalid scores.": "Final score validation failed",
                    "Official winner differs from score comparison; manual review required.": "Winner validation failed",
                    "ESPN did not return all expected matchups.": "Incomplete ESPN schedule",
                }
                message = str(exc) if type(exc) is RuntimeError else ""
                reason = known.get(message, "Unexpected sync failure")
                for status in (301,302,307,308,400,401,403,404,429,500,502,503,504):
                    if message == f"ESPN returned HTTP {status}; check secrets and league access.":
                        reason = f"ESPN HTTP {status}"
                        break
                print(f"ESPN synchronization failed: {reason}; retaining cached data if present", flush=True)
        return cached
    finally:
        lock.release()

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
        elif path in FONTS:
            self.reply(200, FONTS[path], "font/woff2", cache="public, max-age=604800", head=head)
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
