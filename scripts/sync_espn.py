#!/usr/bin/env python3
"""Fetch private ESPN league data; publish only allowlisted aggregate fields."""
import json
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

LEAGUE_ID = 1358009922
SEASON = 2026
URL = f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{SEASON}/segments/0/leagues/{LEAGUE_ID}"
SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
FORECAST = "https://api.open-meteo.com/v1/forecast"
# Home teams that play under a fixed, retractable or canopy roof, and the open-air stadiums' coordinates.
ROOFED = {"ARI","ATL","DAL","DET","HOU","IND","LAC","LAR","LV","MIN","NO"}
STADIUMS = {"BAL":(39.278,-76.623),"BUF":(42.774,-78.787),"CAR":(35.226,-80.853),"CHI":(41.862,-87.617),"CIN":(39.095,-84.516),
            "CLE":(41.506,-81.699),"DEN":(39.744,-105.020),"GB":(44.501,-88.062),"JAX":(30.324,-81.637),"KC":(39.049,-94.484),
            "MIA":(25.958,-80.239),"NE":(42.091,-71.264),"NYG":(40.813,-74.074),"NYJ":(40.813,-74.074),"PHI":(39.901,-75.168),
            "PIT":(40.447,-80.016),"SEA":(47.595,-122.332),"SF":(37.403,-121.970),"TB":(27.976,-82.503),"TEN":(36.166,-86.771),
            "WSH":(38.908,-76.864)}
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
    return request([("view","mMatchupScore"),("view","mMatchup"),("view","mStatus"),("view","mSettings")])

def fetch_week(week):
    """One completed week's box scores, which carry each starter's ESPN projection."""
    return request([("view","mMatchupScore"),("view","mBoxscore"),("scoringPeriodId",week)])

def fetch_rosters(week):
    """Every team's roster for one scoring period, with player projections for that week."""
    return request([("view","mRoster"),("view","mTeam"),("scoringPeriodId",week)])

def fetch_available(slot, week):
    """Unowned players eligible for one lineup slot, most widely rostered first."""
    chosen = {"players":{"filterStatus":{"value":["FREEAGENT","WAIVERS"]},"filterSlotIds":{"value":[slot]},
                         "sortPercOwned":{"sortPriority":1,"sortAsc":False},"limit":60,"offset":0,
                         "filterStatsForTopScoringPeriodIds":{"value":4,"additionalValue":[f"00{SEASON}",f"11{SEASON}{week}"]}}}
    return request([("view","kona_player_info"),("scoringPeriodId",week)], {"X-Fantasy-Filter":json.dumps(chosen)})

def fetch_ratings(week):
    """ESPN's points allowed to each position by every NFL team, in this league's scoring."""
    return request([("view","mPositionalRatings"),("scoringPeriodId",week)])

def fetch_schedule(week):
    """The public NFL scoreboard for one regular-season week. Sends no league cookies."""
    query = urlencode({"seasontype":2,"week":week,"dates":SEASON})
    with build_opener(NoRedirect()).open(Request(SCOREBOARD+"?"+query, headers={"Accept":"application/json"}),timeout=20) as response:
        return json.load(response)

def fetch_forecast(schedule):
    """Hourly forecasts for the open-air home stadiums, in the order open_air() lists them. Sends only coordinates."""
    teams = open_air(schedule)
    days = [datetime.strptime(schedule[team]["kickoff"],"%Y-%m-%dT%H:%M:%SZ") for team in teams]
    query = urlencode({"latitude":",".join(str(STADIUMS[team][0]) for team in teams),
                       "longitude":",".join(str(STADIUMS[team][1]) for team in teams),
                       "hourly":"temperature_2m,precipitation_probability,snowfall,wind_speed_10m,wind_gusts_10m",
                       "temperature_unit":"fahrenheit","wind_speed_unit":"mph","timezone":"GMT",
                       "start_date":f"{min(days):%Y-%m-%d}","end_date":f"{max(days)+timedelta(hours=GAME_HOURS):%Y-%m-%d}"}, safe=",")
    with build_opener(NoRedirect()).open(Request(FORECAST+"?"+query, headers={"Accept":"application/json"}),timeout=20) as response:
        found = json.load(response)
    return found if isinstance(found,list) else [found]

def request(params, extra=None):
    s2 = os.environ.get("ESPN_S2","").strip()
    swid = os.environ.get("SWID","").strip()
    if not s2 or not swid:
        raise RuntimeError("Missing ESPN_S2 or SWID repository secret.")
    if any(c in s2+swid for c in "\r\n;"):
        raise RuntimeError("Cookie format invalid. Enter values only.")
    query = urlencode(params)
    req = Request(URL+"?"+query, headers={
        "Accept":"application/json", "User-Agent":"Mozilla/5.0",
        "X-Fantasy-Platform":"espn-fantasy-web", "X-Fantasy-Source":"kona",
        "Cookie":f"espn_s2={s2}; SWID={swid}", **(extra or {}),
    })
    try:
        with build_opener(NoRedirect()).open(req,timeout=45) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"ESPN returned HTTP {exc.code}; check secrets and league access.") from None
    except (URLError, TimeoutError, ValueError):
        raise RuntimeError("ESPN request failed or returned invalid JSON.") from None

BENCH_SLOTS = {20, 21}  # bench, injured reserve

def history(data):
    """Final scores for every completed week. Optional data: bad rows are skipped, never fatal."""
    current = data.get("status",{}).get("currentMatchupPeriod")
    rows = []
    for game in data.get("schedule",[]) if isinstance(current,int) else []:
        week = game.get("matchupPeriodId")
        home, away = game.get("home") or {}, game.get("away") or {}
        if not isinstance(week,int) or not 1 <= week < current or game.get("winner") not in ("HOME","AWAY","TIE"):
            continue
        ids = [home.get("teamId"), away.get("teamId")]
        scores = [number(home.get("totalPoints")), number(away.get("totalPoints"))]
        if not all(isinstance(i,int) for i in ids) or any(v is None or not 0 <= v <= 500 for v in scores):
            continue
        rows.append({"week":week,"homeId":ids[0],"awayId":ids[1],"scores":scores})
    return sorted(rows, key=lambda row: (row["week"], row["homeId"]))

def week_projections(data, week):
    """ESPN's projected total per team for one week: its stated total, else the starters' projections."""
    out = {}
    for game in data.get("schedule",[]) if isinstance(data,dict) else []:
        if game.get("matchupPeriodId") != week:
            continue
        for key in ("home","away"):
            side = game.get(key) or {}
            team = side.get("teamId")
            if not isinstance(team,int):
                continue
            stated = number(side.get("totalProjectedPoints"))
            if stated is not None and 0 < stated <= 500:
                out[team] = stated
                continue
            roster = side.get("rosterForMatchupPeriod") or side.get("rosterForCurrentScoringPeriod") or {}
            total, found = 0.0, False
            for entry in roster.get("entries",[]) or []:
                if entry.get("lineupSlotId") in BENCH_SLOTS:
                    continue
                for stat in (((entry.get("playerPoolEntry") or {}).get("player") or {}).get("stats") or []):
                    value = number(stat.get("appliedTotal"))
                    if stat.get("statSourceId") == 1 and stat.get("scoringPeriodId") == week and value is not None:
                        total += value
                        found = True
            if found and 0 < total <= 500:
                out[team] = round(total, 2)
    return out

FIRST_PLAYOFF_WEEK, FINAL_WEEK = 15, 17
POSITIONS = {1:"QB",2:"RB",3:"WR",4:"TE",5:"K",16:"D/ST"}
SLOTS = {0:"QB",2:"RB",3:"RB/WR",4:"WR",5:"WR/TE",6:"TE",7:"OP",16:"D/ST",17:"K",20:"BE",21:"IR",23:"FLEX"}
NFL_TEAMS = {1:"ATL",2:"BUF",3:"CHI",4:"CIN",5:"CLE",6:"DAL",7:"DEN",8:"DET",9:"GB",10:"TEN",11:"IND",12:"KC",13:"LV",
             14:"LAR",15:"MIA",16:"MIN",17:"NE",18:"NO",19:"NYG",20:"NYJ",21:"PHI",22:"ARI",23:"PIT",24:"LAC",25:"SF",
             26:"SEA",27:"TB",28:"WSH",29:"CAR",30:"JAX",33:"BAL",34:"HOU"}
INJURIES = {"ACTIVE","QUESTIONABLE","DOUBTFUL","OUT","INJURY_RESERVE","DAY_TO_DAY","SUSPENSION"}

def playoff_games(data):
    """Championship-bracket matchups. Optional data: byes and bad rows are skipped, never fatal."""
    current = data.get("status",{}).get("currentMatchupPeriod")
    rows = []
    for game in data.get("schedule",[]) if isinstance(current,int) else []:
        week = game.get("matchupPeriodId")
        home, away = game.get("home") or {}, game.get("away") or {}
        ids = [home.get("teamId"), away.get("teamId")]
        if (not isinstance(week,int) or not FIRST_PLAYOFF_WEEK <= week <= FINAL_WEEK or
                game.get("playoffTierType") != "WINNERS_BRACKET" or not all(isinstance(i,int) for i in ids)):
            continue
        def points(live, fallback, shown):
            return [live_value(side, live, fallback, projection=True) if shown else None for side in (home, away)]
        winner = {"HOME":ids[0],"AWAY":ids[1]}.get(game.get("winner"))
        rows.append({"week":week,"homeId":ids[0],"awayId":ids[1],"winnerId":winner,
                     "scores":points("totalPointsLive","totalPoints",week == current) if winner is None
                              else points("totalPoints","totalPointsLive",True),
                     "projected":points("totalProjectedPointsLive","totalProjectedPoints",week == current and winner is None)})
    return sorted(rows, key=lambda row: (row["week"], row["homeId"]))

SAFE_LEAD = 25  # points ahead of the opponent's projected total

def semifinal_winner(game):
    """ESPN's winner, else a leader whose score is safely past the opponent's projected total."""
    if game["winnerId"] is not None:
        return game["winnerId"]
    for team, side, other in ((game["homeId"],0,1), (game["awayId"],1,0)):
        score, rival, projected = game["scores"][side], game["scores"][other], game["projected"][other]
        # ESPN's live projection can trail the points already scored, so use whichever is higher.
        if None not in (score, rival, projected) and score - max(rival, projected) >= SAFE_LEAD:
            return team
    return None

def finalists(games):
    """The two teams in the final: ESPN's Week 17 matchup, else both semifinal winners. Otherwise empty."""
    final = [game for game in games if game["week"] == FINAL_WEEK]
    if len(final) == 1:
        return sorted([final[0]["homeId"], final[0]["awayId"]])
    winners = {semifinal_winner(game) for game in games if game["week"] == FINAL_WEEK-1}
    return sorted(winners) if not final and len(winners) == 2 and None not in winners else []

def player_fields(player, week):
    projected = average = None
    for stat in player.get("stats") or []:
        if stat.get("statSourceId") == 1 and stat.get("scoringPeriodId") == week and stat.get("statSplitTypeId",1) == 1:
            projected = number(stat.get("appliedTotal"))
        elif stat.get("statSourceId") == 0 and stat.get("statSplitTypeId") == 0 and stat.get("seasonId") == SEASON:
            average = number(stat.get("appliedAverage"))
    injury = player.get("injuryStatus")
    return {"name":player["fullName"].strip()[:60],"position":POSITIONS.get(player.get("defaultPositionId"),"?"),
            "nfl":NFL_TEAMS.get(player.get("proTeamId")),"injury":injury if injury in INJURIES else None,
            "projected":projected,"average":average}

def available(data, week, limit=12):
    """Allowlisted fields for the unowned players with the best projections for one week."""
    rows = []
    for entry in data.get("players",[]) if isinstance(data,dict) else []:
        player = entry.get("player") or {}
        name = player.get("fullName")
        if entry.get("status") not in ("FREEAGENT","WAIVERS") or not isinstance(name,str) or not name.strip():
            continue
        row = player_fields(player, week)
        if not row["projected"]:
            continue
        recent = {stat["scoringPeriodId"]:number(stat.get("appliedTotal")) for stat in player.get("stats") or []
                  if stat.get("statSourceId") == 0 and stat.get("statSplitTypeId") == 1 and stat.get("seasonId") == SEASON
                  and isinstance(stat.get("scoringPeriodId"),int) and 0 < stat["scoringPeriodId"] < week}
        rows.append({**row, "status":entry["status"], "owned":number((player.get("ownership") or {}).get("percentOwned")),
                     "recent":[[period, recent[period]] for period in sorted(recent)[-4:]]})
    return sorted(rows, key=lambda row: -row["projected"])[:limit]

def lineups(data, week):
    """Allowlisted lineup fields per team: slot, player, position, NFL team, injury, projection, average."""
    out = {}
    for team in data.get("teams",[]) if isinstance(data,dict) else []:
        if not isinstance(team.get("id"),int):
            continue
        rows = []
        for entry in (team.get("roster") or {}).get("entries",[]) or []:
            player = (entry.get("playerPoolEntry") or {}).get("player") or {}
            name = player.get("fullName")
            if not isinstance(name,str) or not name.strip():
                continue
            rows.append({"slot":SLOTS.get(entry.get("lineupSlotId"),"?"), **player_fields(player, week)})
        if rows:
            out[team["id"]] = rows
    return out

def matchup_ranks(data):
    """Per position, each NFL opponent's rank by points allowed: 1 gives up the most (easiest)."""
    ratings = ((data.get("positionAgainstOpponent") or {}).get("positionalRatings") or {}) if isinstance(data,dict) else {}
    out = {}
    for key, position in POSITIONS.items():
        teams = (ratings.get(str(key)) or {}).get("ratingsByOpponent") or {}
        averages = {NFL_TEAMS[number_id]:number(row.get("average")) for number_id, row in
                    ((int(team), row) for team, row in teams.items() if str(team).isdigit())
                    if number_id in NFL_TEAMS and isinstance(row,dict) and number(row.get("average")) is not None}
        if len(averages) == len(NFL_TEAMS) and len(set(averages.values())) > 1:
            out[position] = {team:rank for rank, team in enumerate(sorted(averages, key=lambda team: (-averages[team], team)), 1)}
    return out

def nfl_schedule(data):
    """Each NFL team's opponent, home or away, and kickoff time (UTC)."""
    out, known = {}, set(NFL_TEAMS.values())
    for event in data.get("events",[]) if isinstance(data,dict) else []:
        sides = {side.get("homeAway"):(side.get("team") or {}).get("abbreviation")
                 for side in ((event.get("competitions") or [{}])[0].get("competitors") or [])}
        try:
            kickoff = datetime.fromisoformat(str(event.get("date")).replace("Z","+00:00")).astimezone(timezone.utc)
        except ValueError:
            continue
        home, away = sides.get("home"), sides.get("away")
        if home in known and away in known and home != away:
            for team, opponent in ((home, away), (away, home)):
                out[team] = {"opponent":opponent,"home":team == home,"kickoff":kickoff.strftime("%Y-%m-%dT%H:%M:%SZ")}
    return out

GAME_HOURS = 3

def open_air(schedule):
    return sorted(team for team, game in schedule.items() if game["home"] and team in STADIUMS)

def game_weather(schedule, forecasts):
    """Per home team: a roof, or the forecast over the game's three hours (averages; worst gust and rain chance)."""
    out = {team:{"roof":True} for team, game in schedule.items() if game["home"] and team in ROOFED}
    teams = open_air(schedule)
    if len(forecasts) != len(teams):
        return out
    for team, forecast in zip(teams, forecasts):
        hourly = forecast.get("hourly") or {}
        kickoff = datetime.strptime(schedule[team]["kickoff"],"%Y-%m-%dT%H:%M:%SZ")
        # Kickoffs a few minutes past the hour use that hour; the forecast is hourly.
        hours = {(kickoff.replace(minute=0)+timedelta(hours=n)).strftime("%Y-%m-%dT%H:%M") for n in range(GAME_HOURS)}
        spots = [i for i, hour in enumerate(hourly.get("time") or []) if hour in hours]
        def values(key):
            series = hourly.get(key) or []
            return [value for value in (number(series[i]) for i in spots if i < len(series)) if value is not None]
        temp, wind, gust = values("temperature_2m"), values("wind_speed_10m"), values("wind_gusts_10m")
        rain, snow = values("precipitation_probability"), values("snowfall")
        if len(spots) == GAME_HOURS and temp and wind:
            out[team] = {"temp":round(sum(temp)/len(temp)),"wind":round(sum(wind)/len(wind)),"gust":round(max(gust)) if gust else None,
                         "rain":round(max(rain)) if rain else None,"snow":sum(snow) > 0}
    return out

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
    return {"season":SEASON,"leagueId":LEAGUE_ID,"currentWeek":current,"updatedAt":datetime.now(timezone.utc).isoformat(),"games":games,
            "history":history(data),"playoffs":playoff_games(data)}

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
