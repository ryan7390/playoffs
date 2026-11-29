#!/usr/bin/env python3
"""Fetch private ESPN league data; publish only allowlisted aggregate fields."""
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

LEAGUE_ID = 1358009922
SEASON = 2026
URL = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{SEASON}/segments/0/leagues/{LEAGUE_ID}"
EXPECTED = {
  12: {(10,11),(5,9),(12,1),(7,2),(8,6)},
  13: {(5,10),(11,12),(9,7),(1,8),(2,6)},
  14: {(10,12),(7,5),(8,11),(6,9),(2,1)},
}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def number(value):
    if isinstance(value, (int,float)) and not isinstance(value,bool) and math.isfinite(value):
        return round(value,2)
    return None

def live_value(side, live_key, fallback_key, projection=False):
    for key in (live_key, fallback_key):
        value = number(side.get(key))
        if value is not None and (not projection or 0 <= value <= 500):
            return value
    return None

def fetch():
    s2 = os.environ.get("ESPN_S2","").strip()
    swid = os.environ.get("SWID","").strip()
    if not s2 or not swid:
        raise RuntimeError("Missing ESPN_S2 or SWID repository secret.")
    if any(c in s2+swid for c in "\r\n;"):
        raise RuntimeError("Cookie format invalid. Enter values only.")
    query = urlencode([("view","mMatchupScore"),("view","mMatchup"),("view","mStatus"),("view","mSettings")])
    req = Request(URL+"?"+query, headers={
        "Accept":"application/json", "User-Agent":"Mozilla/5.0",
        "X-Fantasy-Platform":"espn-fantasy-web", "X-Fantasy-Source":"kona",
        "Cookie":f"espn_s2={s2}; SWID={swid}",
    })
    try:
        with build_opener(NoRedirect()).open(req,timeout=45) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"ESPN returned HTTP {exc.code}; check secrets and league access.") from None
    except (URLError, TimeoutError, ValueError):
        raise RuntimeError("ESPN request failed or returned invalid JSON.") from None

def sanitize(data):
    if not isinstance(data,dict) or data.get("id")!=LEAGUE_ID or data.get("seasonId")!=SEASON:
        raise RuntimeError("Unexpected league or season response.")
    current = data.get("status",{}).get("currentMatchupPeriod")
    if not isinstance(current,int) or current<12:
        raise RuntimeError("ESPN matchup period is missing or predates Week 12.")
    rules=data.get("settings",{}).get("scheduleSettings",{})
    if rules.get("playoffTeamCount")!=6 or rules.get("matchupPeriodCount")!=14 or rules.get("playoffSeedingRule")!="TOTAL_POINTS_SCORED":
        raise RuntimeError("League rules differ from calculator assumptions.")
    games=[]
    for game in data.get("schedule",[]):
        week=game.get("matchupPeriodId")
        if week not in EXPECTED:
            continue
        home,away=game.get("home",{}),game.get("away",{})
        pair=(home.get("teamId"),away.get("teamId"))
        if pair not in EXPECTED[week]:
            raise RuntimeError("Schedule differs from the original export.")
        # Only completed matchup periods are locked; live leaders are never final.
        final=week<current and game.get("winner") in ("HOME","AWAY","TIE")
        if week<current and not final:
            raise RuntimeError("Past matchup has no official result yet; retaining previous feed.")
        def score(side):
            if week>current:
                return None
            if final:
                return number(side.get("totalPoints"))
            return live_value(side, "totalPointsLive", "totalPoints")
        scores=[score(home),score(away)]
        if final:
            if any(v is None or v<0 or v>500 for v in scores):
                raise RuntimeError("Completed matchup has invalid scores.")
            winner="HOME" if scores[0]>scores[1] else "AWAY" if scores[1]>scores[0] else "TIE"
            if winner!=game.get("winner"):
                raise RuntimeError("Official winner differs from score comparison; manual review required.")
        projected=[
            live_value(side, "totalProjectedPointsLive", "totalProjectedPoints", projection=True)
            if week == current else None
            for side in (home, away)
        ]
        games.append({"week":week,"homeId":pair[0],"awayId":pair[1],"final":final,"scores":scores,"projected":projected})
    for week,pairs in EXPECTED.items():
        actual=[(g["homeId"],g["awayId"]) for g in games if g["week"]==week]
        if len(actual)!=5 or set(actual)!=pairs:
            raise RuntimeError("ESPN did not return all expected matchups.")
    return {"season":SEASON,"leagueId":LEAGUE_ID,"currentWeek":current,"updatedAt":datetime.now(timezone.utc).isoformat(),"games":games}

def main():
    output=sanitize(fetch())
    path=Path("public/league.json")
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(output,indent=2)+"\n",encoding="utf-8")
    print(f"Sanitized {len(output['games'])} matchups; current week {output['currentWeek']}.")
if __name__=="__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
