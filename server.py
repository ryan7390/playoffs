"""Cloud Run entry point. Credentials are injected at runtime by Secret Manager."""
import gzip
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from scripts.sync_espn import (FINAL_WEEK, FIRST_PLAYOFF_WEEK, ROOFED, STADIUMS, available, fetch, fetch_available, fetch_forecast, fetch_ratings,
                               fetch_rosters, fetch_schedule, fetch_week, finalists, lineups, matchup_ranks, nfl_schedule, stadium_weather,
                               sanitize, week_projections)

ROOT = Path(__file__).resolve().parent
INDEX = (ROOT / "index.html").read_bytes()
# Share-card fonts, loaded only when the Share dialog opens. Only these exact files are served.
FONTS = {f"/fonts/{path.name}": path.read_bytes() for path in (ROOT / "fonts").glob("*.woff2")}
# Versioned third-party scripts (three.js for the outcome galaxy), loaded only when needed.
# File names carry the version, so they can be cached for a long time; gzip is prepared once.
VENDOR = {f"/vendor/{path.name}": (path.read_bytes(), gzip.compress(path.read_bytes(), 9, mtime=0))
          for path in (ROOT / "vendor").glob("*.js")}
TTL = 300
RETRY = 60
lock = threading.Lock()
cached = None
checked = float("-inf")
attempted = float("-inf")
# Past weeks' ESPN projections never change, so each is fetched once per instance, in the
# background, and folded into the published history. A failure only leaves them empty.
latest = None
projections = {}
projection_tries = {}
projection_lock = threading.Lock()
projection_worker = None
PROJECTION_RETRY = 1800
# Lineups for the championship game. Player names are published for the two finalists only;
# until they are known, the feed carries just counts that show the rosters could be read.
rosters = {}
rosters_tried = float("-inf")
ROSTER_TTL = 900
# Best unowned players for the final, by lineup slot.
pickups = {}
# NFL opponents, kickoffs and matchup ranks for that week.
nfl = {}
PICKUP_SLOTS = {"D/ST": 16, "K": 17, "FLEX": 23, "QB": 0}

def publish():
    """Serialize the latest feed with whatever past-week projections are known."""
    global cached
    data = dict(latest)
    data["history"] = [dict(row, projected=[projections.get(row["week"], {}).get(row[key]) for key in ("homeId","awayId")])
                       for row in latest.get("history", [])]
    if rosters:
        teams = finalists(latest.get("playoffs", []))
        players = [player for rows in rosters.values() for player in rows]
        data["final"] = {
            "week": FINAL_WEEK, "teamIds": teams,
            "lineups": {str(team): rosters[team] for team in teams if team in rosters},
            "check": {"teams": len(rosters), "players": len(players),
                      "projected": sum(player["projected"] is not None for player in players)}}
    if pickups:
        data["available"] = pickups
    if nfl:
        data["nfl"] = nfl
    cached = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()

def fill_rosters():
    """Load the final's lineups first, then opponents, matchup ranks and pickups side by side."""
    global rosters_tried
    now = time.monotonic()
    if latest.get("currentWeek", 0) < FIRST_PLAYOFF_WEEK or now - rosters_tried < ROSTER_TTL:
        return
    rosters_tried = now

    def store(label, load, save):
        started = time.monotonic()
        try:
            found = load()
        except Exception:
            print(f"ESPN {label} unavailable; will retry later", flush=True)
            return
        if found:
            with projection_lock:
                save(found)
                publish()
            print(f"ESPN {label} loaded in {time.monotonic() - started:.1f}s", flush=True)

    def save_rosters(found):
        global rosters
        rosters = found

    def save_nfl(key):
        def save(found):
            global nfl
            nfl = {**nfl, key: found}
        return save

    def save_pickups(slot):
        def save(found):
            global pickups
            pickups = {**pickups, slot: found}
        return save

    store("rosters", lambda: lineups(fetch_rosters(FINAL_WEEK), FINAL_WEEK), save_rosters)
    jobs = [("NFL schedule", lambda: nfl_schedule(fetch_schedule(FINAL_WEEK)), save_nfl("schedule")),
            ("matchup ranks", lambda: matchup_ranks(fetch_ratings(FINAL_WEEK)), save_nfl("ranks"))]
    jobs += [(f"available {label}", lambda slot=slot: available(fetch_available(slot, FINAL_WEEK), FINAL_WEEK), save_pickups(label))
             for label, slot in PICKUP_SLOTS.items()]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for job in jobs:
            pool.submit(store, *job)
    store("game weather", lambda: load_weather(nfl.get("schedule", {})), save_nfl("weather"))

def load_weather(schedule):
    """Weather by home team, one request per open-air stadium. A failed one keeps its previous forecast."""
    def load(team):
        try:
            return stadium_weather(team, schedule[team]["kickoff"], None if team in ROOFED else fetch_forecast(team))
        except Exception:
            print(f"Forecast for {team} unavailable; will retry later", flush=True)
            return None
    teams = [team for team, game in schedule.items() if game["home"] and (team in ROOFED or team in STADIUMS)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        found = dict(zip(teams, pool.map(load, teams)))
    return {**nfl.get("weather", {}), **{team: weather for team, weather in found.items() if weather}}

def fill_projections():
    global projection_worker
    try:
        fill_rosters()
        weeks = sorted({row["week"] for row in latest.get("history", [])} - set(projections))
        for week in weeks:
            now = time.monotonic()
            if now - projection_tries.get(week, float("-inf")) < PROJECTION_RETRY:
                continue
            projection_tries[week] = now
            try:
                found = week_projections(fetch_week(week), week)
            except Exception:
                print(f"ESPN projections for week {week} unavailable; will retry later", flush=True)
                continue
            if found:
                with projection_lock:
                    projections[week] = found
                    publish()
        print(f"ESPN projections cached for {len(projections)} past weeks", flush=True)
    finally:
        projection_worker = None

def start_projection_worker():
    global projection_worker
    if projection_worker is None and latest is not None:
        projection_worker = threading.Thread(target=fill_projections, daemon=True)
        projection_worker.start()

def league():
    global cached, checked, attempted, latest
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
                with projection_lock:
                    latest = result
                    publish()
                checked = time.monotonic()
                print("ESPN synchronization succeeded", flush=True)
                start_projection_worker()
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

    def reply(self, status, body, kind, cache="no-store", head=False, encoding=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if encoding:
            self.send_header("Content-Encoding", encoding)
            self.send_header("Vary", "Accept-Encoding")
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
        elif path in VENDOR:
            raw, packed = VENDOR[path]
            accepts = "gzip" in self.headers.get("Accept-Encoding", "")
            self.reply(200, packed if accepts else raw, "text/javascript; charset=utf-8",
                       cache="public, max-age=2592000, immutable", head=head, encoding="gzip" if accepts else None)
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
