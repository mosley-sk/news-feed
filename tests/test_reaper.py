"""Run with python -m unittest discover -s tests."""
import unittest
from scripts.collect import entry_date, reaper_releases


class ReleaseLogTest(unittest.TestCase):
    def test_version_links_and_note_boundaries(self):
        log = (b"v7.86 - November 13 2026\r\n  + First\r\n"
               b"v7.85 - November 5, 2026\n  + Second\n"
               b"v7.84 - October 28 2026\n  + Third\n")
        rows = reaper_releases(log, "https://example.org/log", 2)
        self.assertEqual([row["summary"] for row in rows], ["+ First", "+ Second"])
        self.assertEqual(rows[0]["link"], "https://example.org/log#v7.86")
        self.assertEqual(entry_date(rows[1]), "2026-11-05T00:00:00+00:00")

    def test_unrecognized_body(self):
        self.assertEqual(reaper_releases(b"<html>Unavailable</html>", "https://example.org", 3), [])
