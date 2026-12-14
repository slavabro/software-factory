"""The factory is not aware of the projects it manages (CLAUDE.md: "code, skills, hooks and checks never name a project's
domain, paths or people; docs may cite a consumer as an example"). This reads every code, skill, test and fixture file
outside docs/ and fails on a consumer's name.

The names are assembled from fragments so this file does not name what it keeps out. A project that joins the factory
adds its name here, in one place."""

import re
import subprocess
import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
NAMES = ["family" + "office", "family" + "_" + "office", "family " + "office"]
PATTERN = re.compile("|".join(NAMES), re.IGNORECASE)
SKIP_PARTS = {"docs", ".git", "node_modules", "__pycache__", ".venv", "dist", "build"}
SUFFIXES = {".py", ".sh", ".toml", ".yml", ".yaml", ".json", ".md", ".txt", ".html", ".js", ".css", ""}


def tracked_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    files = []
    for name in out.splitlines():
        path = ROOT / name
        parts = set(path.relative_to(ROOT).parts)
        if parts & SKIP_PARTS or path.suffix not in SUFFIXES or path == Path(__file__).resolve() or not path.is_file():
            continue
        files.append(path)
    return files


class NoConsumerNamesTest(unittest.TestCase):
    def test_no_code_skill_test_or_fixture_names_a_project_the_factory_manages(self):
        hits = []
        for path in tracked_files():
            try:
                lines = path.read_text().splitlines()
            except UnicodeDecodeError:
                continue
            for number, line in enumerate(lines, 1):
                if PATTERN.search(line):
                    hits.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()[:90]}")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
