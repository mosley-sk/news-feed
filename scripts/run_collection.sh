#!/usr/bin/env bash
# Publish a collection only if it was built from the current main branch.
# A delayed Actions event can point to an old commit; never rebase generated data.
set -euo pipefail

git config user.name "news-feed-bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

# Keep the exact workflow cron expression (full runs are at 01, 07, 13, 19 UTC).
core_schedule='11 0,2,3,4,5,6,8,9,10,11,12,14,15,16,17,18,20,21,22,23 * * *'
for attempt in 1 2 3; do
    echo "Collection attempt ${attempt}/3: refreshing main"
    git fetch --no-tags --depth=1 origin refs/heads/main
    git checkout -B main FETCH_HEAD
    base=$(git rev-parse HEAD)
    echo "Collecting from ${base}"
    # On retry, use dependencies from the newly checked-out revision as well.
    python -m pip install -r requirements.txt
    if [[ "${SCHEDULE:-}" == "$core_schedule" ]]; then
        env -u INTERESTS_YAML python scripts/collect.py --core --site _site
    else
        env -u INTERESTS_YAML python scripts/collect.py --site _site
    fi
    python scripts/rank.py
    env -u INTERESTS_YAML python scripts/editorial.py

    git add data
    if git diff --cached --quiet; then
        echo "No data changes"
        git fetch --no-tags --depth=1 origin refs/heads/main
        if [[ "$(git rev-parse FETCH_HEAD)" == "$base" ]]; then
            exit 0
        fi
    else
        git commit -q -m "Collect feeds $(date -u +%Y-%m-%dT%H:%MZ)"
        # A normal fast-forward push is the atomic guard against stale data.
        if git push origin HEAD:refs/heads/main; then
            exit 0
        fi
        git fetch --no-tags --depth=1 origin refs/heads/main
        if [[ "$(git rev-parse FETCH_HEAD)" == "$base" ]]; then
            echo "::error::Collection push failed without main advancing; inspect Git permissions or network."
            exit 1
        fi
    fi
    echo "::warning::main advanced during collection; rebuilding from the new tip instead of rebasing generated files."
done

echo "::error::main advanced repeatedly; collection not published. A fresh run can retry safely."
exit 1
