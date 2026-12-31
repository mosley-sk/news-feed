import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
from scripts import collect

NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
FEED = dict(id="test", name="Test", section="japan", kind="news",
            url="https://example.com/feed", max=1)

def item(date, suffix):
    return f"<item><title>{suffix}</title><link>https://example.com/{suffix}</link><pubDate>{date}</pubDate></item>"

def xml(*items):
    return ("<rss version='2.0'><channel><title>Test</title>" + "".join(items) + "</channel></rss>").encode()

class Response:
    def __init__(self, content, status=200):
        self.content = content
        self.status_code = status

class FreshnessTest(unittest.TestCase):
    def fetch(self, content, feed=FEED, status=200):
        with patch.object(collect, "NOW", NOW), patch.object(collect.requests, "get", return_value=Response(content, status)):
            return collect.fetch(feed)

    def test_unsorted_newest_beyond_cap(self):
        s, rows = self.fetch(xml(item("Fri, 31 Jul 2026 12:00:00 GMT", "old"),
                                 item("Thu, 24 Dec 2026 12:00:00 GMT", "new")))
        self.assertEqual(len(rows), 1)
        self.assertEqual(s["newestItemDate"], "2026-12-24T12:00:00+00:00")
        self.assertEqual(s["newestItemAgeDays"], 1)
        self.assertEqual(s["freshness"], "fresh")
        self.assertFalse(s["stale"])

    def test_http_ok_but_stale_and_override(self):
        body = xml(item("Fri, 18 Dec 2026 11:59:59 GMT", "old"))
        s, _ = self.fetch(body)
        self.assertTrue(s["ok"])
        self.assertTrue(s["stale"])
        s, _ = self.fetch(body, dict(FEED, stale_after_days=30))
        self.assertFalse(s["stale"])
        self.assertEqual(s["staleAfterDays"], 30)

    def test_unknown_no_date_future_and_invalid_date(self):
        for d in ("", "nonsense", "Thu, 31 Dec 2026 12:00:00 GMT"):
            with self.subTest(d=d):
                s, _ = self.fetch(xml(item(d, "bad")))
                self.assertTrue(s["ok"])
                self.assertEqual(s["freshness"], "unknown")
                self.assertIsNone(s["stale"])
                self.assertIsNone(s["newestItemDate"])

    def test_http_failure_unavailable(self):
        s, _ = self.fetch(b"", status=403)
        self.assertFalse(s["ok"])
        self.assertEqual(s["freshness"], "unavailable")
        self.assertIsNone(s["stale"])

    def test_atom_updated_fallback(self):
        data = b'<feed xmlns="http://www.w3.org/2005/Atom"><title>Test</title><entry><title>Update</title><link href="https://example.com/1"/><updated>2026-12-24T21:00:00+09:00</updated></entry></feed>'
        s, _ = self.fetch(data)
        self.assertEqual(s["newestItemDate"], "2026-12-24T12:00:00+00:00")
        self.assertFalse(s["stale"])

    def test_core_reages_without_fabricating_check_time(self):
        s = dict(ok=True, checkedAt="2026-12-18T12:00:00+00:00", newestItemDate="2026-12-18T12:00:00+00:00")
        self.assertFalse(collect.apply_freshness(s, FEED, NOW)["stale"])
        aged = collect.apply_freshness(s, FEED, NOW + timedelta(hours=1))
        self.assertTrue(aged["stale"])
        self.assertEqual(aged["checkedAt"], s["checkedAt"])
        self.assertIsNone(collect.apply_freshness({"ok": True}, FEED, NOW)["stale"])

    def test_invalid_limits(self):
        for value in [0, -1, False, "7", float("inf"), None]:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    collect.stale_limit(dict(FEED, stale_after_days=value))

    def test_core_does_not_reuse_changed_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "feeds.yaml").write_text("feeds:\n  - {id: slow, name: Slow, section: health, kind: official, url: 'https://new.example/feed'}\n")
            (root / "data/status.json").write_text(json.dumps(dict(updated="2026-12-25T00:00:00+00:00", results=[dict(id="slow", url="https://old.example/feed", ok=True, newestItemDate="2026-12-24T12:00:00+00:00")])))
            with patch.object(collect, "ROOT", root), patch.object(collect, "NOW", NOW), patch("sys.argv", ["collect.py", "--core"]):
                self.assertEqual(collect.main(), 0)
            status = json.loads((root / "data/status.json").read_text())
            s = status["results"][0]
            self.assertFalse(s["ok"])
            self.assertIsNone(s["newestItemDate"])
            self.assertIsNone(s["checkedAt"])
            self.assertEqual(s["url"], "https://new.example/feed")


    def test_studio_core_routing_and_preserved_specialist_freshness(self):
        from scripts.focus import is_core, PROMOTED_SECTIONS
        for section in PROMOTED_SECTIONS:
            self.assertIn(section, collect.SECTIONS)
            self.assertNotIn(section, collect.ARCHIVE_ONLY)
            self.assertEqual(collect.stale_limit(dict(FEED, section=section)), 60)
        self.assertTrue(is_core(dict(FEED, section="security")))
        self.assertTrue(is_core(dict(FEED, id="reaper-stable", section="reaper")))
        self.assertFalse(is_core(dict(FEED, section="world")))
        self.assertFalse(is_core(dict(FEED, section="security", core=False)))

    def test_version_title_prefix(self):
        s, rows = self.fetch(xml(item("Thu, 24 Dec 2026 12:00:00 GMT", "v2.1")),
                             dict(FEED, name="Example Synth", title_prefix=True))
        self.assertTrue(s["ok"])
        self.assertEqual(rows[0]["title"], "Example Synth: v2.1")
        self.assertEqual(rows[0]["releaseChannel"], "release")
        _, rows = self.fetch(xml(item("Thu, 24 Dec 2026 12:00:00 GMT", "Nightly")),
                             dict(FEED, name="Example Synth", title_prefix=True))
        self.assertEqual(rows[0]["releaseChannel"], "rolling")
