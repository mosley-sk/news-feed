#!/usr/bin/env python3
"""Turn the last 24 hours of collected items into a short, ranked candidates list.

Writes data/YYYY/MM/DD/candidates.md (Tokyo date). No AI: it groups the same story reported
by several outlets, scores each story, and keeps the top few per section.

Scoring, in short:
  - The more independent outlets carry the same story, the higher it scores.
  - Research items (journal, preprint, lab) score by source type: journals above lab
    releases above preprints, plus a bonus when news outlets also cover them.
  - Keyword boosts and mutes from the INTERESTS_YAML secret (or a local interests.yaml).
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from focus import FOCUS_SECTIONS

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))
NOW = datetime.now(timezone.utc)
HOURS = 24
PUBLICATION_HOURS = 72
SUMMARY_LONG = 400   # summary length for the top stories in each section
SUMMARY_SHORT = 160  # for the rest
LONG_PER_SECTION = 5
SIM = 0.3            # token overlap needed to treat two items as the same story

QUOTA = {"reaper": 12, "proaudio": 14, "music": 12, "audio": 8, "tech": 12,
         "computing": 8, "security": 10, "privacy": 8, "rights": 8,
         "opensource": 8, "infrastructure": 8, "development": 6,
         "world": 3, "japan": 3, "markets": 2, "science": 2, "physics": 1,
         "materials": 1, "biology": 1, "health": 1, "energy": 1, "space": 1,
         "culture": 1, "film": 1, "other": 1}
NEWS_KINDS = {"news", "official", "blog"}
RESEARCH_BASE = {"journal": 2.5, "institute": 2.0, "preprint": 1.5}
STOP = set("""a an the and or but of to in on at for from by with as is are was were be been being
this that these those it its into over after before about than then new says said say will would
can could may might more most how why what when who which where amid via vs not no up out just
first year years week day days time report reports study finds""".split())


def instant(value, *, allow_naive=False):
    """Normalize ISO dates; publication date-only values use midnight UTC."""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc) if allow_naive else None
        return dt.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def candidate_eligible(item, now):
    """Keep the rolling discovery window and reject old newly ingested articles."""
    if item.get("feed") == "moj-exams":
        return False
    observed = instant(item.get("firstSeen"))
    if observed is None or not now - timedelta(hours=HOURS) <= observed <= now:
        return False
    published = instant(item.get("published"), allow_naive=True) or observed
    return published >= now - timedelta(hours=PUBLICATION_HOURS)


def discovery_eligible(item, now):
    """An explicitly older, newly observed specialist item: never label it fresh news."""
    if item.get("section") not in FOCUS_SECTIONS or item.get("releaseChannel") == "rolling":
        return False
    observed = instant(item.get("firstSeen"))
    published = instant(item.get("published"), allow_naive=True)
    return bool(observed and published and now - timedelta(hours=HOURS) <= observed <= now
                and now - timedelta(days=180) <= published < now - timedelta(hours=PUBLICATION_HOURS))


def official_bonus(item):
    """Routine Ministry/ISA notices retain official provenance but no automatic bonus."""
    feed = item.get("feed") or ""
    return (item.get("kind") == "official"
            and item.get("releaseChannel") != "rolling"
            and feed != "isa-gn" and not feed.startswith("moj-"))


def diverse_candidates(rows, quota, source_key, per_source=3):
    """Select the highest-ranked eligible rows, capped per lead source."""
    selected, counts = [], Counter()
    for row in rows:
        if len(selected) >= quota:
            break
        source = source_key(row)
        if counts[source] >= per_source:
            continue
        selected.append(row)
        counts[source] += 1
    return selected


def day_dir(d):
    return ROOT / "data" / f"{d:%Y}" / f"{d:%m}" / f"{d:%d}"


def read_jsonl(path):
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return rows


def tokens(item):
    title = item["title"]
    if item.get("lang") == "ja":
        s = re.sub(r"[\s\W_]+", "", title)
        return {s[i:i + 2] for i in range(len(s) - 1)}
    words = re.findall(r"[a-z0-9][a-z0-9'\-]+", title.lower())
    tk = {w for w in words if w not in STOP and len(w) > 2}
    # Add proper names from the start of the summary (people, places, organisations),
    # which stay the same when outlets word their headlines differently.
    head = " ".join((item.get("summary") or "").split()[:40])
    names = re.findall(r"\b[A-Z][a-zA-Z\-]{2,}\b", head)
    tk |= {n.lower() for n in names if n.lower() not in STOP}
    return tk


def compile_boosts(cfg):
    out = []
    for group in cfg.get("boost", []):
        pats = []
        for term in group["terms"]:
            t = re.escape(term)
            # Whole-word match for latin terms; plain substring for Japanese.
            pats.append(t if re.search(r"[^\x00-\x7f]", term) else rf"(?<![A-Za-z0-9]){t}(?![A-Za-z0-9])")
        out.append((group["weight"], re.compile("|".join(pats), re.I)))
    return out


def main() -> int:
    # Keyword list: from the INTERESTS_YAML repo secret (kept out of the public repo),
    # else a local interests.yaml (git-ignored), else no boosts or mutes.
    raw = os.environ.get("INTERESTS_YAML", "").strip()
    local = ROOT / "interests.yaml"
    if not raw and local.exists():
        raw = local.read_text(encoding="utf-8")
    cfg = (yaml.safe_load(raw) if raw else None) or {}
    print("interests:", "secret" if os.environ.get("INTERESTS_YAML", "").strip()
          else ("local file" if local.exists() else "none (no keyword boosts)"))
    boosts = compile_boosts(cfg)
    mutes = [m.lower() for m in cfg.get("mute", [])]

    today = NOW.astimezone(JST).date()
    items = [it for d in (today, today - timedelta(days=1))
             for it in read_jsonl(day_dir(d) / "items.jsonl")
             if it.get("section") in QUOTA and candidate_eligible(it, NOW)]
    total = len(items)
    items = [it for it in items if not any(m in it["title"].lower() for m in mutes)]

    # Group the same story: greedy clustering on title-token overlap, using an inverted index.
    clusters, index = [], defaultdict(set)
    for it in items:
        tk = tokens(it)
        best, best_sim = None, 0.0
        if len(tk) >= 3:
            counts = Counter(c for t in tk for c in index[t])
            for cid, shared in counts.most_common(15):
                if shared < 3:
                    break
                ctk = clusters[cid]["tokens"]
                sim = shared / len(tk | ctk)
                if sim > best_sim:
                    best, best_sim = cid, sim
        if best is not None and best_sim >= SIM:
            clusters[best]["items"].append(it)
        else:
            cid = len(clusters)
            clusters.append({"tokens": tk, "items": [it]})
            for t in tk:
                index[t].add(cid)

    scored = []
    for c in clusters:
        its = c["items"]
        kinds = {it["kind"] for it in its}
        sources = list(dict.fromkeys(it["source"] for it in its))
        news_sources = {it["source"] for it in its if it["kind"] in NEWS_KINDS}
        research = [it for it in its if it["kind"] in RESEARCH_BASE]
        under_radar = bool(research) and not news_sources
        if under_radar:
            score = max(RESEARCH_BASE[it["kind"]] for it in research)
        else:
            focused = any(it["section"] in FOCUS_SECTIONS for it in its)
            breadth = min(1.0, 0.5 * max(0, len(news_sources) - 1)) if focused else 1.5 * (len(news_sources) - 1)
            primary = (2.0 if focused else 1.0) if any(official_bonus(it) for it in its) else 0.0
            score = 1.0 + breadth + primary
            if research:
                score += 1.0  # a story with a paper behind it
        text = " ".join(it["title"] + " " + (it.get("summary") or "") for it in its)
        score += min(6, sum(w for w, rx in boosts if rx.search(text)))
        # Lead item: prefer the primary source (journal/official/institute), else the longest summary.
        rank = {"journal": 0, "official": 1, "institute": 2, "preprint": 3, "news": 4, "blog": 5}
        lead = sorted(its, key=lambda it: (rank.get(it["kind"], 9), -len(it.get("summary") or "")))[0]
        section = Counter(it["section"] for it in its).most_common(1)[0][0]
        scored.append({"score": score, "section": section, "lead": lead, "sources": sources,
                       "kinds": sorted(kinds), "underRadar": under_radar,
                       "alt": [it["link"] for it in its if it["link"] != lead["link"]][:2]})

    by_section = defaultdict(list)
    for s in scored:
        by_section[s["section"]].append(s)

    out = [f"# Candidates — {today:%Y-%m-%d} (Tokyo) — last {HOURS}h",
           f"# {total} eligible items, {len(items)} after mutes, {len(clusters)} distinct stories; "
           f"top stories per section below.",
           "# Line: score | kinds | n sources: names | published | title | link",
           "# '>' lines are the feed's own summary, trimmed (longer for each section's top 5); 'also:' are other outlets' links.",
           "# Full summaries (up to 600 chars) are in the same folder's items.jsonl: grep it for the link.", ""]
    kept = 0
    for section, quota in QUOTA.items():
        rows = diverse_candidates(sorted(by_section.get(section, []), key=lambda s: -s["score"]),
                                  quota, lambda s: s["lead"]["source"])
        if not rows:
            continue
        out.append(f"## {section} ({len(by_section[section])} stories)")
        for pos, s in enumerate(rows):
            ld = s["lead"]
            limit = SUMMARY_LONG if pos < LONG_PER_SECTION else SUMMARY_SHORT
            pub = (ld.get("published") or "")[:10]
            names = "; ".join(s["sources"][:4]) + (f" +{len(s['sources']) - 4}" if len(s["sources"]) > 4 else "")
            out.append(f"- {s['score']:.1f} | {','.join(s['kinds'])} | {len(s['sources'])} sources: {names}"
                       f" | {pub} | {ld['title']} | {ld['link']}")
            summ = (ld.get("summary") or "").strip()
            if summ:
                summ = summ if len(summ) <= limit else summ[:limit].rsplit(" ", 1)[0] + "…"
                out.append(f"  > {summ}")
            if s["alt"]:
                out.append(f"  also: {' '.join(s['alt'])}")
            kept += 1
        out.append("")

    folder = day_dir(today)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "candidates.md").write_text("\n".join(out), encoding="utf-8")
    print(f"candidates: {kept} stories from {len(clusters)} ({total} items) -> {folder / 'candidates.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
