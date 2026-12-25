"""Nothing the factory ships is left over: every block is used by a shipped flow or documented for a project's own,
every setting the loader accepts is read by code, and a setting the factory stopped reading still loads and is named
by `factory sdlc check` (config.RETIRED_KEYS)."""

import dataclasses
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import config, sdlc  # noqa: E402

DOCS = ROOT / "docs" / "factory-sdlc.md"
CODE = [ROOT / "plugins" / "factory" / "sfactory", ROOT / "engine" / "engine", ROOT / "runtime" / "factory_runtime"]
LOADER = ROOT / "plugins" / "factory" / "sfactory" / "config.py"
SKILLS = ROOT / "plugins" / "factory" / "skills"


def _readers() -> tuple[str, str]:
    """(every source file but the loader, which names every key it accepts; the skills, whose agents read settings)."""
    code = "\n".join(p.read_text(errors="replace") for d in CODE for p in sorted(d.rglob("*.py")) if p != LOADER)
    return code, "\n".join(p.read_text(errors="replace") for p in sorted(SKILLS.rglob("*.md")))


def read(section: str, name: str, code: str, skills: str) -> bool:
    """Code reads it as an attribute, or by its name in a table it looks up (`getattr(limits, key)`); the loader's
    own dataclass reads it as `self.<name>`; a skill tells its agent to read `[section] name`."""
    return bool(re.search(rf"\.{name}\b|[\"']{name}[\"']|[\"']{section}\.{name}[\"']", code)
                or re.search(rf"\bself\.{name}\b", LOADER.read_text())
                or re.search(rf"\[{section}\] {name}\b|\b{section}\.{name}\b", skills))


class Blocks(unittest.TestCase):
    def test_every_block_is_used_by_a_shipped_flow_or_documented_for_a_projects_own(self):
        shipped = "\n".join(p.read_text() for d in ("flows", "processes")
                            for p in sorted((sdlc.FACTORY_DIR / d).glob("*.json")))
        docs = DOCS.read_text()
        unused = [bid for bid in sdlc.factory_blocks()
                  if f'"{bid}"' not in shipped and not re.search(rf"`{re.escape(bid)}`", docs)]
        self.assertEqual(unused, [], "no shipped flow names these and docs/factory-sdlc.md does not document them: "
                                     "delete them, or say there what a project's own flow uses them for")


class Settings(unittest.TestCase):
    SECTIONS = {"upgrade": config.Upgrade, "merge": config.Merge, "dispatch": config.Dispatch,
                "limits": config.Limits, "landing": config.Landing, "specs": config.Specs, "sdlc": config.Sdlc,
                "files": config.Files, "review": config.Review, "efficiency": config.Efficiency,
                "practices": config.Practices, "commits": config.Commits}

    def test_the_sections_listed_are_every_section_the_loader_builds_from_a_dataclass(self):
        built = {s for s, keys in config.SECTIONS.items() if s in self.SECTIONS}
        self.assertEqual(built, set(self.SECTIONS))
        for section, kind in self.SECTIONS.items():
            self.assertEqual(config.SECTIONS[section], {f.name for f in dataclasses.fields(kind)}, section)

    def test_every_setting_the_loader_accepts_is_read_by_code(self):
        code, skills = _readers()
        unread = [f"{section}.{f.name}" for section, kind in self.SECTIONS.items() for f in dataclasses.fields(kind)
                  if not read(section, f.name, code, skills)]
        self.assertEqual(unread, [], "accepted in .factory.toml and read by nothing: retire it (config.RETIRED_KEYS)")

    def test_a_retired_setting_is_no_setting_any_more(self):
        for key in config.RETIRED_KEYS:
            section, _, name = key.partition(".")
            self.assertNotIn(name, config.SECTIONS.get(section, set()), key)


class RetiredKeys(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_project_that_still_sets_one_loads_and_the_check_names_it_once(self):
        key = next(iter(config.RETIRED_KEYS))
        section, _, name = key.partition(".")
        (self.root / ".factory.toml").write_text(f"[verify]\ncommands = ['true']\n[{section}]\n{name} = 'x'\n")
        cfg = config.load(self.root)
        self.assertFalse(hasattr(getattr(cfg, section), name))
        said = [w for w in sdlc.check(cfg).warnings if key in w]
        self.assertEqual(len(said), 1, said)
        self.assertIn("no longer read", said[0])
        self.assertIn(config.RETIRED_KEYS[key], said[0])

    def test_a_project_that_sets_none_hears_nothing(self):
        (self.root / ".factory.toml").write_text("[verify]\ncommands = ['true']\n")
        self.assertEqual([w for w in sdlc.check(config.load(self.root)).warnings if "no longer read" in w], [])


if __name__ == "__main__":
    unittest.main()
