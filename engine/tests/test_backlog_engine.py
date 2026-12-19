"""A project's tasks, end to end in the engine (docs/designs/backlog.md): actions start the factory's light flows
against a real local Temporal server, the real worker and activities, and a stand-in tracker the project's own
commands keep in a file (the `commands` adapter, so the steps' subprocesses share it). A new task is created; Run ▸
starts a flow, the card sits in its stage and waits for a person; an approval never closes the task. The feed reads a
change made in the tracker itself. The Desk shows the board, the details, the confirm page, the form and the
settings, all from the same service."""

from __future__ import annotations

import asyncio
import contextlib
import html
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import uuid
from functools import partial
from pathlib import Path
from unittest import mock

from temporalio.client import Client

from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
from engine import feeds, actions, api, backlog, ops
from engine import reports as engine_reports
from engine.activities import flows as flow_acts
from engine.cli import COMMANDS, parser
from engine.factory import report_model, report_page, runlog
from engine.factory import board as factory_board
from engine.factory import tasks_form, tasks_port
from engine.factory import install
from engine.factory import tasks_store
from engine.settings import NAMESPACE, EngineSettings
from engine.worker import make_worker
from tests.repo_fixture import git
from tests.test_desk import Isolated, Served

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from tracker_standins import COMMANDS_SCRIPT  # noqa: E402

PROJECT = "local/demo"
OPS = ("tasks", "get", "create", "update", "changes", "buckets", "setup")


# the drafting agent's stand-in: it keeps the prompt it was given and writes a draft, shorter when asked again
DRAFTER = """
import json, re, sys
from pathlib import Path
prompt = sys.argv[1]
out = Path(re.search(r"for the person who decides\) in (.+?); repo", prompt).group(1))
(out / "prompt.txt").write_text(prompt)
title = "Filter, smaller" if "make it smaller" in prompt else "Filter the backlog"
(out / "draft.json").write_text(json.dumps({"title": title, "body": "**Problem.** No filter.", "kind": "feature",
                                            "bucket": "M1", "priority": "P2", "size": "S"}))
"""


def make_backlog_repo(base: Path) -> Path:
    origin, repo = base / "origin.git", base / "demo"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=base)
    git("init", "-q", "-b", "main", str(repo), cwd=base)
    for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git("config", key, value, cwd=repo)
    script, db = base / "tracker.py", base / "tracker.json"
    script.write_text(COMMANDS_SCRIPT)
    drafter = base / "drafter.py"
    drafter.write_text(DRAFTER)
    commands = "\n".join(f'{op} = {json.dumps(f"{sys.executable} {script} {op} {db}")}' for op in OPS)
    (repo / ".factory.toml").write_text(f'\n[agent]\ncommand = {json.dumps([sys.executable, str(drafter), "{{prompt}}"])}\n')
    (repo / ".factory/processes").mkdir(parents=True)
    (repo / ".factory/processes/qa.json").write_text(json.dumps({
        "name": "QA", "runs_in": ["engine"], "triggers": [{"manual": True}],
        "steps": [{"id": "check", "block": "factory:verify"}]}))
    # a light variant of the main flow with a stage of its own: a flow the factory never heard of
    (repo / ".factory/processes/triage.json").write_text(json.dumps({
        "name": "Triage", "extends": "feature-delivery", "patch": {
            "skip": ["design", "review", "look-plan", "build", "docs", "verify", "look", "complete", "gate", "look-again", "open-pr",
                     "name-in-pr", "report", "report-merge", "approve-merge", "release", "merge-gate", "merge", "watch"],
            "set": {"approve": {"stage": "Triage", "description": "You decide", "exits": {"rejected": "end"}}}}}))
    (repo / ".factory/tasks.toml").write_text(f'''
[tracker]
kind = "commands"
name = "Stand-in"
can = ["parent", "blocked_by"]

[tracker.commands]
{commands}

[buckets]
order = ["Now", "M1"]

[[kinds]]
id = "feature"
department = "engineering"

[[kinds]]
id = "quality"
department = "quality"

[[kinds]]
id = "product"
department = "product"
''')
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("remote", "add", "origin", str(origin), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    return repo


class BacklogEngineTest(unittest.IsolatedAsyncioTestCase, Isolated, Served):
    async def asyncSetUp(self):
        self.base = self.isolate(self).resolve()
        self.env = await local_env(namespace=NAMESPACE, data_converter=data_converter())
        self.addAsyncCleanup(self.env.shutdown)
        self.client: Client = self.env.client
        self.repo = make_backlog_repo(self.base)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nunattended = true\n')
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        (bin_dir / "factory").symlink_to(ROOT / "home" / "bin" / "factory")  # what the task blocks run
        env = mock.patch.dict(os.environ, {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "FACTORY_ENGINE_CONFIG": str(install.SETTINGS),
            "FACTORY_ENGINE_STATE": str(self.base / "state"), "FACTORY_RUNS_DB": str(self.base / "runs.db"),
            "FACTORY_TASKS_DB": str(self.base / "tasks.db")})
        env.start()
        self.addCleanup(env.stop)
        host, port = self.client.service_client.config.target_host.rsplit(":", 1)  # the Desk starts runs here too
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="UTC", unattended=True, server_host=host,
                                       server_port=int(port))
        self.build = f"test-{uuid.uuid4().hex[:8]}"
        self.worker = make_worker(self.client, self.settings, build=self.build)

    async def test_start_runs_the_bound_flow_on_every_face_and_offers_no_other(self):
        """#322: every kind runs the main flow or its department's variant; a kind bound to a flow that is not there
        gets no Start button and no other flow in its place."""
        async with self.worker:
            await self.current()
            keys = {}
            for kind in ("feature", "quality", "product"):
                made = await actions.act(self.client, self.settings, PROJECT, "task.create",
                                         given={"title": f"A {kind} task", "kind": kind})
                self.assertEqual((await self.result(made.workflow_id))["state"], "ok")
            for t in tasks_store.TaskStore().tasks(PROJECT):
                keys[t.kind] = t.key
            want = {"feature": "feature-delivery", "quality": "quality-fix", "product": "feature-delivery"}
            for kind, flow in want.items():
                with self.subTest(kind):
                    plan = actions.plan(self.settings, PROJECT, "task.start", keys[kind])
                    self.assertEqual(plan.flow, flow)  # this stand-in project has no gate: that is its own refusal
            self.serve(self, self.settings)
            self.sign_in()
            drawer = self.get(f"/backlog?project={PROJECT}&task={keys['product']}")[2]
            self.assertIn(">Start · Feature delivery<", drawer)
            self.assertIn("flow=feature-delivery", drawer)
            page = self.get(f"/backlog?project={PROJECT}")[2]
            for kind, flow in want.items():
                with self.subTest(f"drag {kind}"):
                    card = re.search(rf'<article [^>]*data-key="{keys[kind]}"[^>]*>', page).group()
                    self.assertIn(f"flow={flow}", card)
                    self.assertIn('data-start-column="stage:Design"', card)
            (self.repo / ".factory/actions.toml").write_text('[task.start]\nproduct = "decide"\n')
            git("add", "-A", cwd=self.repo)
            git("commit", "-qm", "bind", cwd=self.repo)
            git("push", "-q", "origin", "main", cwd=self.repo)
            page = self.get(f"/backlog?project={PROJECT}")[2]
            card = re.search(rf'<article [^>]*data-key="{keys["product"]}"[^>]*>', page).group()
            self.assertNotIn("data-start", card)
            drawer = self.get(f"/backlog?project={PROJECT}&task={keys['product']}")[2]
            self.assertNotIn(">Start ·", drawer)
            self.assertIn("flow is not one of the project", drawer)  # it says why there is no button
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = await COMMANDS["task"](self.client, self.settings, parser().parse_args(
                    ["task", "act", "--project", PROJECT, "--action", "task.start", "--task", keys["product"], "--json"]))
            self.assertEqual(code, 1, out.getvalue())
            self.assertIn("has no flow `decide`", out.getvalue())
            self.assertEqual(tasks_store.TaskStore().get(PROJECT, keys["product"]).status, "open")  # nothing changed

    async def current(self) -> None:
        args = parser().parse_args(["set-current", "--build-id", self.build])
        for _ in range(50):
            try:
                await COMMANDS["set-current"](self.client, self.settings, args)
                return
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.2)
        self.fail("the worker's build never became current")

    async def result(self, workflow_id: str) -> dict:
        res = await asyncio.wait_for(self.client.get_workflow_handle(workflow_id).result(), timeout=120)
        return res.model_dump() if hasattr(res, "model_dump") else dict(res)

    def card(self, key: str):
        return backlog.board(self.settings, PROJECT, factory_board.Filters(days=365)).board.card(key)

    async def test_a_task_is_created_approved_by_flows_and_stays_open_and_the_desk_shows_each_step(self):
        refused = actions.plan(self.settings, PROJECT, "task.create", given={"kind": "feature"})
        self.assertEqual(refused.refused, "Title is required")
        self.assertTrue(refused.light and not refused.spends)
        self.assertEqual((refused.flow, refused.steps), ("task-apply", ("Apply the change to the tracker",)))
        with self.assertRaisesRegex(ops.OpError, "no action `task.fly`"):
            actions.plan(self.settings, PROJECT, "task.fly")
        async with self.worker:
            await self.current()
            made = await actions.act(self.client, self.settings, PROJECT, "task.create",
                                     given={"title": "Feeds push and pull", "kind": "feature", "bucket": "M1"})
            done = await self.result(made.workflow_id)
            self.assertEqual(done["state"], "ok", done)
            [task] = tasks_store.TaskStore().tasks(PROJECT)
            self.assertEqual((task.title, task.kind, task.bucket, task.status), ("Feeds push and pull", "feature",
                                                                                  "M1", "open"))
            self.assertEqual(self.card(task.key).column, "open")
            # Run ▸ Triage, from the CLI through the one table (engine/api.py): a light flow (no worktree), the card
            # in its stage, waiting for a person
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = await COMMANDS["task"](self.client, self.settings, parser().parse_args(
                    ["task", "act", "--project", PROJECT, "--action", "task.start", "--task", task.key, "--flow", "triage", "--json"]))
            self.assertEqual(code, 0, out.getvalue())
            waiting = await self.result(json.loads(out.getvalue())["workflow"])
            self.assertEqual(waiting["state"], "waiting", waiting)
            c = self.card(task.key)
            self.assertEqual((c.column, c.waits, c.run.flow_name), ("stage:Triage", True, "Triage"))
            self.assertEqual(tasks_store.TaskStore().get(PROJECT, task.key).status, "in_progress")
            again = actions.plan(self.settings, PROJECT, "task.start", task.key, flow="triage")
            self.assertIn("Triage is running on", again.refused)  # by its name; the run is linked, never its id
            self.assertEqual(again.running.process, "triage")
            # the API's reads and an action's preview: the same service, as JSON
            ctx = api.Ctx(self.settings, "cli", lambda op: self.fail("a read needs no engine"))
            entry, values, _ = api.match("GET", f"/projects/{PROJECT}/backlog")
            shown = api.run(entry, ctx, values | {"view": "list"})
            self.assertIn(task.key, json.dumps(shown))
            entry, values, _ = api.match("GET", f"/projects/{PROJECT}/tasks/{task.key}")
            self.assertEqual(api.run(entry, ctx, values)["title"], "Feeds push and pull")
            entry, values, preview = api.match("POST", f"/projects/{PROJECT}/act/preview")
            said = api.run(entry, ctx, values | {"act": "task.start", "task": task.key, "flow": "triage"}, preview)
            self.assertIn("Triage is running on", said["refused"])
            with self.assertRaises(api.Refused):
                api.perform(api.ACTIONS["act"], ctx, {"project": PROJECT, "act": "task.start", "task": task.key, "flow": "triage"})
            entry, values, _ = api.match("GET", f"/projects/{PROJECT}/settings/tasks")
            self.assertEqual(api.run(entry, ctx, values)["project"], PROJECT)
            # the Desk: the board, its details expanded, Run's confirm page, the new-task form, the settings
            self.serve(self, self.settings)
            self.sign_in()
            status, _, page = self.get(f"/backlog?project={PROJECT}")
            self.assertEqual(status, 200, page)
            self.assertIn("Feeds push and pull", page)
            self.assertIn(">Triage<", page)
            self.assertIn("Waits for you", page)
            status, _, page = self.get(f"/backlog?project={PROJECT}&task={task.key}&expand=1")
            self.assertEqual(status, 200, page)
            self.assertIn('class="drawer is-open wide"', page)
            self.assertIn("Answer it in the inbox", page)
            for view in ("list", "plan"):
                self.assertEqual(self.get(f"/backlog?project={PROJECT}&view={view}")[0], 200)
            status, _, page = self.get(f"/backlog?project={PROJECT}&in_flow=1")  # a slice says so, and the way out
            self.assertEqual(status, 200, page)
            self.assertRegex(page, r"This view shows 1 of \d+ tasks")
            self.assertIn(">Show all ", page)
            self.assertNotIn("This view shows", self.get(f"/backlog?project={PROJECT}")[2])
            status, _, page = self.get(f"/confirm?action=act&project={PROJECT}&act=task.create&in.title=x")
            self.assertEqual(status, 200, page)
            self.assertIn("It runs <strong>Apply a task change</strong>, the factory&rsquo;s default", page)
            status, _, page = self.get(f"/backlog/new?project={PROJECT}")
            self.assertEqual(status, 200, page)
            # it spends nothing: one press creates it, no second page
            self.assertIn('<form method="post" action="/act/act" class="settings new-task">', page)
            self.assertIn(">Create task</button>", page)
            self.assertIn(">Draft the task</button>", page)
            status, _, page = self.get(f"/backlog/settings?project={PROJECT}")
            self.assertEqual(status, 200, page)
            self.assertIn("Stand-in", page)
            # the run left its report as it went (engine/activities/flows.py report_current), and every face reads that one file
            stored = report_model.read(report_model.path_of(PROJECT, "task", task.key))
            self.assertEqual([x["word"] for x in stored["states"]], ["waiting"])
            self.assertEqual(stored["states"][0]["text"], "Needs you: You decide")
            self.assertEqual((stored["subject"]["title"], stored["stages"]["at"], stored["stages"]["failed"]), ("Feeds push and pull", 1, False))
            self.assertEqual(len(stored["runs"]), 2)  # the run that made the task, then this one: newest first, in the order the events came
            self.assertEqual([r["step"] for r in stored["timeline"]["rows"]], ["Put the task in progress", "You decide"])
            entry, values, _ = api.match("GET", f"/projects/{PROJECT}/reports/task-{task.key}")
            self.assertEqual(api.run(entry, ctx, values)["report"]["states"], stored["states"])
            status, headers, page = self.get(f"/report?project={PROJECT}&subject=task-{task.key}")
            self.assertEqual(status, 200, page)
            self.assertIn('sandbox="allow-scripts"', page)
            self.assertIn("Feeds push and pull", page)
            self.assertEqual(headers.get("content-security-policy"), report_page.HOST_CSP)  # the page sets its own policy
            self.assertNotIn("waits for you", page)  # nothing on this page asks or answers: it states facts
            self.assertEqual(set(stored) - {"schema", "subject", "updated"}, {"states", "stages", "timeline", "proof", "details", "runs"})  # the engine's blocks, no one's words
            status, _, page = self.get(f"/report?project={PROJECT}&subject=task-999")  # no run, no report: said, never worked out
            self.assertEqual(status, 404, page)
            self.assertIn("There is no current report for task-999 yet", page)
            [waits] = ops.inbox(self.settings)
            status, _, page = self.get(f"/inbox?open={waits['run']}.{waits['step']}")
            self.assertIn("Stage, times and proof counts", page)
            status, _, page = self.get("/backlog")  # every project at a glance: its figures, where, the way in
            self.assertEqual(status, 200, page)
            self.assertIn("1 waits for you", page)
            self.assertIn('<article class="pcard waits">', page)
            self.assertIn("need you", page)
            self.assertIn(f'href="/backlog?project={PROJECT.replace("/", "%2F")}&amp;in_flow=1"', page)
            self.assertNotIn("Open its backlog", page)
            # an approval moves it on and never closes it
            answered = await ops.answer_flow(self.client, self.settings, waiting["run_id"], "approve", "approved")
            self.assertEqual((await self.result(answered))["state"], "ok")
            self.assertEqual(tasks_store.TaskStore().get(PROJECT, task.key).status, "in_progress")
            self.assertEqual(self.card(task.key).column, "progress")
            after = report_model.read(report_model.path_of(PROJECT, "task", task.key))  # and the answer moved it on
            self.assertEqual(after["states"][0]["word"], "done")  # the run's: it finished
            self.assertNotIn("The task is done", [x["text"] for x in after["states"]])  # the task's: still open
            self.assertEqual(after["runs"], stored["runs"])  # the same runs: refreshing again never adds one
            # a report file of the old schema is not shown, and the next refresh replaces it (the newest run starts the list again)
            path = report_model.path_of(PROJECT, "task", task.key)
            path.write_text(json.dumps({"schema": 1, "subject": after["subject"], "finding": "old words", "runs": ["older", "oldest"]}))
            self.assertIsNone(report_model.read(path))
            status, _, page = self.get(f"/report?project={PROJECT}&subject=task-{task.key}")
            self.assertEqual(status, 404, page)
            await asyncio.to_thread(flow_acts.report_current, engine_reports._ref(self.settings, PROJECT), waiting["run_id"])
            replaced = report_model.read(path)
            self.assertEqual((replaced["schema"], "finding" in replaced, replaced["runs"]), (report_model.SCHEMA, False, [waiting["run_id"]]))

    async def test_the_desk_creates_a_task_on_one_submit_and_opens_its_card(self):
        async with self.worker:
            await self.current()
            self.serve(self, self.settings)
            self.sign_in()
            page = self.get(f"/backlog/new?project={PROJECT}")[2]
            fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', page))
            status, headers, page = await asyncio.to_thread(
                partial(self.post, "act", **{k: html.unescape(v) for k, v in fields.items() if k != "form"},
                        **{"in.title": "One press"}))
            self.assertEqual(status, 303, page)
            [task] = tasks_store.TaskStore().tasks(PROJECT)  # made before the redirect, not after it
            where = headers["location"]
            self.assertIn(f"task={task.key}", where)
            status, _, page = self.get(where)
            self.assertEqual(status, 200, page)
            self.assertIn('class="drawer is-open', page)
            self.assertIn("One press", page)
            self.assertIn("finished.", page)

    async def test_a_task_from_your_words_is_drafted_redrafted_on_your_note_and_made_when_you_approve(self):
        async with self.worker:
            await self.current()
            first = await actions.act(self.client, self.settings, PROJECT, "task.capture",
                                      given={"ask": "let me filter the backlog"})
            waiting = await self.result(first.workflow_id)
            self.assertEqual(waiting["state"], "waiting", waiting)
            self.assertEqual(tasks_store.TaskStore().tasks(PROJECT), [])  # nothing is made before your yes
            # a change returns once it can be read back: the run is on record the moment it is started
            self.assertEqual([r.workflow for r in runlog.open_runs()], [first.workflow_id])
            # a second draft may wait beside the first
            second = actions.plan(self.settings, PROJECT, "task.capture", given={"ask": "another"})
            self.assertEqual(second.refused, "")
            [item] = ops.inbox(self.settings)
            self.assertEqual((item["step"], sorted(k["name"] for k in ops.inbox_detail(item["run"], item["step"])["outputs"]["kept"])[1:2]),
                             ("approve", ["draft.json"]))
            self.serve(self, self.settings)
            self.sign_in()
            page = self.get(f"/decide?run={waiting['run_id']}&step=approve")[2]
            self.assertIn("Possible duplicates: none found", page)  # the draft, read in full where you answer
            self.assertIn('name="note"', page)
            [waits] = ops.inbox(self.settings)
            self.assertIn('name="note"', self.get(f"/inbox?open={waits['run']}.{waits['step']}")[2])
            answered = await ops.answer_flow(self.client, self.settings, waiting["run_id"], "approve", "changes",
                                             note="make it smaller")
            [asked] = [x for x in runlog.get(waiting["run_id"]).steps if x.step == "approve"][:1]
            self.assertEqual(asked.result, "changes")  # recorded already: no reload, no wait by the reader
            self.assertEqual((await self.result(answered))["state"], "waiting")
            done = await ops.answer_flow(self.client, self.settings, waiting["run_id"], "approve", "approved",
                                         ticked=True)
            self.assertEqual((await self.result(done))["state"], "ok")
            [task] = tasks_store.TaskStore().tasks(PROJECT)
            self.assertEqual((task.title, task.kind, task.bucket, task.priority), ("Filter, smaller", "feature", "M1",
                                                                                   "P2"))

    async def test_on_the_desk_a_change_is_filled_in_and_a_drop_asks_why(self):
        async with self.worker:
            await self.current()
            made = await actions.act(self.client, self.settings, PROJECT, "task.create",
                                     given={"title": "Old title", "kind": "feature", "body": "one\ntwo"})
            await self.result(made.workflow_id)
            [task] = tasks_store.TaskStore().tasks(PROJECT)
            self.serve(self, self.settings)
            self.sign_in()
            drop = self.get(f"/confirm?action=act&project={PROJECT}&act=task.drop&task={task.key}")[2]
            self.assertIn('name="in.reason"', drop)
            self.assertNotIn("Can\u2019t run", drop)
            change = self.get(f"/confirm?action=act&project={PROJECT}&act=task.update&task={task.key}")[2]
            self.assertIn('value="Old title"', change)
            self.assertIn(">one\ntwo</textarea>", change)
            self.assertIn('<option value="feature" selected>', change)
            fields = {k: html.unescape(v) for k, v in
                      re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', change) if k != "form"}
            sent = {"in.title": "New title", "in.kind": "feature", "in.body": "one\r\ntwo"}  # as a browser sends it
            status, _, page = await asyncio.to_thread(partial(self.post, "act", **fields, **sent))
            self.assertEqual(status, 303, page)
            now = tasks_store.TaskStore().get(PROJECT, task.key)
            self.assertEqual((now.title, now.body), ("New title", "one\ntwo"))
            status, _, page = await asyncio.to_thread(partial(
                self.post, "act", project=PROJECT, act="task.drop", task=task.key, confirmed="yes",
                **{"in.reason": "not needed"}))
            self.assertEqual(status, 303, page)
            self.assertEqual(tasks_store.TaskStore().get(PROJECT, task.key).status, "dropped")

    async def test_the_feed_reads_a_change_made_in_the_tracker_itself(self):
        script, db = self.base / "tracker.py", self.base / "tracker.json"

        def tracker(op: str, req: dict) -> dict:
            out = subprocess.run([sys.executable, str(script), op, str(db)], input=json.dumps(req), text=True,
                                 capture_output=True, check=True)
            return json.loads(out.stdout or "{}")

        key = tracker("create", {"draft": {"title": "Made outside", "status": "open"}})["key"]
        async with self.worker:
            await self.current()
            self.assertEqual(await feeds.ensure(self.client, self.settings), [f"feed {PROJECT}/tasks: started"])
            self.assertEqual(await feeds.ensure(self.client, self.settings), [])  # running: left running
            store = tasks_store.TaskStore()
            for _ in range(100):
                if store.get(PROJECT, key):
                    break
                await asyncio.sleep(0.2)
            self.assertEqual(store.get(PROJECT, key).title, "Made outside")
            [view] = await ops.feed_views(self.client, self.settings)  # the feed says what it is and how it learns of change
            self.assertEqual((view.kind, view.subject, view.ok), ("tasks", PROJECT, True))
            self.assertFalse(view.push)
            self.assertIn("secret", view.why_not_push)  # pull only, and why: no webhook secret yet
            self.assertIsNotNone(view.read_at)
            tracker("update", {"key": key, "change": {"status": "done"}})
            await backlog.poke(self.client, self.settings, PROJECT)
            for _ in range(100):
                if store.get(PROJECT, key).status == "done":
                    break
                await asyncio.sleep(0.2)
            self.assertEqual(store.get(PROJECT, key).status, "done")
            self.assertEqual(store.feed(PROJECT).error, "")


class SettingsFormTest(unittest.TestCase):
    """The Tasks settings page's form, written back as tasks.toml: what the form can't show is kept."""

    def test_a_change_keeps_tables_lists_and_kind_names_and_reads_back_the_same(self):
        from engine.factory import tasks_settings
        now = tasks_settings.parse('''
[tracker]
kind = "commands"
name = "Ours"
can = ["parent"]

[tracker.commands]
tasks = "./tasks list"

[buckets]
order = ["M1, the first", "M2"]

[[kinds]]
id = "feature"
department = "engineering"
name = "Feature"
''', "tasks.toml")
        path = ".factory/tasks.toml"
        made = tasks_form.settings_from_form(now, path, {
            "tracker_kind": "commands", "tracker.name": "Renamed",
            "kind.0.id": "feature", "kind.0.department": "engineering", "kind.0.name": "Feature",
            "kind.1.id": "bug", "kind.1.department": "quality",
            "kind.2.id": "chore", "kind.2.department": "upkeep", "kind.2.remove": "1",  # removed
            "kind.3.id": "spike", "kind.3.suggested": "1",  # found in the tasks, offered, no department: not added
            "kind.4.id": "",  # the empty row to add one
            "bucket.0.name": "M2", "bucket.0.place": "plan", "bucket.0.pos": "2",
            "bucket.1.name": "M1, the first", "bucket.1.place": "plan", "bucket.1.pos": "1",
            "bucket.2.name": "M3", "bucket.2.place": "plan", "bucket.2.pos": "",  # no number: last in the plan
            "bucket.3.name": "Later", "bucket.3.place": "parked", "bucket.4.name": "Someday", "bucket.4.place": ""})
        self.assertEqual(dict(made.tracker), {"can": ["parent"], "commands": {"tasks": "./tasks list"},
                                              "name": "Renamed"})
        self.assertEqual(made.order, ("M1, the first", "M2", "M3"))
        self.assertEqual([(k.id, k.department, k.name) for k in made.kinds],
                         [("feature", "engineering", "Feature"), ("bug", "quality", "")])
        again = tasks_settings.parse(tasks_form.render_settings(made), "tasks.toml")
        self.assertEqual((dict(again.tracker), again.order, again.kinds), (dict(made.tracker), made.order, made.kinds))
        other = tasks_form.settings_from_form(now, path, {"tracker_kind": "github", "tracker.repo": "o/r"})
        self.assertEqual(dict(other.tracker), {"repo": "o/r"})  # another source starts from its own options
        self.assertEqual(made.parked, ("Later",))
        with self.assertRaisesRegex(tasks_settings.SettingsError, "needs a department"):  # asked for by hand: needs one
            tasks_form.settings_from_form(now, path, {"kind.0.id": "bug"})
        kept = tasks_form.settings_from_form(now, path, {"designs": "docs/{key}.md"})  # what a change leaves out stays
        self.assertEqual((kept.kinds, kept.order, kept.tracker_kind), (now.kinds, now.order, now.tracker_kind))
        changes = dict((w, (a, b)) for w, a, b in backlog.settings_changes(now, made))
        self.assertEqual(changes["Kind bug"], ("—", "Bug · quality"))
        self.assertEqual(changes["The plan, in order"], ("M1, the first\nM2", "M1, the first\nM2\nM3"))
        self.assertEqual(changes["Parked"], ("—", "Later"))
        self.assertEqual(backlog.settings_changes(now, now), [])
        default = tasks_port.describe("github").map  # a field left at its source's default is not written
        gh = tasks_form.settings_from_form(now, path, {"tracker_kind": "github",
                                                      **{f"map.{k}": v for k, v in default.items()},
                                                      "map.kind": "label:type:"})
        self.assertEqual(dict(gh.map), {"kind": "label:type:"})
        self.assertEqual([w for w, _, _ in backlog.settings_changes(gh, gh)], [])



class BodyTextTest(unittest.TestCase):
    """A task's body as the tracker wrote it: its common markup made plain, everything else escaped."""

    def test_markup_links_and_escaping(self):
        from engine.desk.backlog_pages import text_html
        shown = text_html("## Goal\n\n**Why:** run `factory task migrate` <now>, see [the design](https://e.x/d) or "
                          "https://e.x/a\n\n- one\n- **two**\n\n[local](docs/x.md) and javascript:alert(1)")
        self.assertIn("<h4>Goal</h4>", shown)
        self.assertIn("<strong>Why:</strong> run <code>factory task migrate</code> &lt;now&gt;", shown)
        self.assertIn('href="https://e.x/d"', shown)
        self.assertIn('href="https://e.x/a"', shown)
        self.assertIn("<ul><li>one</li><li><strong>two</strong></li></ul>", shown)
        self.assertIn("[local](docs/x.md)", shown)  # only web links become links
        self.assertNotIn('href="docs', shown)
        self.assertNotIn('href="javascript', shown)


if __name__ == "__main__":
    unittest.main()
