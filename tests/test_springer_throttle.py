import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from unittest.mock import Mock, call, patch
from scripts import collect


class SpringerThrottleTest(unittest.TestCase):
    def test_retry_once_and_cooldown(self):
        for url in ("https://www.nature.com/nature.rss", "https://link.springer.com/search.rss"):
            for final in (200, 503):
                with self.subTest(url=url, final=final), patch.object(collect.requests, "get", side_effect=[Mock(status_code=503), Mock(status_code=final)]) as get, patch.object(collect.time, "sleep") as sleep:
                    self.assertEqual(collect.request_feed(url).status_code, final)
                    self.assertEqual(get.call_count, 2)
                    self.assertEqual(sleep.call_args_list, [call(collect.SPRINGER_NATURE_RETRY_DELAY), call(collect.SPRINGER_NATURE_DELAY)])

    def test_other_status_and_unrelated_hosts(self):
        for url, delays in (("https://nature.com/feed", [call(collect.SPRINGER_NATURE_DELAY)]),
                            ("https://nature.com.example/feed", []),
                            ("https://example.com/nature.com", [])):
            with self.subTest(url=url), patch.object(collect.requests, "get", return_value=Mock(status_code=429)) as get, patch.object(collect.time, "sleep") as sleep:
                self.assertEqual(collect.request_feed(url).status_code, 429)
                get.assert_called_once()
                self.assertEqual(sleep.call_args_list, delays)
        with patch.object(collect.requests, "get", return_value=Mock(status_code=503)) as get, patch.object(collect.time, "sleep") as sleep:
            self.assertEqual(collect.request_feed("https://example.com/feed").status_code, 503)
            get.assert_called_once()
            sleep.assert_not_called()

    def test_domains_share_lock_and_release_on_error(self):
        lock = Lock()
        calls = []
        def get(url, **kwargs):
            self.assertTrue(lock.locked())
            calls.append(url)
            return Mock(status_code=200)
        def delay(seconds):
            self.assertTrue(lock.locked())
        with patch.object(collect, "SPRINGER_NATURE_LOCK", lock), patch.object(collect.requests, "get", side_effect=get), patch.object(collect.time, "sleep", side_effect=delay):
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(collect.request_feed, ["https://www.nature.com/feed", "https://link.springer.com/feed"] * 2))
            self.assertEqual(len(results), 4)
            self.assertEqual(len(calls), 4)
            self.assertFalse(lock.locked())
        with patch.object(collect, "SPRINGER_NATURE_LOCK", lock), patch.object(collect.requests, "get", side_effect=OSError("network")), patch.object(collect.time, "sleep") as sleep:
            with self.assertRaises(OSError):
                collect.request_feed("https://nature.com/feed")
            sleep.assert_called_once_with(collect.SPRINGER_NATURE_DELAY)
            self.assertFalse(lock.locked())
