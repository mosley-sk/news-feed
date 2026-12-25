"""Read-only targeted live probes; run on GitHub Actions, never write archives."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from collect import fetch
import yaml

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ("nhk-main", "nhk-science", "nhk-politics", "nhk-economy",
            "nhk-intl", "kyodo-ja", "jiji-gn", "isa-gn",
            "moj-info", "moj-exams", "moj-news", "who-news-gn")
REVIEW = ("mw-pulse", "mw-top", "kym-news", "kym-editorial", "kym-entries", "who-news",
          "nature", "biogerontology")
ORIGINAL_JIJI = "https://news.google.com/rss/search?q=site%3Ajiji.com%20when%3A1d&hl=ja&gl=JP&ceid=JP%3Aja"

def main():
    feeds = {f["id"]: f for f in yaml.safe_load((ROOT / "feeds.yaml").read_text())["feeds"]}
    required = [feeds[id] for id in REQUIRED]
    # Check the exact user-supplied Jiji URL in addition to the narrower configured fallback.
    if feeds["jiji-gn"]["url"] != ORIGINAL_JIJI:
        required.append(dict(feeds["jiji-gn"], id="jiji-original", url=ORIGINAL_JIJI))
    review = [feeds[id] for id in REVIEW]
    targets = required + review
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch, targets))
    failing = []
    required_ids = {f["id"] for f in required}
    for status, _ in results:
        print("PROBE " + json.dumps(status, ensure_ascii=False), flush=True)
        if status["id"] in required_ids and (not status["ok"] or status["freshness"] != "fresh"):
            failing.append(status["id"])
    print(f"Required probes: {len(required)}; failed/freshness not established: {failing}")
    return int(bool(failing))

if __name__ == "__main__":
    raise SystemExit(main())
