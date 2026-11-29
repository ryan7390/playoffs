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
