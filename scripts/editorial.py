#!/usr/bin/env python3
"""Neutral, bounded News Brief discovery snapshot; no personal ranking configuration."""
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rank import tokens, read_jsonl, SIM

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))
QUOTAS = {"world": 18, "japan": 15, "markets": 12, "tech": 16, "music": 10,
          "audio": 6, "science": 5, "health": 3, "energy": 3, "space": 3,
          "culture": 3, "film": 2, "physics": 2, "materials": 2, "biology": 2, "other": 2}
PRIMARY = {"official", "journal", "institute"}
ORDER = {"official": 0, "journal": 1, "institute": 2, "news": 3, "preprint": 4, "blog": 5}


def instant(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (AttributeError, TypeError, ValueError):
        return None


def build(items, now, collection_updated):
    cutoff = now - timedelta(hours=24)
    valid = [it for it in items if instant(it.get("firstSeen")) is not None
             and cutoff <= instant(it["firstSeen"]) <= now
             and it.get("title") and str(it.get("link", "")).startswith(("https://", "http://"))
             and it.get("section") in QUOTAS and it.get("source") and it.get("kind")]
    valid.sort(key=lambda it: (instant(it["firstSeen"]), it["link"]))
    clusters, index = [], defaultdict(set)
    for it in valid:
        tk = tokens(it)
        best, similarity = None, 0.0
        if len(tk) >= 3:
            counts = Counter(c for t in tk for c in index[t])
            for cid, shared in sorted(counts.items(), key=lambda p: (-p[1], p[0]))[:15]:
                if shared < 3:
                    break
                score = shared / len(tk | clusters[cid]["tokens"])
                if score > similarity:
                    best, similarity = cid, score
        if best is not None and similarity >= SIM:
            clusters[best]["items"].append(it)
        else:
            cid = len(clusters)
            clusters.append({"tokens": tk, "items": [it]})
            for t in tk:
                index[t].add(cid)
    by_section = defaultdict(list)
    for c in clusters:
        rows = c["items"]
        sources = sorted({it["source"] for it in rows})
        kinds = sorted({it["kind"] for it in rows})
        lead = min(rows, key=lambda it: (ORDER.get(it["kind"], 9), -len(it.get("summary") or ""), it["link"]))
        # Coverage is a weak triage hint, not evidence of truth or importance.
        score = 1 + min(3, len(sources) - 1) + (2 if PRIMARY.intersection(kinds) else 0)
        section = lead["section"]
        first = min(instant(it["firstSeen"]) for it in rows)
        last = max(instant(it["firstSeen"]) for it in rows)
        by_section[section].append({"score": score, "id": lead.get("id"), "title": lead["title"],
            "url": lead["link"], "summary": (lead.get("summary") or "")[:240],
            "published": lead.get("published"), "firstSeen": first.isoformat(), "lastSeen": last.isoformat(),
            "source": lead["source"], "lang": lead.get("lang", "en"), "kinds": kinds, "sources": sources,
            "alternateUrls": list(dict.fromkeys(it["link"] for it in rows if it["link"] != lead["link"]))[:2]})
    sections = {}
    for section, quota in QUOTAS.items():
        rows = sorted(by_section[section], key=lambda it: (-it["score"], -instant(it["lastSeen"]).timestamp(), it["url"]))
        recent = [it for it in rows if instant(it["lastSeen"]) >= now - timedelta(hours=3)]
        sections[section] = {"total": len(rows), "recentTotal": len(recent),
                             "candidates": rows[:quota], "recent": recent[:quota]}
    return {"schemaVersion": 1, "generatedAt": now.isoformat(), "collectionUpdated": collection_updated,
            "neutral": True, "windowHours": 24, "recentHours": 3,
            "items": len(valid), "clusters": len(clusters), "sections": sections}


def main():
    now = datetime.now(timezone.utc)
    today = now.astimezone(JST).date()
    def folder(d):
        return ROOT / "data" / f"{d:%Y}" / f"{d:%m}" / f"{d:%d}"
    status = json.loads((ROOT / "data/status.json").read_text(encoding="utf-8"))
    items = [it for d in (today, today - timedelta(days=1)) for it in read_jsonl(folder(d) / "items.jsonl")]
    doc = build(items, now, status.get("updated"))
    folder(today).mkdir(parents=True, exist_ok=True)
    payload = json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n"
    for path in (folder(today) / "editorial-candidates.json", ROOT / "data/editorial-candidates.json"):
        path.write_text(payload, encoding="utf-8")
    print(f"Neutral editorial snapshot: {doc['items']} items; {doc['clusters']} clusters")


if __name__ == "__main__":
    main()
