"""sfactory/gh.py: the one wrapper of the gh command line drops gh's hints for people from what it captures."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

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


class EveryTest(unittest.TestCase):
    def test_a_list_is_asked_again_for_more_while_it_comes_back_full(self):
        rows, asked = list(range(250)), []

        def read(limit):
            asked.append(limit)
            return rows[:limit]
        self.assertEqual(gh.every(read), rows)
        self.assertEqual(asked, [gh.PER_PAGE, 2 * gh.PER_PAGE, 4 * gh.PER_PAGE])
        self.assertEqual(gh.every(lambda limit: [1, 2]), [1, 2])  # one short read: all there is


class OpenPullRequestsTest(unittest.TestCase):
    def test_every_open_pull_request_is_read_however_many(self):
        from sfactory import designscope

        prs = [{"number": n, "title": "t", "headRefName": f"b{n}", "files": []} for n in range(150)]

        def answer(cmd, **kw):
            limit = int(cmd[cmd.index("--limit") + 1])
            return subprocess.CompletedProcess(cmd, 0, json.dumps(prs[:limit]), "")
        with mock.patch.object(subprocess, "run", side_effect=answer):
            got, why = designscope.open_prs(Path("."))
        self.assertEqual((len(got), why), (150, ""))
