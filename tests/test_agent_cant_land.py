"""No agent step can run a command that changes what lands. Landing is the flow's script steps' (the lane's CLI, run by
`factory:queue`, `factory:landed` and `factory:lane`), never an agent's: every subcommand of `factory pr`, read from its
own parser so a new one is covered by default, and every pull-request write of the forge's CLI is stopped by what an
agent's session is given (runner.FLOW_DENIED and the guard hook, as `factory agent check` evaluates them)."""

import argparse
import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import agentresult, guard, runner  # noqa: E402
from sfactory.merge import cli as merge_cli  # noqa: E402

MAIN = "main"


def stopped(command: str) -> bool:
    """What an unattended agent session makes of a command line: a part the deny list or the guard refuses stops it."""
    denied = tuple(rule.replace("{default_branch}", MAIN) for rule in runner.FLOW_DENIED)
    return any(agentresult.covered(part, denied) or guard.check(part, MAIN) for part in agentresult.simple_commands(command))


def lane_subcommands() -> list[str]:
    subs = next(a for a in merge_cli.parser()._actions if isinstance(a, argparse._SubParsersAction))
    return sorted(subs.choices)  # aliases included (`land`)


class NoAgentStepLands(unittest.TestCase):
    def test_every_subcommand_of_the_lanes_cli_is_stopped_however_it_is_spelled(self):
        subs = lane_subcommands()
        self.assertIn("queue", subs)  # the parser is the one the command runs
        for sub in subs:
            for line in (f"factory pr {sub} 7", f"factory --repo . pr {sub} 7", f"cd x && factory pr {sub} 7",
                         f"python3 -m sfactory pr {sub} 7", f"python3 -m sfactory.merge.cli {sub} 7"):
                with self.subTest(line=line):
                    self.assertTrue(stopped(line), line)

    def test_every_pull_request_write_of_the_forge_is_stopped_and_its_reads_are_not(self):
        for sub in guard.PR_WRITES:
            for line in (f"gh pr {sub} 7", f"gh -R o/r pr {sub} 7", f"make ci && gh pr {sub} 7 --yes"):
                with self.subTest(line=line):
                    self.assertTrue(stopped(line), line)
        self.assertTrue(stopped("gh pr edit 7 --add-label landing"))
        for line in ("bash -c 'gh pr merge 7'", "echo $(factory pr queue 7)", "(cd x; FOO=1 factory pr land 7)",
                     "/usr/local/bin/factory pr queue 7"):
            self.assertTrue(stopped(line), line)
        for line in ("gh pr view 7", "gh pr diff 7", "gh pr list --limit 1", "gh pr checks 7", "gh pr status"):
            self.assertFalse(stopped(line), line)

    def test_what_an_agent_step_may_still_run_is_not_stopped(self):
        for line in ("factory step open-pr --branch factory/x --body-file b.md", "factory skillcheck . --strict",
                     "factory lenses --changed", "git push -u origin factory/x",
                     "git commit -qm 'Say why factory pr queue and gh pr merge are the flow steps own'"):
            self.assertFalse(stopped(line), line)


if __name__ == "__main__":
    unittest.main()
