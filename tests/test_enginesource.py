"""The deploy source (sfactory/enginesource.py): where the engine's code comes from and which commit ships.

Every kind of source keeps one contract (`SourceContract`), and a new kind in `SOURCES` is one more subclass here. The
tests use real git repositories in a temp folder and never the network."""

import subprocess
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import enginesource as es  # noqa: E402


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          check=True, capture_output=True, text=True)
    return done.stdout.strip()


def commit(repo: Path, name: str, text: str) -> str:
    (repo / name).write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", f"{name}: {text}")
    return git(repo, "rev-parse", "HEAD")


class Repos(unittest.TestCase):
    """`self.remote` is the shared repo on its default branch (main); each test makes the source it checks."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        self.remote = self.tmp / "remote"
        self.remote.mkdir()
        git(self.remote, "init", "-q", "-b", "main")
        self.first = commit(self.remote, "a.txt", "one")


class SourceContract:
    """What every source keeps. A subclass says how to make one (`make`), and how a newer commit reaches it."""

    def make(self) -> es.Source:
        raise NotImplementedError

    def advance(self, name: str, text: str) -> str:
        """A new commit merged to the default branch: its id."""
        raise NotImplementedError

    def test_it_reads_the_newest_commit_of_the_branch(self):
        src = self.make()
        src.refresh()
        self.assertEqual(src.head(), self.first)
        self.assertEqual(src.branch(), "main")

    def test_a_tree_is_at_exactly_the_commit_asked_for(self):
        src = self.make()
        src.refresh()
        tree = src.place(src.head())
        self.assertEqual(git(tree, "rev-parse", "HEAD"), self.first)
        self.assertTrue((tree / "a.txt").is_file())

    def test_a_commit_it_cannot_put_the_tree_at_is_refused_with_a_reason(self):
        src = self.make()
        src.refresh()
        with self.assertRaises(es.SourceError):
            src.place("0" * 40)

    def test_unfit_is_a_sentence_or_empty(self):
        src = self.make()
        src.refresh()
        self.assertIsInstance(src.unfit(), str)


class OriginCloneTest(Repos, SourceContract):
    def make(self) -> es.Source:
        return es.OriginClone(self.tmp / "clone", str(self.remote))

    def advance(self, name, text):
        return commit(self.remote, name, text)

    def test_it_is_cloned_on_the_first_refresh_and_follows_the_branch_after(self):
        src = self.make()
        self.assertIsNone(src.head())  # nothing is cloned before the first refresh
        src.refresh()
        newer = self.advance("b.txt", "two")
        self.assertEqual(src.head(), self.first)  # reads never fetch
        src.refresh()
        self.assertEqual(src.head(), newer)
        self.assertEqual(git(src.root, "rev-parse", "HEAD"), newer)  # the tree follows what was fetched
        self.assertTrue((src.root / "b.txt").is_file())

    def test_it_is_never_unfit_and_a_stray_file_in_it_is_cleaned_before_a_deploy(self):
        src = self.make()
        src.refresh()
        (src.root / "stray.py").write_text("x")
        (src.root / "a.txt").write_text("edited")
        self.assertEqual(src.unfit(), "")
        tree = src.place(self.first)
        self.assertFalse((tree / "stray.py").exists())
        self.assertEqual((tree / "a.txt").read_text(), "one")

    def test_an_older_commit_can_be_put_back_and_the_next_refresh_moves_forward_again(self):
        src = self.make()
        src.refresh()
        newer = self.advance("b.txt", "two")
        src.refresh()
        src.place(self.first)
        self.assertEqual(git(src.root, "rev-parse", "HEAD"), self.first)
        src.refresh()
        self.assertEqual(git(src.root, "rev-parse", "HEAD"), newer)

    def test_a_clone_of_another_repo_is_refused_never_overwritten(self):
        src = self.make()
        src.refresh()
        other = es.OriginClone(src.root, str(self.tmp / "elsewhere"))
        with self.assertRaises(es.SourceError) as caught:
            other.refresh()
        self.assertIn("remove the folder", str(caught.exception))

    def test_a_folder_that_is_not_a_clone_is_refused_never_used(self):
        folder = self.tmp / "clone"
        folder.mkdir()
        (folder / "mine.txt").write_text("someone's file")
        with self.assertRaises(es.SourceError):
            es.OriginClone(folder, str(self.remote)).refresh()
        self.assertTrue((folder / "mine.txt").exists())

    def test_an_unreachable_origin_says_so(self):
        with self.assertRaises(es.SourceError) as caught:
            es.OriginClone(self.tmp / "c2", str(self.tmp / "nowhere")).refresh()
        self.assertIn("failed", str(caught.exception))

    def test_a_named_branch_is_the_one_that_ships(self):
        git(self.remote, "checkout", "-q", "-b", "release")
        on_release = commit(self.remote, "r.txt", "r")
        git(self.remote, "checkout", "-q", "main")
        src = es.OriginClone(self.tmp / "clone", str(self.remote), "release")
        src.refresh()
        self.assertEqual((src.branch(), src.head()), ("release", on_release))


class CheckoutTest(Repos, SourceContract):
    def make(self) -> es.Source:
        work = self.tmp / "work"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(work)], check=True, capture_output=True)
        self.work = work
        return es.Checkout(work)

    def advance(self, name, text):
        return commit(self.work, name, text)

    def test_it_is_never_fetched_or_moved(self):
        src = self.make()
        self.advance("b.txt", "unpushed")  # a commit only on the person's machine
        before = git(src.root, "rev-parse", "HEAD")
        src.refresh()
        src.follow()
        self.assertEqual(git(src.root, "rev-parse", "HEAD"), before)

    def test_a_branch_or_unmerged_commits_are_unfit(self):
        src = self.make()
        self.assertEqual(src.unfit(), "")
        git(src.root, "checkout", "-q", "-b", "topic")
        self.assertIn("is on topic, not main", src.unfit())
        git(src.root, "checkout", "-q", "main")
        self.advance("b.txt", "unpushed")
        self.assertIn("has commits origin/main does not", src.unfit())

    def test_it_only_deploys_the_commit_it_is_at(self):
        src = self.make()
        with self.assertRaises(es.SourceError):
            src.place(self.first[:-1] + ("0" if self.first[-1] != "0" else "1"))


@dataclass
class Rel:
    version: str
    ci: str


class NewestTest(Repos):
    """Which commit ships: the newest that passed CI, never older than what runs, and only when it is a new build."""

    def setUp(self):
        super().setUp()
        self.src = es.OriginClone(self.tmp / "clone", str(self.remote))
        self.src.refresh()
        self.cfg = es.Config()
        self.builds = {}
        self.asked = 0

    def newest(self, listed, running=None, running_build=None, cfg=None):
        def build_of(root, commit):
            return self.builds.get(commit, "b-" + commit[:7])

        def releases(root, branch, gate, limit):
            self.asked += 1
            return listed
        return es.newest(self.src, cfg or self.cfg, running, running_build, build_of, releases, lambda root: "Checks")

    def merged(self, name, text):
        sha = commit(self.remote, name, text)
        self.src.refresh()
        return sha

    def test_the_newest_merge_that_passed_ci_ships(self):
        second, third = self.merged("b", "2"), self.merged("c", "3")
        listed = [Rel(third, "running"), Rel(second, "passed"), Rel(self.first, "passed")]
        self.assertEqual(self.newest(listed, running=self.first, running_build="b-old"), es.Pick(second))

    def test_ci_still_running_is_quiet_and_nothing_passing_is_said_but_not_notable(self):
        second = self.merged("b", "2")
        got = self.newest([Rel(second, "running")], running=self.first)
        self.assertEqual((got.commit, got.notable), (None, False))
        self.assertIn("passed CI", got.why)

    def test_a_merge_whose_ci_failed_is_never_shipped(self):
        second = self.merged("b", "2")
        self.assertIsNone(self.newest([Rel(second, "failed"), Rel(self.first, "passed")], running=self.first).commit)

    def test_what_already_runs_is_quiet_and_asks_github_nothing(self):
        self.assertEqual(self.newest([Rel(self.first, "passed")], running=self.first), es.Pick())
        self.assertEqual(self.asked, 0)  # the branch is what runs: no CI is read, however often this is asked

    def test_delivery_never_goes_back_to_an_older_release(self):
        second = self.merged("b", "2")
        self.assertEqual(self.newest([Rel(self.first, "passed")], running=second), es.Pick())

    def test_a_merge_that_changes_no_file_the_worker_runs_is_the_same_build(self):
        second = self.merged("docs", "2")
        self.builds[second] = "same"
        self.assertEqual(self.newest([Rel(second, "passed")], running=self.first, running_build="same"), es.Pick())

    def test_ci_none_ships_the_branch_head_whatever_ci_says(self):
        second = self.merged("b", "2")
        got = self.newest([], running=self.first, running_build="old", cfg=es.Config(ci="none"))
        self.assertEqual(got, es.Pick(second))
        self.assertEqual(self.asked, 0)

    def test_an_unreadable_ci_is_notable_and_never_ships(self):
        self.merged("b", "2")

        def broken(root, branch, gate, limit):
            raise RuntimeError("gh: not logged in")
        got = es.newest(self.src, self.cfg, self.first, "old", lambda r, c: "x", broken, lambda root: "")
        self.assertEqual((got.commit, got.notable), (None, True))
        self.assertIn("not logged in", got.why)

    def test_a_rewritten_history_is_notable_and_never_guessed_at(self):
        second = self.merged("b", "2")
        git(self.remote, "reset", "-q", "--hard", self.first)  # a force-push: the running commit is gone from the branch
        rewritten = commit(self.remote, "z", "rewritten")
        self.src.refresh()
        got = self.newest([Rel(rewritten, "passed")], running=second, running_build="old")
        self.assertEqual((got.commit, got.notable), (None, True))
        self.assertIn("deploy once by hand", got.why)
        self.assertIn("unmerged branch", got.why)

    def test_a_running_commit_that_is_in_no_history_here_is_notable(self):
        self.merged("b", "2")
        got = self.newest([Rel(self.src.head(), "passed")], running="f" * 40, running_build="old")
        self.assertEqual((got.commit, got.notable), (None, True))

    def test_a_person_checkout_is_not_asked_about_ci(self):
        work = self.tmp / "work"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(work)], check=True, capture_output=True)
        head = commit(work, "b", "2")
        got = es.newest(es.Checkout(work), es.Config(source="checkout"), self.first, "old", lambda r, c: "new", None, None)
        self.assertEqual(got, es.Pick(head))

    def test_only_commits_of_the_branch_are_ever_put_in_the_tree(self):
        git(self.remote, "checkout", "-q", "-b", "side")
        side = commit(self.remote, "s", "unmerged work")
        git(self.remote, "checkout", "-q", "main")
        self.src.refresh()
        git(self.src.root, "fetch", "-q", "origin", "side")  # the object is there, but not on the branch that ships
        with self.assertRaises(es.SourceError) as caught:
            self.src.place(side)
        self.assertIn("only merged code", str(caught.exception))


class CloneIsAtomicTest(Repos):
    def test_a_failed_clone_leaves_nothing_a_later_run_could_mistake_for_a_clone(self):
        target = self.tmp / "clone"
        with self.assertRaises(es.SourceError):
            es.OriginClone(target, str(self.tmp / "nowhere")).refresh()
        self.assertFalse(target.exists())
        self.assertFalse((self.tmp / "clone.partial").exists())

    def test_a_half_made_partial_from_a_killed_run_is_replaced(self):
        (self.tmp / "clone.partial").mkdir()
        (self.tmp / "clone.partial" / "junk").write_text("x")
        src = es.OriginClone(self.tmp / "clone", str(self.remote))
        src.refresh()
        self.assertEqual(src.head(), self.first)
        self.assertFalse((self.tmp / "clone.partial").exists())


class ConfigTest(unittest.TestCase):
    def test_absent_is_the_defaults_and_writes_nothing(self):
        self.assertEqual(es.parse(""), es.Config())
        self.assertEqual(es.render(es.Config()), "")

    def test_it_round_trips_and_keeps_only_what_differs_from_the_defaults(self):
        cfg = es.parse('from = "checkout"\nci = "none"\nwhen = "behind"\npath = "~/Dev/x"\n')
        self.assertEqual(es.parse(es.render(cfg)), cfg)
        self.assertEqual(es.render(es.parse('ci = "gate"\n')), "")

    def test_a_key_or_value_it_does_not_know_is_refused_saying_what_is_allowed(self):
        for text, said in (('mode = "x"', "not a setting"), ('ci = "maybe"', "one of gate, none"),
                           ('from = "ftp"', "one of origin, checkout"), ("ci = 3", "must be text"), ("= nope", "TOML")):
            with self.assertRaises(es.SourceError) as caught:
                es.parse(text)
            self.assertIn(said, str(caught.exception))

    def test_setting_one_key_keeps_the_others(self):
        before = es.parse('ci = "none"\n')
        after = es.with_changes(before, {"when": "behind"})
        self.assertEqual((after.ci, after.when), ("none", "behind"))
        with self.assertRaises(es.SourceError):
            es.with_changes(before, {"when": "never"})

    def test_every_kind_the_file_allows_has_a_source_and_builds_from_the_config(self):
        self.assertEqual(set(es.SOURCES), set(es.FROM))
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(tmp)]))
        self.assertIsInstance(es.make(es.Config(source="checkout"), tmp, tmp / "c"), es.Checkout)
        self.assertEqual(es.make(es.Config(source="checkout", path=str(tmp / "mine")), tmp, tmp / "c").root, tmp / "mine")
        origin = es.make(es.Config(url="git@example.com:o/r.git"), tmp, tmp / "c")
        self.assertEqual((origin.root, origin.url), (tmp / "c", "git@example.com:o/r.git"))

    def test_an_origin_without_a_url_or_an_installed_origin_says_what_to_set(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(tmp)]))
        with self.assertRaises(es.SourceError) as caught:
            es.make(es.Config(), tmp, tmp / "c")
        self.assertIn("url", str(caught.exception))

    def test_an_empty_value_puts_a_key_back_to_its_default(self):
        cfg = es.parse('ci = "none"\nbranch = "release"\n')
        back = es.with_changes(cfg, {"ci": "", "branch": ""})
        self.assertEqual(back, es.Config())
        self.assertEqual(es.render(back), "")


if __name__ == "__main__":
    unittest.main()
