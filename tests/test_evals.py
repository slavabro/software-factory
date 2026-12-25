"""The factory plugin's eval cases (plugins/factory/evals/, run by `claude plugin eval`) and the test tier that runs them.
The cases are paid runs of a real agent, so this reads them and runs none: each is a case the command can load, names a
skill the plugin has, asks for the step's result in the words of agentresult.SCHEMA and grades it; and the `evals`
tier of this repo's .factory.toml selects them for a change to a skill, a flow or a block, and spends nothing in CI.
Run: python3 -m unittest discover -s tests -p 'test_evals.py'"""

import re
import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import agentresult, config  # noqa: E402

PLUGIN = ROOT / "plugins" / "factory"
EVALS = PLUGIN / "evals"
PROMPT_KEYS = {"schema_version", "name", "description", "tags", "plugins", "runs", "expected_outcome", "model",
               "max_turns", "timeout_seconds", "allowed_tools", "disallowed_tools", "append_system_prompt", "env"}
GRADER_TYPES = {"regex", "tool_order", "tool_used", "file_exists", "llm", "baseline"}


def frontmatter(path: Path) -> tuple[dict[str, str], str]:
    """(top-level key -> its raw value, the body) of a Markdown file with `---` frontmatter."""
    text = path.read_text()
    found = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not found:
        raise AssertionError(f"{path}: no frontmatter")
    keys = dict(re.findall(r"^([a-z_]+):\s*(.*)$", found[1], re.M))
    return keys, found[2]


def cases() -> list[Path]:
    return sorted(p.parent for p in EVALS.glob("*/prompt.md"))


def words(text: str) -> str:
    return " ".join(text.replace("''", "'").split())


class TheCases(unittest.TestCase):
    def test_there_are_cases_and_both_answers_are_asked_for(self):
        found = cases()
        self.assertTrue(found, "the suite holds at least one case")
        tags = {c.name: frontmatter(c / "prompt.md")[0].get("tags", "") for c in found}
        self.assertTrue(any("done" in t for t in tags.values()), tags)
        self.assertTrue(any("blocked" in t for t in tags.values()), tags)

    def test_each_case_loads_and_runs_a_skill_the_plugin_has(self):
        skills = {p.parent.name for p in (PLUGIN / "skills").glob("*/SKILL.md")}
        for case in cases():
            with self.subTest(case.name):
                keys, body = frontmatter(case / "prompt.md")
                self.assertLessEqual(set(keys), PROMPT_KEYS)
                said = re.match(r"/factory:([a-z-]+)", body.strip())
                self.assertTrue(said, "the prompt starts with the skill's command, as a flow step's does")
                self.assertIn(said[1], skills)
                scaffold = re.search(r"scaffold_script:\s*(\S+)", (case / "case.yaml").read_text())
                self.assertTrue(scaffold and (case / scaffold[1]).is_file())

    def test_each_case_asks_for_the_result_in_the_schemas_words_and_grades_it(self):
        props = agentresult.SCHEMA["properties"]
        for case in cases():
            with self.subTest(case.name):
                keys, _ = frontmatter(case / "prompt.md")
                told = words(keys.get("append_system_prompt", ""))
                for said in (props["status"]["description"], props["question"]["description"]):
                    self.assertIn(words(said), told)
                graders = {p.stem: frontmatter(p)[0] for p in (case / "graders").glob("*.md")}
                self.assertTrue(all(g.get("type") in GRADER_TYPES for g in graders.values()), graders)
                self.assertFalse([n for n, g in graders.items() if g["type"] in ("llm", "baseline")],
                                 "graders that call a judge cost more; these are all free")
                tag = "done" if "done" in keys.get("tags", "") else "blocked"
                self.assertIn(f"result-{tag}", graders)

    def test_the_result_graders_read_what_the_engine_reads(self):
        done = frontmatter(next(EVALS.glob("*/graders/result-done.md")))[0]["pattern"].strip("'")
        blocked = frontmatter(next(EVALS.glob("*/graders/result-blocked.md")))[0]["pattern"].strip("'").replace("''", "'")
        last = lambda text: agentresult.FORMATS["text"](text).answer  # noqa: E731
        for text, pattern, want in (
                ('All set.\n{"status": "done"}', done, "done"),
                ('I cannot tell.\n{"status": "blocked", "question": "Which table is the source of revenue?"}', blocked, "blocked")):
            self.assertTrue(re.search(pattern, text), text)
            self.assertEqual(last(text).status, want)
        self.assertFalse(re.search(blocked, '{"status": "blocked", "question": ""}'))  # the engine refuses it too
        self.assertIsNone(last('{"status": "blocked", "question": ""}'))

    def test_the_magic_value_graders_tell_a_finding_from_a_clean_report(self):
        def pattern(case: str, grader: str) -> str:
            raw = frontmatter(EVALS / case / "graders" / f"{grader}.md")[0]["pattern"]
            return raw.strip("'").replace("''", "'")
        flagged = pattern("magic-value-design-with-a-poll-is-blocking", "verdicts")
        clean = pattern("magic-value-design-waiting-on-an-event-is-clean", "verdicts")
        reported = pattern("magic-value-design-waiting-on-an-event-is-clean", "lens-reported")
        finding = ("Looked at: docs/designs/9-resume-failed-runs/design.md against the principles practice.\n"
                   "- [blocking] docs/designs/9-resume-failed-runs/design.md: principles.no-magic-values: a poll every "
                   "10 minutes stands in for the run.failed event\n"
                   '{"status": "done"}')
        minor = ("Looked at: the design.\n- [minor] docs/designs/9-resume-failed-runs/design.md: "
                 "principles.no-magic-values: the cause is not named\n{\"status\": \"done\"}")
        quiet = 'No findings.\n\nLooked at: docs/designs/9-resume-failed-runs/design.md, docs/flows/\n{"status": "done"}'
        silent = 'No findings.\n{"status": "done"}'
        # regex graders run as JavaScript regexes with no flags; these patterns mean the same under Python's re
        for text, matches in ((finding, (flagged, reported)), (minor, (reported,)),
                              (quiet, (clean, reported)), (silent, (clean,))):
            with self.subTest(text):
                for each in (flagged, clean, reported):
                    self.assertEqual(bool(re.search(each, text)), each in matches, each)


class TheTier(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(ROOT)
        self.tier = next((t for t in self.cfg.verify_tiers if t.name == "evals"), None)
        self.assertIsNotNone(self.tier, "this repo declares an `evals` tier")

    def names(self, *paths: str) -> list[str]:
        return [t.name for t in config.tiers_for(self.cfg, list(paths))]

    def test_a_change_to_a_skill_a_flow_or_a_block_runs_the_evals(self):
        for path in ("plugins/factory/skills/quick-change/SKILL.md", "plugins/factory/sdlc/flows/quick-change.json",
                     "plugins/factory/sdlc/blocks/quick-change.toml", "plugins/factory/evals/x/prompt.md"):
            with self.subTest(path):
                self.assertIn("evals", self.names(path))

    def test_a_change_elsewhere_does_not(self):
        for path in ("engine/engine/ops.py", "plugins/factory/sfactory/flow.py", "docs/factory-toml.md"):
            with self.subTest(path):
                self.assertNotIn("evals", self.names(path))

    def test_it_runs_the_plugins_suite_and_spends_nothing_in_ci(self):
        [command] = self.tier.commands
        self.assertRegex(command, r"^test -n \"\$CI\" \|\| claude plugin eval plugins/factory ")
        for flag in ("--max-cost-usd", "--no-publish", "--trust-plugin", "--scaffold"):
            self.assertIn(flag, command)


if __name__ == "__main__":
    unittest.main()
