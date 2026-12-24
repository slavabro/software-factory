"""The starters Release notes and Architecture doc (D-31 step 6): each passes `factory sdlc check` in a fresh repo
after `factory sdlc new`, and runs through every step to its end with a stand-in agent (the step's files written as
the fill-template skill would), a stand-in gh and a local origin.
Run: python3 -m unittest discover -s tests"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, flow, runlog, sdlc, templates  # noqa: E402
from test_delivery import FAKE_GH  # noqa: E402
from test_flow import git  # noqa: E402

FACTORY = str(ROOT / "home/bin/factory")
# The lane stands in: `factory pr queue` takes the change and `factory pr landed` finds it landed (the landing flow's
# own work, tests/test_lane.py); every other `factory` command is the real one.
LANE = f"""#!/bin/sh
case "$1 $2" in "pr queue"|"pr landed") exit 0 ;; esac
exec {FACTORY} "$@"
"""


def answered(name: str, extra: str = "") -> str:
    """A document answering every section of the template, as the fill-template skill writes one."""
    t = templates.resolve(None, name)
    return f"# {name}\n\n" + "".join(f"## {s.title}\n\n{extra or 'Answered from the sources.'}\n\n" for s in t.sections)


class Starters(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(FAKE_GH)
        (bin_dir / "gh").chmod(0o755)
        (bin_dir / "factory").write_text(LANE)
        (bin_dir / "factory").chmod(0o755)
        self.log, prs = self.base / "gh.log", self.base / "prs.json"
        # gh pr list answers, in order: the merged-PRs source, Open the PR (none open yet), the landed PR the release reads
        prs.write_text(json.dumps([[], [], [{"number": 12, "url": "u", "state": "MERGED",
                                         "mergedAt": "2026-12-02T10:00:00Z"}]]))
        env = mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(self.base / "state" / "runs.db"),
                                           "GH_LOG": str(self.log), "GH_PRS": str(prs),
                                           "PATH": f"{bin_dir}:{ROOT / 'home/bin'}:{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        origin, self.repo = self.base / "origin.git", self.base / "repo"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(self.repo)], check=True, capture_output=True)
        for key, value in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
            git("config", key, value, cwd=self.repo)
        (self.repo / "app.py").write_text("print('hi')\n")
        (self.repo / "CHANGELOG.md").write_text("# Changelog\n\nEvery release, newest first.\n")
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "seed", cwd=self.repo)
        git("tag", "v1.0.0", cwd=self.repo)
        git("push", "-q", "origin", "main", "--tags", cwd=self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def new(self, starter: str) -> None:
        """`factory sdlc new` in the fresh repo, merged, then a branch of the run's own."""
        done = subprocess.run([FACTORY, "sdlc", "new", starter, "--from", starter], cwd=self.repo, capture_output=True,
                              text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        checked = subprocess.run([FACTORY, "sdlc", "check"], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", f"sdlc: {starter}", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        git("checkout", "-qb", f"{starter}-run", cwd=self.repo)

    def drive(self, starter: str, data: dict[str, str], write) -> runlog.Run:
        """Every step to the end, as the run skill drives it: agents by the stand-in, scripts and decisions here."""
        run = runlog.start("repo", str(self.repo), starter, data=data)
        with flow.at_ref(self.repo, "origin/main") as p:
            while True:
                nxt = flow.advance(p, runlog.get(run.id))
                if nxt["state"] == "done":
                    break
                step = nxt["step"]
                if step["kind"] == "agent":
                    began = flow.begin(p, run.id, step["id"])
                    self.assertTrue(began["ok"], began)
                    write(Path(began["out"]), began["context"])
                    self.assertTrue(flow.end(p, run.id, step["id"], "ok")["ok"])
                elif step["kind"] == "script":
                    done = flow.execute(p, run.id, step["id"])
                    self.assertTrue(done["ok"], (step["id"], done))
                else:
                    flow.answer(p, run.id, step["id"], "approved")
        return runlog.get(run.id)

    def test_release_notes_from_write_to_the_published_release(self):
        self.new("release-notes")
        notes = answered("release-notes")

        def write(out: Path, context: str) -> None:
            self.assertIn("(the template release-notes)", context)
            self.assertIn("pull requests merged since the latest release tag", context)
            (out / "notes.md").write_text(notes)

        run = self.drive("release-notes", {"tag": "v1.1.0"}, write)
        self.assertEqual((run.result, [s.step for s in run.steps]),
                         ("ok", ["write", "check", "approve", "changelog", "open-pr", "queue", "landed", "release"]))
        changelog = (self.repo / "CHANGELOG.md").read_text()
        self.assertTrue(changelog.startswith("# Changelog\n\nEvery release, newest first.\n\n# release-notes"))
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertTrue(any(c[:2] == ["pr", "create"] for c in calls))
        released = next(i for i, c in enumerate(calls) if c[:3] == ["release", "create", "v1.1.0"])
        self.assertEqual([c[:2] for c in calls[released + 1:]], [["pr", "view"], ["pr", "edit"]])  # the PR's record, to the end
        self.assertEqual(git("rev-parse", "origin/release-notes-run", cwd=self.repo),
                         git("rev-parse", "HEAD", cwd=self.repo))

    def test_architecture_doc_written_into_the_repo_and_kept_for_the_decision(self):
        self.new("architecture-doc")
        doc = answered("architecture")

        def write(out: Path, context: str) -> None:
            self.assertIn("(the template architecture)", context)
            target = next(line.split(": ", 1)[1].split(" (")[0] for line in context.splitlines()
                          if line.startswith("- write_to: "))
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            Path(target).write_text(doc)  # the skill writes it where write_to says, and keeps a copy
            (out / "architecture.md").write_text(doc)

        run = self.drive("architecture-doc", {}, write)
        self.assertEqual((run.result, [s.step for s in run.steps]), ("ok", ["write", "check", "approve", "open-pr"]))
        self.assertEqual((self.repo / "docs/architecture.md").read_text(), doc)
        left = {o["step"]: o for o in runlog.outputs(run.id)}
        self.assertEqual([f["path"] for f in left["write"]["files"]], ["docs/architecture.md"])
        self.assertEqual(left["write"]["files"][0]["kind"], "docs")


if __name__ == "__main__":
    unittest.main()
