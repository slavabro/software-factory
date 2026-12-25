"""Production as the factory reads it: [deploy], rollouts from a record, health from outside
(sfactory/deploy, docs/designs/deployments.md)."""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import tomledit  # noqa: E402
from sfactory.deploy import health, inventory, model, policy, records, releases, settings, write  # noqa: E402

FO = '''
[deploy]
record = "github-deployments"
order = ["production"]
[deploy.services]
api = {}
db = { data = true }
[deploy.environments.production]
url = "https://{machine}.example.ts.net"
health = { path = "/api/health", parts = "services" }
[deploy.environments.production.groups.canary]
replay_check = "enforce"
'''


def parse(text: str) -> settings.DeploySettings:
    return settings.parse(tomllib.loads(text).get("deploy"), "f.toml")


def joined(env: settings.Environment, name: str, machine: str = "", labels: tuple[str, ...] = (), since: str = "1"):
    return inventory.resolve(env, inventory.Entry(env.name, name, settings.Place("machine", {"machine": machine or name}),
                                                  labels, holder=machine or name, generation=1, since=since))


class SettingsTest(unittest.TestCase):
    def test_a_product_declares_its_environments_and_the_rules_every_instance_follows(self):
        d = parse(FO)
        env = d.environments[0]
        self.assertEqual((d.record, env.name, d.services, env.waves), ("github-deployments", "production",
                                                                       {"api": False, "db": True}, (("*",),)))
        inst = joined(env, "minipc")
        self.assertEqual((inst.key, inst.record_name, inst.url, inst.health.url, inst.places[0].machine),
                         ("production/minipc", "production/minipc", "https://minipc.example.ts.net",
                          "https://minipc.example.ts.net/api/health", "minipc"))
        self.assertFalse(parse("").declared)

    def test_a_group_sets_the_policy_of_the_instances_with_its_label(self):
        env = parse(FO).environments[0]
        self.assertEqual(joined(env, "a").replay_check, "report")
        self.assertEqual(joined(env, "b", labels=("canary",)).replay_check, "enforce")

    def test_waves_select_the_instances_there_are_when_a_rollout_starts(self):
        env = parse(FO.replace('[deploy.environments.production]\n',
                               '[deploy.environments.production]\nwaves = [["label:canary"], ["1"], ["50%"], ["*"]]\n')
                     ).environments[0]
        five = [joined(env, n, since=str(i), labels=("canary",) if n == "c" else ()) for i, n in enumerate("abcde")]
        self.assertEqual([[i.name for i in w] for w in settings.waves(env, five)], [["c"], ["a"], ["b", "d", "e"]])
        self.assertEqual([[i.name for i in w] for w in settings.waves(env, five[:1])], [["a"]])  # no canary: skipped
        self.assertEqual(settings.waves(env, []), [])

    def test_a_place_rule_admits_any_machine_or_pins_one(self):
        env = parse(FO).environments[0]
        self.assertTrue(env.admits(settings.Place("machine", {"machine": "anything"})))
        pinned = parse(FO.replace('[deploy.environments.production]\n', '[deploy.environments.production]\n'
                                  'places = [{ kind = "machine", machine = "minipc" }]\n')).environments[0]
        self.assertTrue(pinned.admits(settings.Place("machine", {"machine": "minipc"})))
        self.assertFalse(pinned.admits(settings.Place("machine", {"machine": "other"})))

    def test_the_delivery_settings_come_from_one_registry(self):
        d = parse(FO)
        env = d.environments[0]
        self.assertEqual((d.release, env.gate, env.soak_minutes, env.replay_check), ("merges", "auto", 30, "report"))
        self.assertEqual(settings.ENV_KEYS - {"waves", "places", "url", "health", "min_instances", "max_instances",
                                              "silent_after_minutes",
                                              "groups"}, {s.key for s in policy.at(policy.ENVIRONMENT)})
        self.assertEqual(settings.GROUP_KEYS, {s.key for s in policy.at(policy.GROUP)})
        for s in policy.SETTINGS:  # every setting says what it decides, and every option what it does
            self.assertTrue(s.label and s.question.endswith("?"), s.key)
            self.assertTrue(all(o.label and o.means for o in s.options) and (s.options or s.explains), s.key)
            self.assertEqual(s.check(s.default), s.default)
        self.assertEqual(policy.GATE.words("ask"), "Waits for your yes")
        self.assertEqual(policy.SOAK.words(45), "45 min")
        doc = (Path(__file__).resolve().parents[1] / "docs" / "designs" / "deployments.md").read_text()
        rows = {line.split("|")[1].strip(" `"): line for line in doc.splitlines() if line.startswith("| `")}
        for s in policy.SETTINGS:  # the design's table names every setting and every option the registry has
            self.assertIn(s.key, rows)
            for o in s.options:
                self.assertIn(f"`{o.value}`", rows[s.key], s.key)
        with self.assertRaises(ValueError):
            policy.GATE.check("maybe")
        with self.assertRaises(ValueError):
            policy.SOAK.check(-1)

    def test_how_long_a_check_may_take_and_when_an_instance_is_silent_are_the_persons(self):
        env = '[deploy.environments.production]\n'
        d = parse(FO.replace('parts = "services"', 'parts = "services", timeout_seconds = 90')
                  .replace(env, env + 'silent_after_minutes = 1\n'))
        self.assertEqual((d.environments[0].health.timeout_seconds, d.environments[0].silent_after_minutes), (90.0, 1))
        with self.assertRaises(settings.DeploySettingsError):
            parse(FO.replace(env, env + 'silent_after_minutes = 0\n'))

    def test_every_name_is_checked(self):
        env = '[deploy.environments.production]\n'
        for broken, words in ((FO.replace('order = ["production"]', 'order = ["staging"]'), "order"),
                              (FO.replace(env, env + 'places = [{ kind = "vm" }]\n'), "kind"),
                              (FO.replace(env, env + 'places = [{ kind = "kubernetes", machine = "m" }]\n'), "may name"),
                              (FO.replace('record = "github-deployments"', 'record = "s3"'), "record"),
                              (FO.replace(env, env + 'waves = [["no pe"]]\n'), "selector"),
                              (FO.replace(env, env + 'waves = [["150%"]]\n'), "selector"),
                              (FO.replace(env, env + 'waves = []\n'), "waves"),
                              (FO.replace(env, env + 'soak_minutes = true\n'), "soak_minutes"),
                              (FO.replace(env, env + 'gate = "maybe"\n'), "one of auto, ask"),
                              (FO.replace(env, env + 'min_instances = 3\nmax_instances = 2\n'), "more than max"),
                              (FO.replace('order = ["production"]', 'deployer = "polls"\norder = ["production"]'),
                               "unknown key deployer"),
                              (FO.replace('{machine}.example', '{host}.example'), "{host}"),
                              (FO.replace('url = "https://{machine}.example.ts.net"\n', ''), "give the environment a url"),
                              (FO.replace('path = "/api/health"', 'path = "api/health"'), "starting with /"),
                              (FO.replace('parts = "services"', 'expect = "abc"'), "HTTP status"),
                              (FO.replace('parts = "services"', 'timeout_seconds = 0'), "timeout_seconds"),
                              (FO.replace('replay_check = "enforce"', 'soak_minutes = 5'), "unknown key soak_minutes")):
            with self.assertRaises(settings.DeploySettingsError) as caught:
                parse(broken)
            self.assertIn(words, str(caught.exception), broken)


def status(state: str, at: str, says: str = "") -> dict:
    return {"state": state, "created_at": at, "description": says, "log_url": ""}


class PolicyWriteTest(unittest.TestCase):
    """A change to the delivery policy is written in place, read back by the reader every run uses."""

    TEXT = FO.replace("[deploy.environments.production]\n", "# how releases reach production\n"
                      '[deploy.environments.production]\ngate = "auto"     # auto | ask\n')

    def test_a_change_keeps_the_rest_of_the_file_and_says_what_it_means(self):
        new, changes = write.apply(self.TEXT, {"production.gate": "ask", "production.soak_minutes": "45",
                                               "release": "merges"})
        self.assertIn('gate = "ask"      # auto | ask\n', new)  # its comment kept, at its column
        self.assertIn("# how releases reach production", new)
        self.assertEqual(parse(new).environments[0].soak_minutes, 45)
        self.assertEqual([c.words() for c in changes], [
            {"where": "production", "setting": "Release gate", "before": "Ships by itself",
             "after": "Waits for your yes",
             "means": "a release waits until a person says yes, on the Desk or through the API",
             "field": "production.gate", "was": "auto"},
            {"where": "production", "setting": "Bake time", "before": "30 min", "after": "45 min",
             "means": policy.SOAK.explains, "field": "production.soak_minutes", "was": "30"}])
        self.assertEqual(write.apply(new, {"production.gate": "ask"}), (new, []))  # already so: nothing changes

    def test_a_group_keeps_its_own_value_only_while_it_differs(self):
        own, [c] = write.apply(self.TEXT, {"production/canary.gate": "ask"})
        self.assertEqual((c.where, c.after, parse(own).environments[0].group("canary").values),
                         ("production/canary", "ask", {"gate": "ask", "replay_check": "enforce"}))
        back, [c] = write.apply(own, {"production/canary.gate": ""})  # "": follows its environment again
        self.assertEqual((c.after, back), ("auto", self.TEXT))

    def test_a_change_that_cant_be_made_is_refused_with_why(self):
        for fields, words in (({"production.gate": "maybe"}, "one of auto, ask"),
                              ({"production.soak_minutes": "soon"}, "whole number"),
                              ({"production/canary.soak_minutes": "5"}, "not a setting that can be set there"),
                              ({"staging.gate": "ask"}, "no environment"),
                              ({"production.waves": "x"}, "not a setting")):
            with self.assertRaises(settings.DeploySettingsError) as caught:
                write.apply(self.TEXT, fields)
            self.assertIn(words, str(caught.exception), fields)


class TomlEditTest(unittest.TestCase):
    def test_one_key_is_set_added_or_removed_in_its_table(self):
        text = '[a]\nx = 1  # one\n\n[a.b]\ny = "z"\n'
        self.assertEqual(tomledit.set_key(text, ("a",), "x", 2), '[a]\nx = 2  # one\n\n[a.b]\ny = "z"\n')
        self.assertEqual(tomledit.set_key(text, ("a", "b"), "w", "v"), '[a]\nx = 1  # one\n\n[a.b]\ny = "z"\nw = "v"\n')
        self.assertEqual(tomledit.set_key(text, ("a",), "x", None), '[a]\n\n[a.b]\ny = "z"\n')
        self.assertEqual(tomledit.set_key(text, ("a",), "gone", None), text)

    def test_a_key_is_added_after_a_value_that_spans_lines_and_line_endings_are_kept(self):
        text = '[a]\nwaves = [\n  ["x"],\n]\n\n# the next table\n[b]\n'
        self.assertEqual(tomledit.set_key(text, ("a",), "gate", "ask"),
                         '[a]\nwaves = [\n  ["x"],\n]\ngate = "ask"\n\n# the next table\n[b]\n')
        crlf = '[a]\r\nx = 1\r\n'
        self.assertEqual(tomledit.set_key(crlf, ("a",), "x", 2), '[a]\r\nx = 2\r\n')
        self.assertEqual(tomledit.set_key(crlf, ("a",), "y", 3), '[a]\r\nx = 1\r\ny = 3\r\n')

    def test_what_cant_be_written_in_place_is_refused(self):
        with self.assertRaises(tomledit.TomlEditError):
            tomledit.set_key("[a]\nx = 1\n", ("b",), "x", 2)
        with self.assertRaises(tomledit.TomlEditError):  # spans lines: read back, it isn't what was asked
            tomledit.set_key("[a]\nx = [\n  1,\n]\n", ("a",), "x", 2)


class ReleasesTest(unittest.TestCase):
    def test_a_release_is_judged_by_the_one_verdict_and_kept_only_once_it_cannot_change(self):
        # How CI's runs make a verdict is merge/checks.py `judge` (tests/test_merge.py OneVerdictTests). What is
        # releases' own: the tip, and a commit CI still runs on, are read every time; a settled one below it once.
        asked = []

        def api(_root, *args, **_):
            asked.append(args[-1].split("/commits/")[1].split("/")[0])
            return {"check_runs": [{"name": "tests", "status": "completed", "conclusion": "failure", "id": 1}]}
        with mock.patch.object(releases.gh, "api", api), mock.patch.dict(releases._SETTLED, clear=True):
            for _ in range(2):
                self.assertEqual([releases._ci(Path("."), sha, releases.Policy(), tip) for sha, tip in
                                  (("tip", True), ("old", False))], ["failed", "failed"])
        self.assertEqual(asked, ["tip", "old", "tip"])
        self.assertEqual(set(releases.SOURCES), {o.value for o in policy.RELEASE.options})

    def test_the_releases_are_the_commits_main_moved_to_never_a_landed_branchs_own(self):
        # The lane lands a change already current with main by moving main to its head: that branch's own commits
        # are then on main's first-parent line too, and are none of them a release. A commit is one when no merged
        # pull request holds it, or it is the one its pull request merged as (a merge, a fast-forward, a squash).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)

            def git(*args: str) -> str:
                return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root,
                                      check=True, capture_output=True, text=True).stdout.strip()

            def commit(what: str) -> str:
                git("commit", "-q", "--allow-empty", "-m", what)
                return git("rev-parse", "HEAD")

            first = commit("first")
            git("checkout", "-q", "-b", "one")
            commit("one's own")
            git("checkout", "-q", "main")
            git("merge", "-q", "--no-ff", "-m", "Merge #1", "one")
            merge = git("rev-parse", "HEAD")
            build, fix = commit("#2 build"), commit("#2 review fix")  # #2 landed by moving main to its head
            direct = commit("pushed by hand")
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            pulls = {merge: [{"number": 1, "title": "One", "merged_at": "t", "merge_commit_sha": merge}],
                     build: [{"number": 2, "title": "Two", "merged_at": "t", "merge_commit_sha": fix}],
                     fix: [{"number": 2, "title": "Two", "merged_at": "t", "merge_commit_sha": fix}]}

            def api(_root, path, **_):
                if path.endswith("/pulls"):
                    return pulls.get(path.split("/commits/")[1].split("/")[0], [])
                return {"check_runs": []}

            with mock.patch.object(releases.gh, "api", api), mock.patch.dict(records._PRS, clear=True):
                got = releases.merges(root, "main", releases.Policy())  # none passed and none runs: the whole line
                self.assertEqual([(r.version, r.pr) for r in got], [(direct, None), (fix, 2), (merge, 1), (first, None)])

    def test_the_releases_are_read_down_to_the_newest_that_passed_and_to_what_runs_however_far(self):
        # What delivery decides by: the newest release that passed CI, and where each running version is (it never
        # goes back). The line is read down to both, however many commits that is, and no further.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)

            def git(*args: str) -> str:
                return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root,
                                      check=True, capture_output=True, text=True).stdout.strip()

            line = []
            for n in range(40):
                git("commit", "-q", "--allow-empty", "-m", f"c{n}")
                line.append(git("rev-parse", "HEAD"))
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            newest = line[::-1]
            passed = {line[3]}
            asked = []

            def api(_root, path, **_):
                if path.endswith("/pulls"):
                    return []
                sha = path.split("/commits/")[1].split("/")[0]
                asked.append(sha)
                ok = sha in passed
                return {"check_runs": [{"name": "ci", "status": "completed", "conclusion": "success" if ok else "failure",
                                        "head_sha": sha, "app": {"slug": "github-actions"}}]}

            with mock.patch.object(releases.gh, "api", api), mock.patch.dict(records._PRS, clear=True):
                got = [r.version for r in releases.merges(root, "main", releases.Policy())]
                self.assertEqual(got, newest[:37])  # down to the one that passed, 36 below the tip
                got = [r.version for r in releases.merges(root, "main", releases.Policy(), running=(line[30],))]
                self.assertEqual(got, newest[:10])  # down to what runs: an older pass would be going back
                got = [r.version for r in releases.merges(root, "main", releases.Policy(), running=(line[1],))]
                self.assertEqual(got, newest[:39])  # past the pass, down to what runs


class RecordTest(unittest.TestCase):
    DEPLOYMENT = {"id": 1, "sha": "0fbb863247605e2e050c7a930b71d68791fc8200", "created_at": "2026-12-05T11:40:58Z"}

    def test_a_deployment_and_its_statuses_are_a_rollout(self):
        r = records.rollout_of(self.DEPLOYMENT, [status("success", "2026-12-05T11:51:45Z", "verified by smoke")],
                               (206, "chore: the project is its repository"))
        self.assertEqual((r.release, r.outcome, r.took(), r.says), ("#206", "deployed", 647.0, "verified by smoke"))
        self.assertEqual(model.running([r]), r)

    def test_steps_the_deployer_reports_become_progress(self):
        newest_first = [status("failure", "2026-12-05T11:50:00Z", "replay check failed"),
                        status("in_progress", "2026-12-05T11:45:00Z", "Replay check"),
                        status("in_progress", "2026-12-05T11:41:00Z", "Build")]
        r = records.rollout_of(self.DEPLOYMENT, newest_first, None)
        self.assertEqual([(s.name, s.state, s.seconds) for s in r.steps],
                         [("Build", "passed", 240.0), ("Replay check", "failed", 300.0)])
        self.assertEqual((r.outcome, r.release), ("failed", "0fbb863"))
        running = records.rollout_of(self.DEPLOYMENT, newest_first[1:], None)
        self.assertEqual((running.outcome, running.steps[-1].state), ("running", "running"))

    def test_rollouts_are_read_down_to_the_one_that_runs_however_many_failed_after_it(self):
        failed = [{"id": n, "sha": f"{n:040d}", "created_at": "2026-12-05T11:40:58Z"} for n in range(1000, 1130)]
        line = [*failed, {"id": 7, "sha": "7" * 40, "created_at": "2026-12-01T10:00:00Z"},
                *({"id": n, "sha": "8" * 40, "created_at": "2026-11-01T10:00:00Z"} for n in range(200, 300))]
        asked = []

        def api(root, path, **kw):
            asked.append(path)
            if "/statuses" in path:
                deployment = int(path.split("/deployments/")[1].split("/")[0])
                return [status("success" if deployment < 1000 else "failure", "2026-12-05T11:51:45Z")]
            page = int(path.rsplit("page=", 1)[1])
            return line[(page - 1) * 100:page * 100]
        with mock.patch.object(records.gh, "api", api), mock.patch.object(records, "pr_of", lambda root, sha: None):
            got = records.github_deployments(Path("."), "production", until=model.through_running)
            self.assertEqual((len(got), model.running(got).id), (200, "7"))  # whole pages, past any count in the code
            self.assertFalse(any("page=3" in a for a in asked))  # no further than the page with what runs
            back = records.github_deployments(Path("."), "production", until=model.through_previous)
            self.assertEqual(model.previous(back).id, "200")  # and what a rollback goes back to
            self.assertEqual(len(records.github_deployments(Path("."), "production")), 231)  # no `until`: every one

    def test_a_history_read_goes_past_a_release_rolled_back_twice_to_the_one_before(self):
        def r(version, outcome):
            return model.Rollout(version * 7, "2026-12-05T10:00:00+00:00", outcome)
        # newest first: 1 came back by a rollback from 2, which had replaced 1, which had replaced 0
        line = [r("1", "deployed"), r("2", "superseded"), r("1", "superseded"), r("0", "superseded"),
                r("9", "superseded")]
        read = next(line[:n] for n in range(1, len(line) + 1) if model.through_previous(line[:n]))
        self.assertEqual(model.previous(read).version, "0" * 7)  # back, never forward to what was rolled back
        self.assertFalse(model.through_previous(line[:2]))  # 2 alone is not yet known to be before 1 came
        self.assertTrue(model.through_running(line[:1]))

    def test_a_replaced_release_keeps_when_it_was_deployed(self):
        r = records.rollout_of(self.DEPLOYMENT, [status("inactive", "2026-12-06T09:00:00Z"),
                                                 status("success", "2026-12-05T11:51:45Z")], None)
        self.assertEqual((r.outcome, r.took()), ("superseded", 647.0))


class HealthTest(unittest.TestCase):
    def serve(self, code: int, body: dict) -> str:
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/health"

    def test_an_untrusted_certificate_is_down_saying_so_and_https_uses_the_shared_trust(self):
        import ssl
        import urllib.error
        from unittest import mock

        from sfactory import tls
        from sfactory.deploy import health

        seen = {}

        def refuse(req, timeout, context):
            seen["context"] = context
            raise urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))

        with mock.patch.object(health.urllib.request, "urlopen", side_effect=refuse):
            got = health.probe(settings.HealthProbe("https://app.example/health"))
        self.assertEqual(got.state, "down")
        self.assertIn("certificate isn't trusted", got.says)
        self.assertIs(seen["context"], tls.context())
        self.assertTrue(tls.context().get_ca_certs())  # some authority is trusted, even on a Python shipped with none

    def test_health_is_read_from_the_products_own_words(self):
        ok = health.probe(settings.HealthProbe(self.serve(200, {"status": "healthy", "services": {
            "database": {"status": "connected"}, "worker": {"status": "connected"}}}), parts="services"))
        self.assertEqual((ok.state, ok.parts), ("healthy", {"database": "healthy", "worker": "healthy"}))
        soso = health.probe(settings.HealthProbe(self.serve(200, {"status": "healthy", "services": {
            "worker": {"status": "disconnected"}}}), parts="services"))
        self.assertEqual((soso.state, soso.says), ("degraded", "worker: disconnected"))  # its own word
        down = health.probe(settings.HealthProbe(self.serve(503, {"status": "unhealthy"})))
        self.assertEqual((down.state, down.says), ("down", "answered 503 (expected 200)"))
        odd = health.probe(settings.HealthProbe(self.serve(200, {"status": "starting"})))
        self.assertEqual((odd.state, odd.says), ("unknown", "it says 'starting'"))  # never guessed as down
        missing = health.probe(settings.HealthProbe(self.serve(200, {"status": "healthy"}), parts="services"))
        self.assertEqual(missing.state, "unknown")  # it describes services and has none: not healthy
        gone = health.probe(settings.HealthProbe("http://127.0.0.1:9/health", timeout_seconds=1))
        self.assertEqual(gone.state, "down")
        self.assertIn("not answering", gone.says)


if __name__ == "__main__":
    unittest.main()
