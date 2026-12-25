"""What counts as a run of the full test suite (sfactory/suite.py), and that no skill, playbook, flow or fix text of the
factory asks an agent for one. Run: python3 -m unittest discover -s tests"""

import json
import re
import sys
import shlex
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
FACTORY = ROOT / "plugins" / "factory"
sys.path.insert(0, str(FACTORY))

from sfactory import hostos, runenv, sdlc, suite  # noqa: E402

GATE = ["python3 -m unittest discover -s tests", "make ci", "PYTHONPATH=plugins/factory python3 -m skillcheck . --strict",
        "PYTHONPATH=plugins/factory python3 -m sfactory os check",
        "cd engine && ../.venv/bin/python -m mypy engine && ../.venv/bin/python -m unittest discover -s tests -t ."]

REFUSED = [
    "factory verify", "factory verify --base main", "factory --repo . verify", "factory doctor", "factory step deprecations",
    "PYTHONPATH=plugins/factory python3 -m sfactory verify", 'sh "$X/launch" sfactory verify',
    "python3 -m unittest discover -s tests", "python3 -m unittest",
    "cd engine && ../.venv/bin/python -W default::DeprecationWarning -m unittest discover -s tests -t .",
    "timeout -k 5 600 pytest", "sh -c 'pytest'", "bash -lc 'cd a && pytest -q'", "pytest tests/", "pytest -q 2>&1 | tail -5",
    "npm test", "npm run test:unit", "npx jest", "go test ./...", "cargo test", "make ci", "make ci V=1",
    "coverage run -m pytest", "pytest -k 'not slow'", "pytest tests/test_a.py tests/", "uv run pytest",
    "git status && pytest", "if true; then pytest; fi", "env A=1 pytest", "pytest > log.txt",
]
ALLOWED = [
    "python3 -m unittest tests.test_name", "python3 -m unittest discover -s tests -p test_x.py",
    "python3 -m unittest discover -s tests -k test_one", "pytest a.py::t", "pytest tests/test_a.py -q 2>&1 | tail -5",
    "pytest -k one_name", "npm test -- a.test.ts", "npx vitest run src/a.spec.ts", "go test ./pkg/one", "cargo test one_name",
    "factory verify --list", "factory skillcheck . --strict", "factory sdlc check",
    "PYTHONPATH=plugins/factory python3 -m sfactory os check", "cd engine && ../.venv/bin/python -m mypy engine",
    "PYTHONPATH=plugins/factory python3 -m skillcheck . --strict", "ruff check .",
    'git commit -m "Fix the build\n\npytest\nmake ci\n"', "cat > note.md <<'EOF'\npytest\nmake ci\nEOF\ngit status",
    "factory sdlc run exec R verify", "pytest --version", "npm test --help", "command -v pytest", "grep -rn pytest docs",
    "npm run build", "make lint", "echo pytest", "",
]
NOT_SEEN = ["./run-everything.sh", "make -C . ci", "echo `pytest`", "for f in tests/test_*.py; do python3 $f; done"]


class TheRule(unittest.TestCase):
    def test_a_full_run_is_found_in_every_form(self):
        for command in REFUSED:
            with self.subTest(command):
                self.assertTrue(suite.full_run(command, GATE))

    def test_a_run_is_found_behind_every_os_program_that_keeps_the_machine_awake(self):
        for os_name, programs in hostos.AWAKE_WRAPPERS.items():
            for name, valued in programs.items():
                before = " ".join([name, *(f"{option} 5" for option in valued)])
                with self.subTest(os_name, program=name):
                    self.assertTrue(suite.full_run(f"{before} pytest", []))
                    self.assertEqual(suite.full_run(f"{before} pytest a.py::t", []), "")

    def test_a_run_is_found_however_deep_the_shells_it_is_given_to(self):
        # each `sh -c` holds a shorter text than the one around it, so unwrapping ends without a count of levels
        nested = "pytest"
        for _ in range(5):
            nested = f"sh -c {shlex.quote(nested)}"
        self.assertTrue(suite.full_run(nested, GATE))

    def test_named_tests_checks_and_text_are_not(self):
        for command in ALLOWED:
            with self.subTest(command):
                self.assertEqual(suite.full_run(command, GATE), "")

    def test_the_known_limits_are_not_seen(self):
        for command in NOT_SEEN:
            with self.subTest(command):
                self.assertEqual(suite.full_run(command, GATE), "")

    def test_a_listed_command_is_refused_only_where_the_project_lists_it(self):
        self.assertEqual(suite.full_run("make ci", []), "")
        self.assertEqual(suite.full_run("cd web && make ci", GATE), "make ci")


class SimpleCommands(unittest.TestCase):
    def test_each_command_with_its_words_and_folder(self):
        self.assertEqual(runenv.simple_commands("A=1 one 'a && b' && cd x/y && two; (three)"),
                         [(["one", "a && b"], ""), (["two"], "x/y"), (["three"], "x/y")])

    def test_a_quote_over_lines_is_one_word_and_a_heredocs_body_is_no_command(self):
        self.assertEqual(runenv.simple_commands("git commit -m 'one\ntwo' \\\n  -q\ncat <<END\npytest\nEND\nlast"),
                         [(["git", "commit", "-m", "one\ntwo", "-q"], ""), (["cat", "<<", "END"], ""), (["last"], "")])


def texts() -> dict[str, str]:
    """Everything the factory tells an agent: its skills and their references, each flow's step instructions."""
    found = {str(p.relative_to(ROOT)): p.read_text() for p in sorted((FACTORY / "skills").rglob("*.md"))}
    for fid in sdlc.starters():
        for step in sdlc._all_steps(sdlc.shipped(fid)):
            if step.get("instructions"):
                found[f"flow {fid}, step {step['id']}"] = step["instructions"]
    return found


class NobodyAsksForIt(unittest.TestCase):
    PHRASES = ("run the project's gate", "run the project's checks", "run the gate")

    def test_no_skill_or_flow_asks_an_agent_for_the_full_suite(self):
        for where, text in texts().items():
            plain = " ".join(text.split()).lower()
            fenced = re.findall(r"^```\w*\n(.*?)^```", text, re.S | re.M)
            inline = re.findall(r"`([^`\n]+)`", re.sub(r"^```\w*\n.*?^```", "", text, flags=re.S | re.M))
            with self.subTest(where):
                self.assertEqual([p for p in self.PHRASES if p in plain], [])
                self.assertEqual([c for c in (*fenced, *inline) if suite.full_run(c, ["make ci"])], [])

    def test_the_build_skills_say_whose_the_suite_is(self):
        for skill in ("implement-feature", "quick-change", "review-code", "upgrade"):
            said = " ".join((FACTORY / "skills" / skill / "SKILL.md").read_text().split())
            self.assertIn("the full suite is ci's, never yours, here or in a subagent", said.lower(), skill)

    def test_what_the_landing_code_tells_the_work_asks_for_no_checks(self):
        for path in sorted((FACTORY / "sfactory" / "merge").glob("*.py")):
            self.assertNotRegex(path.read_text(), r"(?i)run the (project's )?checks", path.name)

    def test_every_flow_was_read(self):
        self.assertIn("flow feature-delivery, step sync", texts())
        self.assertTrue(json.loads((FACTORY / "sdlc/flows/feature-delivery.json").read_text())["steps"])


if __name__ == "__main__":
    unittest.main()
