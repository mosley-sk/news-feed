"""Regression test for delayed and racing collection runs (local Git only)."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/run_collection.sh"


def git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


class CollectionRaceTest(unittest.TestCase):
    def test_stale_checkout_and_push_race_rebuild_without_overwriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            remote, writer, runner = (root / n for n in ("remote.git", "writer", "runner"))
            subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(remote)],
                           check=True, capture_output=True)
            subprocess.run(["git", "clone", str(remote), str(writer)], check=True, capture_output=True)
            git(writer, "config", "user.name", "Test")
            git(writer, "config", "user.email", "test@example.com")
            (writer / "data").mkdir()
            (writer / "data/items.jsonl").write_text("initial\n")
            (writer / "requirements.txt").write_text("")
            git(writer, "add", ".")
            git(writer, "commit", "-m", "initial")
            git(writer, "push", "origin", "main")
            subprocess.run(["git", "clone", str(remote), str(runner)], check=True, capture_output=True)
            (writer / "data/items.jsonl").write_text("initial\nqueued-update\n")
            git(writer, "commit", "-am", "newer queued collection")
            git(writer, "push", "origin", "main")

            bin_dir = root / "bin"
            bin_dir.mkdir()
            fake_python = bin_dir / "python"
            fake_python.write_text("""#!/usr/bin/env bash
set -euo pipefail
case "$1" in
  -m) exit 0 ;;
  scripts/collect.py)
    if [[ ! -e "$RACE_MARKER" ]]; then
      touch "$RACE_MARKER"
      printf 'concurrent-update\\n' >> "$WRITER/data/items.jsonl"
      git -C "$WRITER" commit -qam 'concurrent collection'
      git -C "$WRITER" push -q origin main
    fi
    printf 'new-feed-item\\n' >> data/items.jsonl
    mkdir -p _site
    cp data/items.jsonl _site/items.jsonl
    ;;
  scripts/rank.py) cp data/items.jsonl data/candidates.md ;;
  scripts/editorial.py) cp data/items.jsonl data/editorial-candidates.json ;;
  *) exit 2 ;;
esac
""")
            fake_python.chmod(0o755)
            env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ["PATH"],
                       RACE_MARKER=str(root / "marker"), WRITER=str(writer), SCHEDULE="")
            proc = subprocess.run(["bash", str(SCRIPT)], cwd=runner, env=env,
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("main advanced during collection", proc.stdout)
            self.assertIn("Collection attempt 2/3", proc.stdout)
            expected = "initial\nqueued-update\nconcurrent-update\nnew-feed-item"
            self.assertEqual(git(remote, "show", "main:data/items.jsonl"), expected)
            self.assertEqual(git(remote, "show", "main:data/candidates.md"), expected)
            self.assertEqual((runner / "_site/items.jsonl").read_text().strip(), expected)
