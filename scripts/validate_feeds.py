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
STUDIO_PROBES = ('surge-xt', 'shortcircuit-xt', 'cardinal', 'dexed', 'carla', 'lsp-plugins', 'chow-dsp', 'clap', 'juce', 'supercollider', 'pure-data', 'ardour', 'libre-arts', 'linux-audio', 'audacity', 'sonic-pi', 'plugdata', 'tonejs', 'sfizz', 'sonobus', 'project-zero', 'trailofbits', 'hackernews-security', 'veracrypt', 'cryptomator', 'keepassxc', 'bitwarden', 'restic', 'borgbackup', 'frigate', 'llama-cpp', 'ollama', 'mlx', 'mlx-lm', 'open-webui', 'whispercpp', 'ultimate-vr', 'apple-ml', 'windows-blog', 'synology-advisories', 'msrc-sug', 'japan-icon', 'japan-cmusic', 'mozilla-blog',
                 'ubuntu-usn', 'debian-dsa', 'objective-see', 'android-dev', 'drumlabooh', 'faust-dsp', 'jasm', 'immich', 'codex-releases')
ORIGINAL_JIJI = "https://news.google.com/rss/search?q=site%3Ajiji.com%20when%3A1d&hl=ja&gl=JP&ceid=JP%3Aja"

def main():
    feeds = {f["id"]: f for f in yaml.safe_load((ROOT / "feeds.yaml").read_text())["feeds"]}
    required = [feeds[id] for id in REQUIRED]
    # Check the exact user-supplied Jiji URL in addition to the narrower configured fallback.
    if feeds["jiji-gn"]["url"] != ORIGINAL_JIJI:
        required.append(dict(feeds["jiji-gn"], id="jiji-original", url=ORIGINAL_JIJI))
    review = [feeds[id] for id in REVIEW]
    # The studio additions are also probed; a transient failure is reported without
    # disabling or rewriting the source. The existing required checks remain intact.
    studio = [f for f in feeds.values() if f["id"] in STUDIO_PROBES]
    targets = required + review + studio
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch, targets))
    failing = []
    required_ids = {f["id"] for f in required}
    for status, _ in results:
        print("PROBE " + json.dumps(status, ensure_ascii=False), flush=True)
        if status["id"] in required_ids and (not status["ok"] or status["freshness"] != "fresh"):
            failing.append(status["id"])
    studio_ids = set(STUDIO_PROBES)
    studio_failed = [s["id"] for s, items in results if s["id"] in studio_ids and (not s["ok"] or not items)]
    print(f"Studio probes: {len(studio)}; failed/no usable items: {studio_failed}")
    print(f"Required probes: {len(required)}; failed/freshness not established: {failing}")
    return int(bool(failing))

if __name__ == "__main__":
    raise SystemExit(main())
