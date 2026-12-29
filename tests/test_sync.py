import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import patch

import server
from scripts.sync_espn import live_value


class FeedTests(TestCase):
    def test_null_or_invalid_live_projection_uses_fallback(self):
        for invalid in (None, "bad", -1, 501):
            with self.subTest(invalid=invalid):
                self.assertEqual(live_value({"live": invalid, "fallback": 125},
                                             "live", "fallback", projection=True), 125)
        self.assertEqual(live_value({"live": 0, "fallback": 125},
                                     "live", "fallback", projection=True), 0)

    def test_warm_cache_reader_does_not_wait_for_refresh(self):
        reading, release = Event(), Event()

        def slow_feed():
            reading.set()
            if not release.wait(3):
                raise TimeoutError("test did not release fetch")
            raise RuntimeError("fixture error")

        with patch.multiple(server, cached=b"previous", checked=float("-inf"), attempted=float("-inf"),
                            fetch=slow_feed), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(server.league)
            try:
                self.assertTrue(reading.wait(1))
                self.assertEqual(pool.submit(server.league).result(timeout=1), b"previous")
            finally:
                release.set()
            self.assertEqual(first.result(timeout=1), b"previous")


def side(team, points=None, projected=None, roster=None):
    data = {"teamId": team}
    if points is not None:
        data["totalPoints"] = points
    if projected is not None:
        data["totalProjectedPoints"] = projected
    if roster is not None:
        data["rosterForMatchupPeriod"] = {"entries": roster}
    return data


def starter(slot, *stats):
    return {"lineupSlotId": slot, "playerPoolEntry": {"player": {"stats": [
        {"statSourceId": source, "scoringPeriodId": week, "appliedTotal": total} for source, week, total in stats]}}}


class HistoryTests(TestCase):
    def test_history_keeps_completed_weeks_and_skips_bad_rows(self):
        from scripts.sync_espn import history
        data = {"status": {"currentMatchupPeriod": 3}, "schedule": [
            {"matchupPeriodId": 1, "winner": "HOME", "home": side(5, 120.5), "away": side(9, 99)},
            {"matchupPeriodId": 2, "winner": "AWAY", "home": side(1, 80), "away": side(7, 101.25)},
            {"matchupPeriodId": 2, "winner": "HOME", "home": side(2, "bad"), "away": side(6, 90)},
            {"matchupPeriodId": 2, "winner": "UNDECIDED", "home": side(8, 90), "away": side(10, 91)},
            {"matchupPeriodId": 3, "winner": "HOME", "home": side(11, 110), "away": side(12, 100)},
        ]}
        self.assertEqual(history(data), [
            {"week": 1, "homeId": 5, "awayId": 9, "scores": [120.5, 99]},
            {"week": 2, "homeId": 1, "awayId": 7, "scores": [80, 101.25]},
        ])

    def test_week_projection_uses_stated_total_else_starters_only(self):
        from scripts.sync_espn import week_projections
        roster = [starter(0, (1, 4, 20.5), (0, 4, 30)), starter(2, (1, 4, 15.25), (1, 3, 99)),
                  starter(20, (1, 4, 50)), starter(21, (1, 4, 40))]
        data = {"schedule": [
            {"matchupPeriodId": 4, "home": side(5, projected=118.4), "away": side(9, roster=roster)},
            {"matchupPeriodId": 4, "home": side(1, roster=[starter(20, (1, 4, 12))]), "away": side(7, projected=0)},
            {"matchupPeriodId": 5, "home": side(2, projected=130), "away": side(6, projected=125)},
        ]}
        # Bench and IR, actual points (source 0) and other weeks never count; zero totals mean "unknown".
        self.assertEqual(week_projections(data, 4), {5: 118.4, 9: 35.75})

    def test_projections_fold_into_history_and_failures_stay_empty(self):
        base = {"season": 2026, "currentWeek": 3, "games": [], "history": [
            {"week": 1, "homeId": 5, "awayId": 9, "scores": [120.5, 99]},
            {"week": 2, "homeId": 1, "awayId": 7, "scores": [80, 101.25]}]}

        def fetch_week(week):
            if week == 2:
                raise RuntimeError("fixture outage")
            return {"schedule": [{"matchupPeriodId": 1, "home": side(5, projected=110), "away": side(9, projected=104.5)}]}

        with patch.multiple(server, latest=base, projections={}, projection_tries={}, cached=None,
                            fetch_week=fetch_week):
            server.publish()
            server.fill_projections()
            import json
            feed = json.loads(server.cached)
            self.assertEqual([row["projected"] for row in feed["history"]], [[110, 104.5], [None, None]])
            self.assertEqual(feed["season"], 2026)
            self.assertNotIn("projected", base["history"][0])


def bracket(week, home, away, winner="UNDECIDED", tier="WINNERS_BRACKET"):
    game = {"matchupPeriodId": week, "playoffTierType": tier, "winner": winner, "home": side(home, 100.5)}
    if away is not None:
        game["away"] = side(away, 90.25)
    return game


def rostered(team, *players):
    return {"id": team, "owners": ["private-owner-id"], "roster": {"entries": [
        {"lineupSlotId": slot, "playerPoolEntry": {"player": {
            "fullName": name, "defaultPositionId": 3, "proTeamId": 4, "injuryStatus": "QUESTIONABLE", "stats": [
                {"statSourceId": 1, "statSplitTypeId": 1, "scoringPeriodId": 17, "appliedTotal": 14.256},
                {"statSourceId": 1, "statSplitTypeId": 1, "scoringPeriodId": 16, "appliedTotal": 99},
                {"statSourceId": 0, "statSplitTypeId": 0, "seasonId": 2026, "appliedAverage": 12.5}]}}}
        for slot, name in players]}}


class PlayoffTests(TestCase):
    def games(self, *schedule, current=16):
        from scripts.sync_espn import playoff_games
        return playoff_games({"status": {"currentMatchupPeriod": current}, "schedule": list(schedule)})

    def test_bracket_skips_byes_and_consolation(self):
        games = self.games(bracket(14, 5, 9, "HOME"), bracket(15, 12, None, "HOME"), bracket(15, 9, 11, "HOME"),
                           bracket(16, 12, 2), bracket(16, 6, 1, tier="LOSERS_CONSOLATION_LADDER"))
        self.assertEqual([(g["week"], g["homeId"], g["awayId"], g["winnerId"]) for g in games],
                         [(15, 9, 11, 9), (16, 12, 2, None)])
        self.assertEqual(games[1]["scores"], [100.5, 90.25])

    def test_finalists_need_a_final_or_two_semifinal_winners(self):
        from scripts.sync_espn import finalists
        semis = [bracket(16, 12, 2, "AWAY"), bracket(16, 5, 9)]
        self.assertEqual(finalists(self.games(*semis)), [])
        semis[1]["winner"] = "HOME"
        self.assertEqual(finalists(self.games(*semis)), [2, 5])
        self.assertEqual(finalists(self.games(*semis, bracket(17, 5, 2), current=17)), [2, 5])

    def test_safe_leader_counts_as_a_finalist_before_espn_marks_it(self):
        from scripts.sync_espn import finalists
        def semi(home, away, scores, projected):
            return {"week": 16, "homeId": home, "awayId": away, "winnerId": None, "scores": scores, "projected": projected}
        safe = semi(5, 9, [91.24, 118.18], [91.24, 118.18])
        self.assertEqual(finalists([safe, semi(12, 2, [104.34, 141.6], [111.39, 141.6])]), [2, 9])
        self.assertEqual(finalists([safe, semi(12, 2, [104.34, 141.6], [120.0, 141.6])]), [])
        self.assertEqual(finalists([safe, semi(12, 2, [None, None], [None, None])]), [])
        self.assertEqual(finalists([safe, semi(12, 2, [120.0, 141.6], [111.72, 141.6])]), [])

    def test_only_finalist_names_are_published(self):
        from scripts.sync_espn import lineups
        found = lineups({"teams": [rostered(2, (4, "Finalist One")), rostered(5, (20, "Finalist Two")),
                                   rostered(9, (4, "Private Player"))]}, 17)
        self.assertEqual(found[2], [{"slot": "WR", "name": "Finalist One", "position": "WR", "nfl": "CIN",
                                     "injury": "QUESTIONABLE", "projected": 14.26, "average": 12.5}])
        semis = [bracket(16, 12, 2, "AWAY"), bracket(16, 5, 9)]
        for decided in (False, True):
            if decided:
                semis[1]["winner"] = "HOME"
            base = {"currentWeek": 16, "games": [], "history": [], "playoffs": self.games(*semis)}
            with patch.multiple(server, latest=base, rosters=found, projections={}, cached=None):
                server.publish()
                feed = server.cached.decode()
            self.assertEqual("Finalist One" in feed and "Finalist Two" in feed, decided)
            self.assertNotIn("Private Player", feed)
            self.assertNotIn("private-owner-id", feed)
            self.assertIn('"check":{"teams":3,"players":3,"projected":3}', feed)

    def test_roster_failure_leaves_the_feed_alone(self):
        def broken(week):
            raise RuntimeError("fixture outage")
        base = {"currentWeek": 16, "games": [], "history": [], "playoffs": []}
        with patch.multiple(server, latest=base, rosters={}, rosters_tried=float("-inf"), cached=None, fetch_rosters=broken,
                            pickups={}, fetch_available=lambda slot, week: broken(week),
                            nfl={}, fetch_schedule=broken, fetch_ratings=broken, fetch_forecast=broken):
            server.publish()
            before = server.cached
            server.fill_rosters()
            self.assertEqual(server.cached, before)
            self.assertNotIn(b'"final"', before)

    def test_available_lists_only_unowned_projected_players(self):
        from scripts.sync_espn import available
        def entry(name, status, points):
            return {"status": status, "onTeamId": 4, "player": {"fullName": name, "defaultPositionId": 5, "proTeamId": 6,
                    "ownership": {"percentOwned": 41.5}, "stats": [
                        {"statSourceId": 1, "statSplitTypeId": 1, "scoringPeriodId": 17, "appliedTotal": points},
                        {"statSourceId": 0, "statSplitTypeId": 1, "seasonId": 2026, "scoringPeriodId": 16, "appliedTotal": 7},
                        {"statSourceId": 0, "statSplitTypeId": 1, "seasonId": 2025, "scoringPeriodId": 15, "appliedTotal": 30}]}}
        rows = available({"players": [entry("Low", "FREEAGENT", 5), entry("Owned", "ONTEAM", 20), entry("High", "WAIVERS", 9),
                                      entry("Idle", "FREEAGENT", 0)]}, 17)
        self.assertEqual([row["name"] for row in rows], ["High", "Low"])
        self.assertEqual(rows[0], {"name": "High", "position": "K", "nfl": "DAL", "injury": None, "projected": 9,
                                   "average": None, "status": "WAIVERS", "owned": 41.5, "recent": [[16, 7]]})

    def test_matchup_ranks_put_the_most_points_allowed_first(self):
        from scripts.sync_espn import NFL_TEAMS, matchup_ranks
        allowed = {str(team): {"average": 10 + team / 10, "rank": 99} for team in NFL_TEAMS}
        ranks = matchup_ranks({"positionAgainstOpponent": {"positionalRatings": {
            "1": {"ratingsByOpponent": allowed}, "2": {"ratingsByOpponent": {"1": {"average": 5}}}}}})
        self.assertEqual(list(ranks), ["QB"])  # an incomplete position is left out, not half ranked
        self.assertEqual((ranks["QB"]["HOU"], ranks["QB"]["ATL"]), (1, 32))

    def test_schedule_gives_both_teams_their_opponent(self):
        from scripts.sync_espn import nfl_schedule
        def event(home, away, date="2027-01-03T18:00Z"):
            return {"date": date, "competitions": [{"competitors": [
                {"homeAway": "home", "team": {"abbreviation": home}}, {"homeAway": "away", "team": {"abbreviation": away}}]}]}
        self.assertEqual(nfl_schedule({"events": [event("CHI", "DET"), event("CHI", "???"), event("KC", "LAC", "TBD")]}), {
            "CHI": {"opponent": "DET", "home": True, "kickoff": "2027-01-03T18:00:00Z"},
            "DET": {"opponent": "CHI", "home": False, "kickoff": "2027-01-03T18:00:00Z"}})

    def test_lineups_publish_even_when_every_other_source_fails(self):
        def broken(*args):
            raise RuntimeError("fixture outage")
        final = bracket(17, 2, 5)
        base = {"currentWeek": 17, "games": [], "history": [], "playoffs": self.games(final, current=17)}
        roster = {"teams": [rostered(2, (4, "Finalist One")), rostered(5, (4, "Finalist Two"))]}
        with patch.multiple(server, latest=base, rosters={}, rosters_tried=float("-inf"), cached=None, pickups={}, nfl={},
                            fetch_rosters=lambda week: roster, fetch_available=broken, fetch_schedule=broken, fetch_ratings=broken, fetch_forecast=broken):
            server.fill_rosters()
            feed = json.loads(server.cached)
        self.assertEqual(sorted(feed["final"]["lineups"]), ["2", "5"])
        self.assertNotIn("available", feed)
        self.assertNotIn("nfl", feed)

    def test_weather_covers_only_the_game_hours(self):
        from scripts.sync_espn import stadium_weather
        def layer(*rows):
            return {"values": [{"validTime": f"2027-01-0{when}:00:00+00:00/{length}", "value": value} for when, length, value in rows]}
        forecast = {"properties": {
            "temperature": layer(("3T20", "PT1H", 40), ("3T21", "PT2H", 5), ("3T23", "PT1H", 2), ("4T00", "P1D", 40)),
            "windSpeed": layer(("3T18", "PT4H", 16), ("3T22", "PT6H", 24)),
            "windGust": layer(("3T20", "PT1H", 99), ("3T21", "PT5H", 32)),
            "probabilityOfPrecipitation": layer(("3T12", "PT10H", 20), ("3T22", "PT6H", None)),
            "snowfallAmount": layer(("3T12", "PT6H", 3), ("3T18", "PT6H", 0))}}
        self.assertEqual(stadium_weather("CHI", "2027-01-03T21:25:00Z", forecast),
                         {"temp": 39, "wind": 13, "gust": 20, "rain": 20, "snow": False})
        self.assertIsNone(stadium_weather("CHI", "2027-01-09T21:25:00Z", forecast))  # not forecast that far ahead
        self.assertIsNone(stadium_weather("CHI", "2027-01-03T21:25:00Z", {}))
        self.assertEqual(stadium_weather("ARI", "2027-01-03T21:05:00Z"), {"roof": True})

    def test_one_failed_forecast_keeps_the_previous_one(self):
        def fetch(team):
            if team == "CHI":
                raise OSError("fixture outage")
            return {}
        schedule = {team: {"opponent": "KC", "home": True, "kickoff": "2027-01-03T21:25:00Z"} for team in ("CHI", "ARI", "GB")}
        before = {"weather": {"CHI": {"temp": 46, "wind": 12}}}
        with patch.multiple(server, nfl=before, fetch_forecast=fetch):
            self.assertEqual(server.load_weather(schedule), {"CHI": {"temp": 46, "wind": 12}, "ARI": {"roof": True}})
