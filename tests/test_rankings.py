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
        with patch.dict(editorial.QUOTAS, {"japan": 8}):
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
        with tempfile.TemporaryDirectory() as tmp, patch.object(rank, "ROOT", Path(tmp)), patch.object(rank, "NOW", NOW), patch.dict(os.environ, {"INTERESTS_YAML": ""}), patch.dict(rank.QUOTA, {"japan": 8}):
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


    def test_diversity_fills_from_below_cutoff_and_preserves_cap(self):
        rows = [{"source": "a", "id": i} for i in range(6)] + [
            {"source": "b", "id": 6}, {"source": "c", "id": 7}]
        selected = rank.diverse_candidates(rows, 5, lambda r: r["source"])
        self.assertEqual([r["id"] for r in selected], [0, 1, 2, 6, 7])
        self.assertEqual(len(rank.diverse_candidates(rows[:6], 5, lambda r: r["source"])), 3)

    def diverse_fixtures(self):
        rows = [article(f"dominant{i}", feed="dominant", kind="official") for i in range(6)]
        rows += [article(f"other{i}", feed=f"other{i}") for i in range(4)]
        rows += [dict(article(f"world{i}", feed="dominant", kind="official"), section="world") for i in range(5)]
        return rows

    def test_editorial_diversity_in_both_windows_and_each_section(self):
        with patch.dict(editorial.QUOTAS, {"japan": 5, "world": 5}):
            sections = editorial.build(self.diverse_fixtures(), NOW, NOW.isoformat())["sections"]
        self.assertEqual(sections["japan"]["total"], 10)
        self.assertEqual(sections["japan"]["recentTotal"], 10)
        for window in ("candidates", "recent"):
            self.assertEqual(len(sections["japan"][window]), 5)
            self.assertEqual(sum(r["source"] == "dominant" for r in sections["japan"][window]), 3)
            self.assertEqual(len(sections["world"][window]), 3)

    def test_rank_main_caps_lead_sources_and_backfills(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(rank, "ROOT", Path(tmp)), patch.object(rank, "NOW", NOW), patch.dict(rank.QUOTA, {"japan": 5, "world": 5}), patch.dict(os.environ, {"INTERESTS_YAML": ""}):
            folder = rank.day_dir(NOW.astimezone(rank.JST).date())
            folder.mkdir(parents=True)
            (folder / "items.jsonl").write_text("\n".join(json.dumps(a) for a in self.diverse_fixtures()) + "\n", encoding="utf-8")
            self.assertEqual(rank.main(), 0)
            lines = (folder / "candidates.md").read_text(encoding="utf-8").splitlines()
            titles = [line.split(" | ")[-2] for line in lines if line.startswith("- ")]
            self.assertEqual(len(titles), 8)
            self.assertEqual(sum(title.startswith("dominant") for title in titles), 3)
            self.assertEqual(sum(title.startswith("other") for title in titles), 2)
            self.assertEqual(sum(title.startswith("world") for title in titles), 3)


    def test_promoted_specialist_sections_and_older_discovery(self):
        from focus import PROMOTED_SECTIONS
        rows = [dict(article(section, kind="official"), section=section) for section in PROMOTED_SECTIONS]
        rows += [dict(article("old-audio", published="2026-11-20"), section="proaudio"),
                 dict(article("ancient-audio", published="2025-01-01"), section="proaudio"),
                 dict(article("old-world", published="2026-11-20"), section="world")]
        doc = editorial.build(rows, NOW, NOW.isoformat())
        for section in PROMOTED_SECTIONS:
            self.assertEqual(doc["sections"][section]["candidates"][0]["id"], section)
            self.assertIn(section, rank.QUOTA)
        self.assertEqual([it["id"] for it in doc["discoveries"]["proaudio"]], ["old-audio"])
        self.assertNotIn("world", doc["discoveries"])
        self.assertEqual(doc["sections"]["proaudio"]["total"], 1)

    def test_single_primary_release_outranks_many_editorial_reposts(self):
        primary = dict(article("release", kind="official", title="Synth Alpha version 2 release"), section="proaudio")
        coverage = [dict(article(f"copy{i}", feed=f"copy{i}", title="Audio Beta synth demonstration"), section="proaudio") for i in range(10)]
        rows = editorial.build([primary, *coverage], NOW, NOW.isoformat())["sections"]["proaudio"]["candidates"]
        self.assertEqual(rows[0]["id"], "release")
        self.assertEqual(len(rows), 2)


    def test_rolling_build_not_primary_bonus_or_older_discovery(self):
        rolling = dict(article("nightly", kind="official"), section="proaudio", releaseChannel="rolling")
        self.assertFalse(rank.official_bonus(rolling))
        self.assertFalse(rank.discovery_eligible(dict(rolling, published="2026-11-20"), NOW))
        row = editorial.build([rolling], NOW, NOW.isoformat())["sections"]["proaudio"]["candidates"][0]
        self.assertEqual(row["score"], 1)
        self.assertEqual(row["releaseChannel"], "rolling")
