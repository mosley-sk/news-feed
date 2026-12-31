#!/usr/bin/env python3
"""Collect news and research feeds into small daily text files, and build the reading page.

Committed to the repo (the permanent, analysable record):
  data/YYYY/MM/DD/items.jsonl     every item first seen that day (Tokyo date), one JSON object per line
  data/YYYY/MM/DD/<section>.md    the same day's items as compact one-line text, one file per section
  data/status.json                whether each feed worked on the last run

Built for GitHub Pages only (not committed; rebuilt every run):
  <site>/index.html, <site>/data/latest.json (last WINDOW_DAYS days), <site>/data/status.json

Usage: python scripts/collect.py [--site _site]
"""
import argparse
import hashlib
import html
import json
import re
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode, urlsplit

import feedparser
import requests
import yaml

try:
    from .focus import PROMOTED_SECTIONS, is_core
except ImportError:  # direct script execution
    from focus import PROMOTED_SECTIONS, is_core

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))
WINDOW_DAYS = 5          # days shown on the reading page
DEDUP_DAYS = 30          # days of history checked for repeats
ARCHIVE_SUMMARY = 600    # characters of summary kept in the archive
PAGE_SUMMARY = 220       # characters of summary sent to the page
DEFAULT_MAX = 40         # items per feed per run unless the feed sets `max`
TIMEOUT = 30
SPRINGER_NATURE_DELAY = 2
SPRINGER_NATURE_RETRY_DELAY = 4
SPRINGER_NATURE_LOCK = Lock()
# Publication freshness is independent of successful HTTP/parse status.
FRESHNESS_DAYS = {"news": 7, "official": 30, "journal": 60, "preprint": 30,
                  "institute": 60, "blog": 60}
ARCHIVE_FRESHNESS_DAYS = 60
FUTURE_TOLERANCE = timedelta(days=1)
UA = "news-feed/1.0 (+https://github.com/mosley-sk/news-feed; personal RSS reader)"
SECTIONS = ["world", "japan", "markets", "tech", "science", "physics", "materials", "biology",
            "health", "energy", "space", "audio", "music", "culture", "film", "other"]

LEGACY_ARCHIVE_ONLY = {"rights", "privacy", "longevity", "wellness", "clinical",
                "opensource", "infrastructure", "development", "computing", "security",
                "debate", "opinion", "trends", "media", "proaudio", "video", "vfx", "reaper"}
SECTIONS += sorted(PROMOTED_SECTIONS)
ARCHIVE_ONLY = LEGACY_ARCHIVE_ONLY - PROMOTED_SECTIONS

NOW = datetime.now(timezone.utc)


def day_dir(d) -> Path:
    return ROOT / "data" / f"{d:%Y}" / f"{d:%m}" / f"{d:%d}"


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def trim(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    return text[:n].rsplit(" ", 1)[0] + "…"


def entry_date(e) -> str | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        t = e.get(key)
        if t:
            try:
                return datetime(*t[:6], tzinfo=timezone.utc).isoformat()
            except (TypeError, ValueError):
                pass
    for key in ("dc_date", "prism_coverdate", "prism_publicationdate"):
        if e.get(key):
            return str(e[key])
    return None


def stale_limit(feed: dict) -> float:
    """Allow slower feeds to override the default publication-age threshold."""
    default = (ARCHIVE_FRESHNESS_DAYS if feed["section"] in LEGACY_ARCHIVE_ONLY
               else FRESHNESS_DAYS.get(feed["kind"], 30))
    value = feed.get("stale_after_days", default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
        raise ValueError(f"{feed['id']}: stale_after_days must be a positive finite number")
    return value


def date_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (date.replace(tzinfo=timezone.utc) if date.tzinfo is None
                else date.astimezone(timezone.utc))
    except (AttributeError, ValueError, OverflowError, TypeError):
        return None


def newest_item_date(entries, now: datetime) -> str | None:
    """Scan all entries (before max/dedup), not the feed-level updated timestamp."""
    dates = []
    for entry in entries:
        if not clean(entry.get("title", "")) or not (entry.get("link") or "").strip().lower().startswith(("https://", "http://")):
            continue
        date = date_utc(entry_date(entry))
        if date is not None and date <= now + FUTURE_TOLERANCE:
            dates.append(date)
    return max(dates).isoformat() if dates else None


def apply_freshness(status: dict, feed: dict, now: datetime) -> dict:
    """Re-age carried-forward observations without pretending they were fetched."""
    status = dict(status)
    limit = stale_limit(feed)
    date = date_utc(status.get("newestItemDate"))
    if date is not None and date > now + FUTURE_TOLERANCE:
        date = None
    age = max(0, (now - date).total_seconds() / 86400) if date is not None else None
    stale = age > limit if status["ok"] and age is not None else None
    freshness = ("unavailable" if not status["ok"] else "unknown" if stale is None
                 else "stale" if stale else "fresh")
    status.update(newestItemDate=date.isoformat() if date is not None else None,
                  newestItemAgeDays=round(age, 3) if age is not None else None,
                  staleAfterDays=limit, stale=stale, freshness=freshness)
    return status



def arxiv_fix(summary: str) -> tuple[str, str | None]:
    """arXiv descriptions start with 'arXiv:ID Announce Type: new Abstract: ...'."""
    m = re.match(r"arXiv:\S+\s+Announce Type:\s*(\S+)\s+Abstract:\s*(.*)", summary, re.S)
    return (m.group(2), m.group(1)) if m else (summary, None)


def doi_of(e) -> str | None:
    for key in ("prism_doi", "dc_identifier"):
        v = e.get(key)
        if v and "10." in str(v):
            return str(v).replace("doi:", "").strip()
    m = re.search(r"(10\.\d{4,9}/[^\s?#]+)", e.get("link", ""))
    return m.group(1) if m else None


def reaper_releases(content: bytes, url: str, limit: int) -> list[dict]:
    """Cockos publishes a newest-first text log. Anchor IDs to versions."""
    text = content.decode("utf-8-sig", errors="replace").replace("\r", "")
    headers = list(re.finditer(r"^v([\w.]+) - ([A-Za-z]+ \d{1,2},? \d{4})[^\n]*$", text, re.M))
    rows = []
    for i, match in enumerate(headers[:limit]):
        version, date = match.groups()
        published = datetime.strptime(date.replace(",", ""), "%B %d %Y").replace(tzinfo=timezone.utc)
        end = headers[i+1].start() if i+1 < len(headers) else len(text)
        notes = text[match.end():end].strip()
        if not notes:
            continue
        rows.append(dict(title=f"REAPER v{version} released", link=f"{url}#v{version}",
                         summary=notes, published_parsed=published.utctimetuple()))
    return rows


def request_feed(url: str):
    """Serialize Springer Nature requests and retry a transient 503 once."""
    host = (urlsplit(url).hostname or "").rstrip(".").lower()
    kwargs = {"headers": {"User-Agent": UA}, "timeout": TIMEOUT}
    if not (host == "nature.com" or host.endswith(".nature.com")
            or host == "link.springer.com"):
        return requests.get(url, **kwargs)
    with SPRINGER_NATURE_LOCK:
        try:
            response = requests.get(url, **kwargs)
            if response.status_code == 503:
                time.sleep(SPRINGER_NATURE_RETRY_DELAY)
                response = requests.get(url, **kwargs)
            return response
        finally:
            # Keep the cooldown inside the shared lock, including on failure.
            time.sleep(SPRINGER_NATURE_DELAY)


def fetch(feed: dict) -> tuple[dict, list[dict]]:
    status = {"id": feed["id"], "name": feed["name"], "section": feed["section"], "url": feed["url"],
              "ok": False, "entries": 0, "kept": 0, "error": None}
    try:
        r = request_feed(feed["url"])
        status["http"] = r.status_code
        if r.status_code >= 400:
            status["error"] = f"HTTP {r.status_code}"
            return apply_freshness(status, feed, NOW), []
        if feed.get("format") == "reaper_changelog":
            entries = reaper_releases(r.content, feed["url"], feed.get("max", DEFAULT_MAX))
            if not entries:
                status["error"] = "no REAPER release headers or notes"
                return apply_freshness(status, feed, NOW), []
        else:
            parsed = feedparser.parse(r.content)
            entries = parsed.entries or []
    except Exception as exc:
        status["error"] = f"{type(exc).__name__}: {exc}"[:200]
        return apply_freshness(status, feed, NOW), []

    status["entries"] = len(entries)
    status["newestItemDate"] = newest_item_date(entries, NOW)
    if not entries:
        status["error"] = "no entries" + (f" ({parsed.bozo_exception})"[:150] if parsed.bozo else "")
        return apply_freshness(status, feed, NOW), []

    items, cap = [], feed.get("max", DEFAULT_MAX)
    for e in entries:
        link = (e.get("link") or "").strip()
        title = clean(e.get("title", ""))
        if not link or not title or not link.lower().startswith(("https://", "http://")):
            continue  # skip items without a normal web link (e.g. javascript: or data: URLs)
        release_channel = None
        if feed.get("title_prefix"):
            if feed.get("release_stream") == "rolling" or re.search(r"nightly|snapshot|continuous|^b[0-9]+$", title, re.I):
                release_channel = "rolling"
            elif re.search(r"beta|alpha|pre[- ]?release|(?:^|[. _-])rc[0-9]*", title, re.I):
                release_channel = "prerelease"
            else:
                release_channel = "release"
            title = f'{feed["name"]}: {title}'
        summary, announce = arxiv_fix(clean(e.get("summary", "") or e.get("description", "")))
        if announce and announce.startswith("replace"):
            continue  # arXiv revisions of older papers
        # Google Trends gives every topic the same link. Keep one observation
        # per region, term and Tokyo publication day, with a dated Explore link.
        if feed.get("trends_geo"):
            published = entry_date(e)
            if not published:
                continue
            day = datetime.fromisoformat(published).astimezone(JST).date()
            link = "https://trends.google.com/trends/explore?" + urlencode({
                "geo": feed["trends_geo"], "q": title, "date": f"{day} {day}"})
            summary = clean(e.get("ht_news_item_title", ""))
        if feed["id"] == "reaper-pre":
            # Keep the public thread pointer without copying prerelease notes.
            summary = ""
        if summary == title:
            summary = ""
        authors = [clean(a.get("name", "")) for a in e.get("authors", []) if a.get("name")]
        if not authors and e.get("author"):
            authors = [clean(e["author"])]
        items.append({
            "id": hashlib.sha1(link.encode()).hexdigest()[:16],
            "title": title,
            "link": link,
            "summary": trim(summary, ARCHIVE_SUMMARY),
            "authors": authors[:3] + (["et al."] if len(authors) > 3 else []),
            "published": entry_date(e),
            "doi": doi_of(e),
            "feed": feed["id"],
            "source": feed["name"],
            "section": feed["section"],
            "kind": feed["kind"],
            "lang": feed.get("lang", "en"),
        })
        if release_channel:
            items[-1]["releaseChannel"] = release_channel
        if len(items) >= cap:
            break
    status["ok"] = True
    status["kept"] = len(items)
    return apply_freshness(status, feed, NOW), items


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def write_section_texts(d, items: list[dict]) -> None:
    """One compact text file per section for the day: cheap to read for later analysis."""
    folder = day_dir(d)
    by_section: dict[str, list[dict]] = {}
    for it in items:
        by_section.setdefault(it["section"], []).append(it)
    for section, rows in by_section.items():
        rows.sort(key=lambda it: (it["source"], it.get("published") or ""))
        lines = [f"# {section} — {d:%Y-%m-%d} (Tokyo) — {len(rows)} items",
                 "# kind | source | published | title | link", ""]
        for it in rows:
            pub = (it.get("published") or "")[:10]
            lines.append(f"- {it['kind']} | {it['source']} | {pub} | {it['title']} | {it['link']}")
        (folder / f"{section}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", help="folder to build the reading page into (for GitHub Pages)")
    ap.add_argument("--core", action="store_true", help="Collect time-sensitive editorial sections only")
    args = ap.parse_args()

    feeds = [f for f in yaml.safe_load((ROOT / "feeds.yaml").read_text(encoding="utf-8"))["feeds"]
             if f.get("enabled", True)]
    bad_sections = {f["id"]: f["section"] for f in feeds if f["section"] not in SECTIONS and f["section"] not in ARCHIVE_ONLY}
    if bad_sections:
        print(f"Unknown sections in feeds.yaml: {bad_sections}")
        return 1

    try:
        for f in feeds:
            stale_limit(f)
    except ValueError as exc:
        print(exc)
        return 1

    today = NOW.astimezone(JST).date()
    history = {d: read_jsonl(day_dir(d) / "items.jsonl")
               for d in (today - timedelta(days=i) for i in range(DEDUP_DAYS))}
    seen = {it["id"] for items in history.values() for it in items}

    selected = [f for f in feeds if not args.core or is_core(f)]
    status_path = ROOT / "data" / "status.json"
    prior = json.loads(status_path.read_text(encoding="utf-8")) if args.core and status_path.exists() else {}
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(fetch, selected))

    new_items = []
    for _, items in results:
        for it in items:
            if it["id"] in seen:
                continue
            seen.add(it["id"])
            it["firstSeen"] = NOW.isoformat()
            new_items.append(it)

    if new_items:
        folder = day_dir(today)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "items.jsonl").open("a", encoding="utf-8") as fh:
            for it in new_items:
                fh.write(json.dumps(it, ensure_ascii=False) + "\n")
        history[today] = history.get(today, []) + new_items
        write_section_texts(today, history[today])

    previous = {s["id"]: dict(s, checkedAt=s.get("checkedAt") or prior.get("updated"))
                for s in prior.get("results", [])}
    current = {s["id"]: dict(s, checkedAt=NOW.isoformat()) for s, _ in results}
    statuses = []
    for f in feeds:
        s = current.get(f["id"]) or previous.get(f["id"])
        if s is None or s.get("url") != f["url"]:
            s = {"id": f["id"], "name": f["name"], "section": f["section"], "url": f["url"],
                 "ok": False, "entries": 0, "kept": 0, "checkedAt": None, "error": "not yet checked"}
        statuses.append(apply_freshness(s, f, NOW))
    status_doc = {"updated": NOW.isoformat(), "newItems": len(new_items),
                  "collectionMode": "core" if args.core else "full",
                  "lastFullCollection": (prior.get("lastFullCollection") or (prior.get("updated") if not prior.get("collectionMode") else None)) if args.core else NOW.isoformat(),
                  "checkedFeeds": len(selected), "feeds": len(feeds),
                  "failing": sum(not s["ok"] for s in statuses),
                  "stale": sum(s["stale"] is True for s in statuses),
                  "freshnessUnknown": sum(s["freshness"] == "unknown" for s in statuses),
                  "results": statuses}
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "status.json").write_text(json.dumps(status_doc, ensure_ascii=False, indent=1),
                                               encoding="utf-8")

    if args.site:
        site = Path(args.site)
        if not site.is_absolute():
            site = ROOT / site
        shutil.rmtree(site, ignore_errors=True)
        (site / "data").mkdir(parents=True)
        shutil.copy(ROOT / "site" / "index.html", site / "index.html")
        window = []
        for i in range(WINDOW_DAYS):
            for it in history.get(today - timedelta(days=i), []):
                if it["section"] in ARCHIVE_ONLY:
                    continue
                page_it = {k: it.get(k) for k in ("id", "title", "link", "published", "source",
                                                   "section", "kind", "lang", "firstSeen", "authors")}
                page_it["summary"] = trim(it.get("summary", ""), PAGE_SUMMARY)
                window.append(page_it)
        window.sort(key=lambda it: it.get("firstSeen", ""), reverse=True)
        (site / "data" / "latest.json").write_text(
            json.dumps({"updated": NOW.isoformat(), "windowDays": WINDOW_DAYS, "count": len(window),
                        "items": window}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        shutil.copy(ROOT / "data" / "status.json", site / "data" / "status.json")

    print(f"{len(feeds)} feeds, {len(new_items)} new items, {status_doc['failing']} failing, {status_doc['stale']} stale, "
          f"{status_doc['freshnessUnknown']} freshness unknown")
    for s in statuses:
        if not s["ok"]:
            print(f"  FAIL {s['id']}: {s['error']}")
        elif s["stale"]:
            print(f"  STALE {s['id']}: newest {s['newestItemDate']} "
                  f"({s['newestItemAgeDays']}d > {s['staleAfterDays']}d)")
        elif s["freshness"] == "unknown":
            print(f"  UNKNOWN FRESHNESS {s['id']}: no usable item date")
    return 0


if __name__ == "__main__":
    sys.exit(main())

