"""sfactory/gh.py: the one wrapper of the gh command line drops gh's hints for people from what it captures."""

import subprocess
import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import gh  # noqa: E402

HINT = ("hint: if you need to wait for this pull request to be reviewed, merged, or closed before continuing, use "
        "this instead of polling:\n    gh event listen --resource https://github.com/o/r/pull/7 --event x\n"
        "  - It prints the first event as a JSON line on stdout and exits; run it again to wait for the next one.\n"
        "  - See `gh event listen --help` for other event types.\n")


class WithoutHintsTest(unittest.TestCase):
    def test_a_hint_and_its_indented_lines_go_and_everything_else_stays(self):
        said = f"https://github.com/o/r/pull/7\n{HINT}NOT MERGED #7: FIX\n"
        self.assertEqual(gh.without_hints(said), "https://github.com/o/r/pull/7\nNOT MERGED #7: FIX\n")
        self.assertEqual(gh.without_hints(HINT.rstrip("\n")), "")  # one at the very end, without its newline

    def test_gits_hints_and_a_word_hint_in_a_log_are_not_ghs(self):
        git = "hint: Updates were rejected because the remote contains work\nhint: that you do not have locally.\n"
        log = "test_hint: ok\n    hint: indented, in a traceback\n"
        self.assertEqual(gh.without_hints(git), git)
        self.assertEqual(gh.without_hints(log), log)

    def test_a_refusal_is_what_github_said_not_the_hint_after_it(self):
        def runner(argv, **kw):
            return subprocess.CompletedProcess(argv, 1, "", "GraphQL: Could not resolve to a PullRequest\n" + HINT)
        with self.assertRaisesRegex(gh.GhError, "Could not resolve to a PullRequest$"):
            gh.run(Path("."), "pr", "view", "7", runner=runner)

    def test_call_drops_hints_from_both_streams(self):
        def runner(argv, **kw):
            self.assertEqual((kw["env"]["GH_PROMPT_DISABLED"], kw["env"]["NO_COLOR"]), ("1", "1"))
            return subprocess.CompletedProcess(argv, 0, "7\n" + HINT, HINT)
        done = gh.call(Path("."), "pr", "view", runner=runner)
        self.assertEqual((done.stdout, done.stderr), ("7\n", ""))


if __name__ == "__main__":
    unittest.main()
