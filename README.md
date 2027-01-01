# news-feed

A free, AI-free news and research collector. A GitHub Actions job reads RSS, Atom and the REAPER changelog
on a six-hour full cycle and hourly specialist core cycle, saves every new item as plain text, and publishes a reading page with GitHub Pages.
AI is used only afterwards, on text I choose, for analysis.

Primary focus: studio/music technology, REAPER, pro audio, audio research, computing,
security, encryption/privacy, digital rights/surveillance, open source, infrastructure,
development and AI. General news and research remain collected for reference.

## Where the text lives

```
data/YYYY/MM/DD/items.jsonl    every item first seen that day (Tokyo date), one JSON object per line:
                               title, link, summary (up to 600 chars), authors, published, doi,
                               source, section, kind (news/journal/preprint/institute/official/blog), lang
data/YYYY/MM/DD/<section>.md   the same items as one line each: kind | source | published | title | link
data/YYYY/MM/DD/candidates.md  the last 24 hours ranked into ~120 top stories across all sections
                               (rebuilt every run by scripts/rank.py; the Morning Hub brief reads this)
data/status.json               whether each feed worked on the last run, with the error if not
```

`candidates.md` is made without AI: the same story from several outlets is grouped into one line
with an outlet count; stories score higher the more outlets cover them; research scores by source
type (journal, lab, preprint); a private keyword list adds boosts and mutes. The list is stored in the
repo secret `INTERESTS_YAML` (Settings → Secrets and variables → Actions), not in the public files;
for local runs, put it in a git-ignored `interests.yaml`.

The per-section `.md` files are the cheap input for analysis: one section for one day is a few
kilobytes, so an AI can read exactly the slice it needs. `items.jsonl` has the summaries when
more detail is wanted.

Summaries are the short descriptions the feeds publish, trimmed; every item links to the original.

## On-demand research

The full six-hour collection preserves all existing enabled sources and daily archives.
REAPER, proaudio, rights, privacy, opensource, infrastructure, development, computing
and security are now included in both rankings and the reading page (historical keys
unchanged). Longevity, wellness, clinical, debate, opinion, trends, media, video and
vfx remain archive-only. General world/Japan/market/science sections remain available
with smaller ranking budgets; their archival collection is unchanged.
The status report covers all enabled feeds, with carried-forward observations during core scans.

For cultural debates, compare commentary (debate) with surveys (opinion).
For memes and internet culture, search trends alongside the original culture
section. Google Trends snapshots sample Japan and US searches every six hours.
They indicate attention, not approval or a representative poll. Short spikes
can fall between runs. The media section covers creators and distribution.
Search proaudio, video and vfx alongside music, audio and film for production.
Feeds labelled "via Google News" use an aggregator. Check the original article
before quoting, and count syndicated stories once.

For a topic digest, search the daily section files or items.jsonl across sections,
check published dates separately from firstSeen (especially after onboarding),
group duplicate reports and follow links to verify claims. Distinguish personal
experiments, marketing and advocacy from independent research. Keep queries
and resulting digests out of the public repository.

### REAPER coverage

Search the daily reaper.md alongside proaudio (The REAPER Blog and REAPER Tips),
music and audio. Only the Cockos stable changelog confirms a REAPER release.
Its dates use midnight UTC as a placeholder because the log gives dates only.
The pre-release forum provides public thread titles and links only. Other
forum feeds cover new threads and may miss replies. Separate extension releases
from repository activity, user reports and index maintenance. Check the linked
diff for package details when a commit title is generic. Use published dates
for recency, especially for projects that update infrequently.

## Reading page

GitHub Pages (Settings → Pages → Source: GitHub Actions) serves `site/index.html` with the last
5 days of items. Filter by section and source type, search, see what's new since the last visit,
star items into a shortlist, and copy the shortlist as a ready-made analysis request.
The page data is rebuilt on every run and is not committed, so the repo only grows by the daily text files.

## Changing feeds

Edit [`feeds.yaml`](feeds.yaml). Each feed needs `id`, `name`, `url`, `section` and `kind`
(`lang: ja` for Japanese sources). `max` caps items per feed per run (default 40);
`enabled: false` pauses a feed. After the next run, `data/status.json` shows whether it worked.

### Feed freshness

A successful HTTP request and parse (`ok`) does not mean the feed is current. Each status record now includes `newestItemDate` (UTC, most recent usable item publication date, with update/create fallback), `newestItemAgeDays`, `staleAfterDays`, `stale` (true/false/null), and `freshness` (`fresh`, `stale`, `unknown`, or `unavailable`). Dates are scanned before the per-feed item cap and independently of archive deduplication. Dates over 24 hours in the future are ignored; a feed with no usable dates is `unknown`, not fresh. HTTP/parse failures remain `unavailable` and are counted separately from stale feeds. A core run re-ages prior observations without changing their `checkedAt` and never reuses a prior observation for a changed URL. `stale` and `freshnessUnknown` are also top-level counts. Stale feeds are reported, not automatically deleted or prevented from archiving.

Default freshness limits: news 7 days; official and preprint 30 days; journal, institute and blog 60 days; legacy specialist sections 60 days (preserved on promotion). Override per feed with `stale_after_days: 90` (positive days), e.g. for infrequently updated releases. The limit is based on the most recent dated item, not the RSS response or fetch time.

## Running it

Actions tab → **Collect feeds** → **Run workflow**, or locally:
`pip install -r requirements.txt && python scripts/collect.py --site _site`.

## Neutral News Brief discovery pilot

`data/editorial-candidates.json` is the latest rolling 24-hour neutral discovery snapshot, also saved under `data/YYYY/MM/DD/`. It contains ranked and recent (three-hour) candidates by section, firstSeen/lastSeen and original source publication timestamps, URLs, source names and collection timestamp. No personal interests are used. Both rankings keep their rolling 24-hour discovery window and exclude items whose publication date is more than 72 hours old; missing or unusable publication dates fall back to `firstSeen`. `moj-exams` remains archived but never enters either ranking. `moj-*` and `isa-gn` retain their official provenance and may be included, but receive no automatic official-source score bonus. For the studio focus, primary releases and research outrank broad repeated coverage more readily. The neutral snapshot also exposes an optional `discoveries` object: newly observed, dated specialist items older than 72 hours but no older than 180 days, capped at four per section and two per source. These are NOT fresh news; verify relevance and original date. Older discoveries can still be found in the raw archive and through targeted research. Scores and clusters are discovery heuristics, not evidence of truth or independent corroboration. Verify all selected claims; use targeted web search for gaps or stale feeds.

`data/status.json` adds `collectionMode`, `lastFullCollection`, `checkedFeeds`, and per-feed `checkedAt`. Overall freshness does not imply every feed was checked. Full collections remain six-hourly; intermediate runs collect tech, music, security, computing and the REAPER stable changelog; slower release/research feeds use six-hour collection. Explicit `core: false` opts a source out of hourly checks. Manual workflow dispatch runs a full collection. Actual GitHub scheduling delays are possible. The collection workflow checks out current main at execution time, refreshes it before collection, and uses a normal fast-forward push. If main advances during collection it rebuilds from the new tip (up to three attempts); it never rebases generated archive files or force-pushes. Market quote verification remains separate. The consumer must fall back if snapshots are missing, invalid, stale or incomplete.

REAPER specialist feeds with infrequent release or commit activity have longer individual stale limits (180–1460 days); their measured item age remains visible.

The separate **Validate feed freshness** GitHub Actions workflow runs the unit suite and read-only live probes when the collector, ranking scripts, tests or feed configuration changes, or when manually dispatched. It does not publish, alter archives, or use repository secrets.


## Studio focus transition (2026-12-31)

44 newly validated RSS/Atom feeds add direct open-source audio releases, Japanese audio
reporting, security advisories, encryption, backups and local AI. Slow release feeds
have longer source-specific freshness thresholds, modest item caps and full-cycle
collection; version-only release titles include the project name. Source parse success
is not independent verification, nor does a nightly or release candidate establish a
stable release. The collector is still deterministic and requires no AI. No existing
source IDs, archive paths, schedule triggers or previous published data were removed.

## 2027-01-01 priority source expansion

Nine source-review targets added: Ubuntu and Debian security notices, Objective-See,
Android Developers Blog, Drumlabooh, FAUST DSP, Journal on Audio, Speech, and Music
Processing, Immich and OpenAI Codex releases. They are explicitly full-cycle (`core: false`),
with bounded caps and source-specific freshness limits. Release feeds use project title
prefixes and existing release-channel labeling. New sources are included in the read-only
studio validation probes. Existing source IDs, archive data, rankings and schedules are
unchanged. Initial feed backfill is not new reporting; assess editorial contribution and
freshness across subsequent weeks before considering additional sources or faster cadence.
