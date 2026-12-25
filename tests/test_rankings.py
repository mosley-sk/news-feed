import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

# Match the direct-script imports used by both production ranking commands.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import editorial
import rank

NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)


def article(id, *, feed="example", kind="news", published=None, seen=None, title=None):
    return dict(id=id, feed=feed, kind=kind, section="japan", lang="en",
                title=title or id, source=feed, link="https://example.com/" + id,
                published=published, firstSeen=(seen or NOW - timedelta(hours=1)).isoformat())


class RankingTest(unittest.TestCase):
    def test_cutoff_and_fallback(self):
        self.assertTrue(rank.candidate_eligible(article("boundary", published=(NOW - timedelta(hours=72)).isoformat()), NOW))
        self.assertFalse(rank.candidate_eligible(article("old", published=(NOW - timedelta(hours=72, seconds=1)).isoformat()), NOW))
        self.assertFalse(rank.candidate_eligible(article("dateonly", published="2026-12-22"), NOW))
        self.assertTrue(rank.candidate_eligible(article("recentdate", published="2026-12-23"), NOW))
        self.assertTrue(rank.candidate_eligible(article("timezone", published="2026-12-22T21:00:00+09:00"), NOW))
        self.assertTrue(rank.candidate_eligible(article("missing"), NOW))
        self.assertTrue(rank.candidate_eligible(article("bad-date", published="invalid"), NOW))
        self.assertFalse(rank.candidate_eligible(article("old-observation", seen=NOW - timedelta(hours=25)), NOW))
        self.assertFalse(rank.candidate_eligible(article("future-observation", seen=NOW + timedelta(hours=1)), NOW))
        self.assertFalse(rank.candidate_eligible(article("exam", feed="moj-exams"), NOW))

    def fixtures(self):
        return [
            article("ancient", published="2026-08-08T00:00:00Z"),
            article("examination", feed="moj-exams", kind="official"),
            article("notice", feed="moj-info", kind="official"),
            article("policy", feed="moj-news", kind="official"),
            article("residency", feed="isa-gn", kind="official"),
            article("centralbank", feed="boj", kind="official"),
            article("undated"),
            article("recent", published="2026-12-24T00:00:00Z")
        ]

    def test_editorial_filters_and_primary_bonus(self):
        output = editorial.build(self.fixtures(), NOW, NOW.isoformat())
        self.assertEqual(output["items"], 6)
        rows = {r["id"]: r for r in output["sections"]["japan"]["candidates"]}
        self.assertNotIn("ancient", rows)
        self.assertNotIn("examination", rows)
        for id in ("notice", "policy", "residency"):
            self.assertEqual(rows[id]["score"], 1)
            self.assertEqual(rows[id]["kinds"], ["official"])
        self.assertEqual(rows["centralbank"]["score"], 3)
        self.assertIn("undated", rows)
        self.assertIn("recent", rows)

    def test_rank_filters_and_official_bonus(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(rank, "ROOT", Path(tmp)), patch.object(rank, "NOW", NOW), patch.dict(os.environ, {"INTERESTS_YAML": ""}):
            folder = rank.day_dir(NOW.astimezone(rank.JST).date())
            folder.mkdir(parents=True)
            archive = folder / "items.jsonl"
            payload = "\n".join(json.dumps(a) for a in self.fixtures()) + "\n"
            archive.write_text(payload, encoding="utf-8")
            self.assertEqual(rank.main(), 0)
            lines = (folder / "candidates.md").read_text(encoding="utf-8").splitlines()
            scores = {line.split(" | ")[-2]: float(line.split(" | ")[0][2:]) for line in lines if line.startswith("- ")}
            self.assertEqual(set(scores), {"notice", "policy", "residency", "centralbank", "undated", "recent"})
            for id in ("notice", "policy", "residency"):
                self.assertEqual(scores[id], 1.0)
            self.assertEqual(scores["centralbank"], 2.0)
            self.assertEqual(archive.read_text(encoding="utf-8"), payload)

    def test_eligible_official_in_mixed_cluster_still_gets_bonus(self):
        title = "Parliament approves residency procedure reform"
        a = article("a", feed="moj-news", kind="official", title=title)
        b = article("b", feed="independent", kind="news", title=title)
        c = article("c", feed="other-official", kind="official", title=title)
        rows = editorial.build([a, b], NOW, NOW.isoformat())["sections"]["japan"]["candidates"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["score"], 2)
        rows = editorial.build([a, b, c], NOW, NOW.isoformat())["sections"]["japan"]["candidates"]
        self.assertEqual(rows[0]["score"], 5)

