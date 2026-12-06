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
