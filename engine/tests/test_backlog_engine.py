"""A project's tasks, end to end in the engine (docs/designs/backlog.md): actions start the factory's light flows
against a real local Temporal server, the real worker and activities, and a stand-in tracker the project's own
commands keep in a file (the `commands` adapter, so the steps' subprocesses share it). A new task is created; Run ▸
starts a flow, the card sits in its stage and waits for a person; an approval never closes the task. The feed reads a
change made in the tracker itself. The Desk shows the board, the details, the confirm page, the form and the
settings, all from the same service."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import dataclasses
import datetime as dt
import html
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from functools import partial
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from types import SimpleNamespace

from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.service import RPCError, RPCStatusCode
from temporalio.exceptions import WorkflowAlreadyStartedError

from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
from engine import attributes
from engine import attachments, feeds, actions, api, backlog, ops, schedules, tokens
from engine import reports as engine_reports
from engine.activities import flows as flow_acts, upkeep
from engine.cli import COMMANDS, parser
from engine.factory import report_model, report_page, runlog
from engine.factory import bindings as factory_bindings
from engine.factory import config as factory_config
from engine.factory import board as factory_board
from engine.factory import dispatch as factory_dispatch
from engine.factory import tasks_form, tasks_model, tasks_port, tasks_settings
from engine.factory import install
from engine.factory import tasks_store
from engine.settings import NAMESPACE, EngineSettings
from engine.worker import make_worker
from tests.repo_fixture import git
from tests import worker_fixture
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
print('{"status": "done"}')  # the step's result, on its last line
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
            "skip": ["design", "review", "look-plan", "design-unasked", "build", "scope", "docs", "open-pr", "checks", "complete", "gate", "bar",
                     "look", "evals", "name-in-pr", "unasked", "report", "report-merge", "approve-merge",
                     "queue", "landed"],
            "set": {"approve": {"stage": "Triage", "description": "You decide", "exits": {"rejected": "end"}}}}}))
    # a flow that follows approval: what a project's own dispatch would be
    (repo / ".factory/blocks").mkdir()
    (repo / ".factory/blocks/note.toml").write_text(
        'kind = "script"\nname = "Note"\ndoes = "Notes it."\nrun = ["true"]\nruns_in = ["engine"]\ncheckout = false\n')
    (repo / ".factory/processes/on-approval.json").write_text(json.dumps({
        "name": "On approval", "runs_in": ["engine"], "triggers": [{"event": "task.approved"}],
        "steps": [{"id": "note", "block": "repo:note"}]}))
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
        self.env = await local_env(search_attributes=attributes.KEYS,
                                   namespace=NAMESPACE, data_converter=data_converter())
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
        await worker_fixture.current(self, self.client, self.settings, self.build)

    async def result(self, workflow_id: str) -> dict:
        res = await asyncio.wait_for(self.client.get_workflow_handle(workflow_id).result(), timeout=120)
        return res.model_dump() if hasattr(res, "model_dump") else dict(res)

    async def tracker_has_the_plan(self) -> None:
        """The plan's buckets made in the tracker (`factory task setup`) and read: only then can a task name one."""
        settings = tasks_settings.load(factory_config.load(self.repo))
        tasks_port.open_tracker(settings, self.repo, PROJECT).setup()
        await backlog.poke(self.client, self.settings, PROJECT, full=True)
        for _ in range(100):
            if any(b.name == "M1" for b in tasks_store.TaskStore().buckets(PROJECT)):
                return
            await asyncio.sleep(0.2)
        self.fail("the tracker's buckets were never read")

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
            await self.tracker_has_the_plan()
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
            # narrowed through the list toolbar: the filter in use is a tag, its quick view is the current one
            self.assertIn('aria-label="Remove filter In a flow: Yes"', page)
            self.assertRegex(page, r'<a href="[^"]*in_flow=1" aria-current="page">In a flow')
            self.assertNotIn('class="bfilters', page)
            status, _, page = self.get(f"/backlog?project={PROJECT}&group=none")  # Group is the board's lanes
            self.assertEqual(status, 200, page)
            self.assertIn('<span class="lname">All tasks</span>', page)
            self.assertNotIn("This view shows", self.get(f"/backlog?project={PROJECT}")[2])
            status, _, page = self.get(f"/confirm?action=act&project={PROJECT}&act=task.create&in.title=x")
            self.assertEqual(status, 200, page)
            self.assertIn("It runs <strong>Apply a task change</strong>, the factory&rsquo;s default", page)
            status, _, page = self.get(f"/backlog/new?project={PROJECT}")
            self.assertEqual(status, 200, page)
            # it spends nothing: one press creates it, no second page
            self.assertIn('<form class="settings-form" method="post" action="/act/act">', page)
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
            self.assertNotIn("waits for you", page.split("<main")[-1])  # nothing on this page asks or answers: it states facts
            self.assertEqual(set(stored) - {"schema", "subject", "updated"}, {"states", "stages", "timeline", "proof", "details", "runs"})  # the engine's blocks, no one's words
            status, _, page = self.get(f"/report?project={PROJECT}&subject=task-999")  # no run, no report: said, never worked out
            self.assertEqual(status, 404, page)
            self.assertIn("There is no current report for task-999 yet", page)
            [waits] = ops.inbox(self.settings)
            status, _, page = self.get(f"/inbox?open={waits['run']}.{waits['step']}")
            self.assertIn("Stage, times and proof counts", page)
            status, _, page = self.get("/backlog")  # every project at a glance: its figures, where, the way in
            self.assertEqual(status, 200, page)
            self.assertIn("1 waits for you", page.split("<main")[1])  # the top bar says it on every page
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

    async def posted(self, **fields: str) -> str:
        """A Desk form posted as the browser posts it; the page it redirects to, at once. Then its run, to its end: the
        page never waits on it (engine/recorded.py), the test does."""
        before = {r.id for r in runlog.runs(PROJECT)}
        status, headers, page = await asyncio.to_thread(partial(self.post, "act", **fields))
        self.assertEqual(status, 303, page)
        status, _, page = self.get(headers["location"])
        self.assertEqual(status, 200, page)
        for run in [r for r in runlog.runs(PROJECT) if r.id not in before]:  # on record before the redirect
            await self.result(run.workflow)
        return page

    async def test_the_desk_creates_a_task_on_one_submit(self):
        async with self.worker:
            await self.current()
            self.serve(self, self.settings)
            self.sign_in()
            page = self.get(f"/backlog/new?project={PROJECT}")[2]
            fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', page))
            page = await self.posted(**{k: html.unescape(v) for k, v in fields.items() if k not in ("form", "open", "in.images")},  # the draft form's, not this one's
                                     **{"in.title": "One press"})
            self.assertIn("runs now. The board shows it as it moves.", page)
            [task] = tasks_store.TaskStore().tasks(PROJECT)
            status, _, page = self.get(f"/backlog?project={PROJECT}&task={task.key}")
            self.assertEqual(status, 200, page)
            self.assertIn('class="drawer is-open', page)
            self.assertIn("One press", page)

    async def test_an_image_added_to_a_task_from_your_words_reaches_the_draft_and_is_forgotten_when_the_run_ends(self):
        shot = b"\x89PNG\r\n\x1a\n" + b"pixels"
        async with self.worker:
            await self.current()
            await self.tracker_has_the_plan()
            self.serve(self, self.settings)
            self.sign_in()
            _, heads, page = self.get(f"/backlog/new?project={PROJECT}")  # the served screen: the "+", the drop target, the list
            self.assertIn("img-src 'self' blob:", heads["content-security-policy"])  # this page alone shows a picked file
            self.assertNotIn("blob:", self.get(f"/backlog?project={PROJECT}")[1]["content-security-policy"])
            for part in ('data-images', 'aria-label="Add an image"', 'class="images-list"', 'name="in.images"'):
                self.assertIn(part, page)
            self.assertEqual(self.get(f"/backlog/new?project={PROJECT}")[2].count("data-images"), page.count("data-images"))
            hidden = {k: html.unescape(v) for k, v in  # the words form is the first of the two
                      re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">',
                                 page.split("Or fill the fields yourself")[0]) if k != "form"}
            sent = {k: v for k, v in hidden.items() if k in ("project", "act", "flow", "back", "confirmed")}
            before = {r.id for r in runlog.runs(PROJECT)}
            status, headers, body = await asyncio.to_thread(partial(
                self.post, "act", **sent | {"in.ask": "match this screenshot",
                                           "in.images": attachments.encode([("shot.png", "image/png", shot)])}))
            self.assertEqual(status, 303, body)
            [run] = [r for r in runlog.runs(PROJECT) if r.id not in before]
            waiting = await self.result(run.workflow)
            self.assertEqual(waiting["state"], "waiting", waiting)
            [image] = attachments.listed(runlog.get(run.id).data["images"])
            self.assertEqual((image["name"], image["size"]), ("shot.png", len(shot)))
            self.assertNotIn(base64.b64encode(shot).decode(), json.dumps(runlog.get(run.id).data))  # no bytes kept in it
            self.assertEqual(Path(str(image["path"])).read_bytes(), shot)  # the draft step can open the file
            logged = (self.settings.state / "actions.log").read_text() if (self.settings.state / "actions.log").exists() else ""
            self.assertNotIn(base64.b64encode(shot).decode(), logged)
            # the API and the CLI take the same input through the one action
            refused = actions.plan(self.settings, PROJECT, "task.capture",
                                   given={"ask": "x", "images": attachments.encode([("a.png", "image/jpeg", shot)])})
            self.assertIn("it is not image/jpeg", refused.refused)
            with self.assertRaises(api.Refused):
                api.perform(api.ACTIONS["act"], api.Ctx(self.settings, "api", lambda op: None),
                            {"project": PROJECT, "act": "task.capture", "in.ask": "x", "in.images": "nope"})
            self.assertEqual(parser().parse_args(["task", "act", "--project", PROJECT, "--action", "task.capture",
                                                  "--image", "a.png"]).image, ["a.png"])
            # rejecting the draft ends the run, and the image goes with it
            ended = await ops.answer_flow(self.client, self.settings, run.id, "approve", "rejected")
            await self.result(ended)
            self.assertFalse(Path(str(image["path"])).exists())

    async def test_a_start_that_made_no_run_drops_the_images_it_staged_and_one_that_did_keeps_them(self):
        shot = b"\x89PNG\r\n\x1a\n" + b"pixels"
        given = {"ask": "match this", "images": attachments.encode([("shot.png", "image/png", shot)])}
        folders = lambda: sorted(p for p in (self.settings.state / "attachments").glob("*"))  # noqa: E731
        async with self.worker:
            await self.current()
            await self.tracker_has_the_plan()
            first = await actions.act(self.client, self.settings, PROJECT, "task.capture", given=given, key="once")
            await self.result(first.workflow_id)
            [kept] = folders()  # the run that began keeps its image
            with self.assertRaises(WorkflowAlreadyStartedError):  # the same key again: Temporal refuses it, and no run is made
                await actions.act(self.client, self.settings, PROJECT, "task.capture", given=given, key="once")
            self.assertEqual(folders(), [kept])  # only the refused start's folder went

    async def test_a_start_keeps_its_images_unless_temporal_refused_it_and_no_run_holds_them(self):
        shot = b"\x89PNG\r\n\x1a\n" + b"pixels"
        given = {"ask": "match this", "images": attachments.encode([("shot.png", "image/png", shot)])}
        folders = lambda: sorted((self.settings.state / "attachments").glob("*"))  # noqa: E731
        async with self.worker:
            await self.current()
            await self.tracker_has_the_plan()
            for doubt in (RPCError("timed out", RPCStatusCode.DEADLINE_EXCEEDED, b""),
                          RPCError("no answer", RPCStatusCode.UNAVAILABLE, b""),
                          RPCError("broke", RPCStatusCode.INTERNAL, b""), asyncio.TimeoutError(), RuntimeError("gone")):
                with mock.patch.object(flow_acts, "start_flow", side_effect=doubt):
                    with self.assertRaises(type(doubt)):
                        await actions.act(self.client, self.settings, PROJECT, "task.capture", given=given)
            self.assertEqual(len(folders()), 5)  # each start whose outcome is unknown kept its files
            for status in (RPCStatusCode.ALREADY_EXISTS, RPCStatusCode.INVALID_ARGUMENT):
                with mock.patch.object(flow_acts, "start_flow", side_effect=RPCError("no", status, b"")):
                    with self.assertRaises((RPCError, ops.OpError)):
                        await actions.act(self.client, self.settings, PROJECT, "task.capture", given=given)
            self.assertEqual(len(folders()), 5)  # a start Temporal refused took only its own back

    async def test_the_upkeep_pass_asks_temporal_whether_a_start_may_still_make_a_run(self):
        async with self.worker:
            await self.current()
            await self.tracker_has_the_plan()
            made = await actions.act(self.client, self.settings, PROJECT, "task.capture", given={"ask": "waits at approve"})
            await self.result(made.workflow_id)  # the run has ended its workflow (it waits for an answer as a record)
            ended = await upkeep.may_begin(self.client, made.workflow_id, 0.0)
            unknown = await upkeep.may_begin(self.client, "flow/none/never-made", 0.0)
            unmarked = await upkeep.may_begin(self.client, "", 0.0)
        self.assertEqual((ended, unknown, unmarked), (False, False, False), "ended; never made; no id")

        class Open:  # an open execution that began at 1000
            def get_workflow_handle(self, workflow):
                async def describe():
                    return SimpleNamespace(status=WorkflowExecutionStatus.RUNNING,
                                           start_time=dt.datetime.fromtimestamp(1000, dt.timezone.utc))
                return SimpleNamespace(describe=describe)

        self.assertTrue(await upkeep.may_begin(Open(), "flow/x/y", 900.0))  # begun after the files were staged
        self.assertFalse(await upkeep.may_begin(Open(), "flow/x/y", 1100.0))  # an earlier run of a reused id

    async def test_a_task_from_your_words_is_drafted_redrafted_on_your_note_and_made_when_you_approve(self):
        async with self.worker:
            await self.current()
            await self.tracker_has_the_plan()
            first = await actions.act(self.client, self.settings, PROJECT, "task.capture",
                                      given={"ask": "let me filter the backlog"})
            waiting = await self.result(first.workflow_id)
            self.assertEqual(waiting["state"], "waiting", waiting)
            self.assertEqual(tasks_store.TaskStore().tasks(PROJECT), [])  # nothing is made before your yes
            # a change returns once it can be read back: the run is on record the moment it is started
            self.assertEqual([r.workflow for r in runlog.open_runs()], [first.workflow_id])
            # the result names the run it started: the one on record for its workflow, and where a face opens next
            [started] = runlog.open_runs()
            self.assertEqual((first.run, first.destination),
                             (started.id, {"kind": "run", "project": PROJECT, "flow": first.plan.flow, "run": started.id}))
            with mock.patch.object(actions.factory_runlog, "started_by", return_value=None):  # not recorded yet
                unrecorded = await actions.act(self.client, self.settings, PROJECT, "task.capture",
                                               given={"ask": "not on record yet"})
            self.assertEqual((unrecorded.run, unrecorded.destination), ("", None))
            await self.client.get_workflow_handle(unrecorded.workflow_id).terminate()
            # a second draft may wait beside the first
            second = actions.plan(self.settings, PROJECT, "task.capture", given={"ask": "another"})
            self.assertEqual(second.refused, "")
            [item] = ops.inbox(self.settings)
            self.assertEqual((item["step"], sorted(k["name"] for k in ops.inbox_detail(self.settings, item["run"], item["step"])["outputs"]["kept"])[1:2]),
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
            await self.posted(**fields, **sent)
            now = tasks_store.TaskStore().get(PROJECT, task.key)
            self.assertEqual((now.title, now.body), ("New title", "one\ntwo"))
            await self.posted(project=PROJECT, act="task.drop", task=task.key, confirmed="yes",
                              **{"in.reason": "not needed"})
            self.assertEqual(tasks_store.TaskStore().get(PROJECT, task.key).status, "dropped")

    def tracker(self, op: str, req: dict) -> dict:
        """The stand-in tracker itself, changed by someone outside the factory."""
        out = subprocess.run([sys.executable, str(self.base / "tracker.py"), op, str(self.base / "tracker.json")],
                             input=json.dumps(req), text=True, capture_output=True, check=True)
        return json.loads(out.stdout or "{}")

    async def a_task(self, title: str) -> str:
        made = await actions.act(self.client, self.settings, PROJECT, "task.create",
                                 given={"title": title, "kind": "feature"})
        self.assertEqual((await self.result(made.workflow_id))["state"], "ok")
        return next(t.key for t in tasks_store.TaskStore().tasks(PROJECT) if t.title == title)

    async def test_every_face_approves_and_unapproves_through_a_run_that_says_who(self):
        from sfactory.tasks import cli as tasks_cli
        seen: set[str] = set()

        async def moved(workflow: str, who: str, column: str) -> None:
            """The run that made the move: the light flow, ended well, with who asked, on this task; and the card."""
            self.assertEqual((await self.result(workflow))["state"], "ok")
            [run] = [r for r in runlog.runs(PROJECT) if r.workflow == workflow and r.id not in seen]
            seen.add(run.id)  # the next move of this task runs under the same workflow id
            self.assertEqual((run.process, run.who, run.target, run.subject, run.result),
                             ("task-apply", who, "task", key, "ok"))
            self.assertTrue(run.started and run.ended)
            self.assertEqual(self.card(key).column, column)

        async def cli(verb: str) -> str:
            with mock.patch.object(tasks_cli, "_engine", return_value=0) as engine:  # what it hands the engine's CLI
                tasks_cli.main([verb, f"#{key}", "--json"], mock.Mock(project=PROJECT))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = await COMMANDS["task"](self.client, self.settings, parser().parse_args(
                    ["task", *engine.call_args.args[0]]))
            self.assertEqual(code, 0, out.getvalue())
            return json.loads(out.getvalue())["workflow"]

        async def call(act: str, preview: str = "") -> tuple[int, dict]:
            status, _, text = await asyncio.to_thread(partial(
                self.get, f"/api/v1/projects/{PROJECT}/act{preview}", method="POST", cookie="",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                body=json.dumps({"act": act, "task": key}).encode()))
            return status, json.loads(text)

        async def drag(data: str) -> None:
            """The confirm page behind the card's drag target, and its form posted as the browser posts it."""
            page = self.get(f"/backlog?project={PROJECT}")[2]
            card = re.search(rf'<article [^>]*data-key="{key}"[^>]*>', page).group()
            confirm = self.get(html.unescape(re.search(rf'{data}="([^"]+)"', card).group(1)))[2]
            fields = {k: html.unescape(v) for k, v in
                      re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', confirm) if k != "form"}
            await self.posted(**fields)

        async with self.worker:
            await self.current()
            key = await self.a_task("Wanted")
            await moved(await cli("approve"), "cli", "approved")
            await moved(await cli("unapprove"), "cli", "open")
            self.serve(self, self.settings)
            self.sign_in()
            token = tokens.make(self.settings, "script", "act", "script")  # a script's: allowed like anyone
            for act, column in (("task.approve", "approved"), ("task.unapprove", "open")):
                with self.subTest(act):
                    status, said = await call(act)
                    self.assertEqual(status, 200, said)
                    await moved(said["data"]["workflow_id"], "token:script", column)
            store = tasks_store.TaskStore()
            await drag("data-approve")
            self.assertEqual(store.get(PROJECT, key).status, "approved")
            await drag("data-unapprove")
            self.assertEqual(store.get(PROJECT, key).status, "open")
            # work has started: the preview and the act refuse, and nothing runs
            self.tracker("update", {"key": key, "change": {"status": "in_progress"}})
            store.apply(PROJECT, "Stand-in", [dataclasses.replace(store.get(PROJECT, key), status="in_progress")])
            before = len(runlog.runs(PROJECT))
            self.assertEqual(actions.plan(self.settings, PROJECT, "task.approve", key).refused,
                             f"{key} is in progress, not open")
            status, said = await call("task.approve", "/preview")
            self.assertEqual((status, said["data"]["refused"]), (200, f"{key} is in progress, not open"))
            status, said = await call("task.approve")
            self.assertEqual((status, said["error"]["message"]), (409, f"{key} is in progress, not open"))
            self.assertEqual(len(runlog.runs(PROJECT)), before)

    async def test_a_flow_follows_an_approval_by_action_and_one_made_in_the_tracker(self):
        def followed() -> int:
            return len([r for r in runlog.runs(PROJECT, "on-approval") if r.result == "ok"])

        async def wait_for(n: int) -> None:
            for _ in range(150):
                if followed() >= n:
                    break
                await asyncio.sleep(0.2)
            self.assertEqual(followed(), n)

        async with self.worker:
            await self.current()
            first, second = await self.a_task("By action"), await self.a_task("In the tracker")
            await feeds.ensure(self.client, self.settings)
            store = tasks_store.TaskStore()
            for _ in range(150):  # the project's first read is made, and announces nothing
                if (feed := store.feed(PROJECT)) and feed.reconciled_at:
                    break
                await asyncio.sleep(0.2)
            self.assertEqual(followed(), 0)
            made = await actions.act(self.client, self.settings, PROJECT, "task.approve", first)
            self.assertEqual((await self.result(made.workflow_id))["state"], "ok")
            await wait_for(1)
            self.tracker("update", {"key": second, "change": {"status": "approved"}})
            await backlog.poke(self.client, self.settings, PROJECT)
            await wait_for(2)
            self.assertEqual([r.data["task"] for r in sorted(runlog.runs(PROJECT, "on-approval"), key=lambda r: r.started)],
                             [first, second])

    async def test_dispatch_is_turned_on_and_off_from_the_backlog_through_a_page_that_says_what_it_allows(self):
        back = f"/backlog?project={html.escape(PROJECT).replace('/', '%2F')}"
        (self.repo / ".factory.toml").write_text(
            (self.repo / ".factory.toml").read_text() + '\n[dispatch]\nmax_parallel = 2\nask_kinds = ["product"]\n')
        for name, path in (("loner", "0 3 1 1 *"), ("plain", "0 4 1 1 *")):  # one more that runs one at a time, and one not
            (self.repo / f".factory/processes/{name}.json").write_text(json.dumps({
                "name": name, "runs_in": ["engine"], **({"coalesce": True} if name == "loner" else {}),
                "triggers": [{"manual": True}, {"schedule": path}], "steps": [{"id": "note", "block": "repo:note"}]}))
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "dispatch", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        async with self.worker:
            await self.current()
            await schedules.reconcile(self.client, self.settings)
            [sid] = await ops.flow_schedule_ids(self.client, str(self.repo), "dispatch")
            schedule = self.client.get_schedule_handle(sid)
            paused = lambda d: d.schedule.state.paused  # noqa: E731
            self.serve(self, self.settings)
            self.sign_in()
            get = partial(asyncio.to_thread, self.get)
            confirm = "/confirm?" + urlencode({"action": "resume", "schedule": sid})
            page = (await get(f"/backlog?project={PROJECT}"))[2]
            for said in (">Off<", "never turned on", "0 of 2", "nothing is approved", "Turn dispatch on…"):
                self.assertIn(said, page)
            overview_page = (await get("/"))[2]
            self.assertNotIn("· dispatch", overview_page)  # never turned on: its normal state, not a problem
            status, _, page = await get(confirm + "&to=backlog")
            self.assertEqual(status, 200, page)
            for said in ("Turn dispatch on?", "up to 2 runs at once", "this spends money",
                         "<strong>Simple</strong>: may take quick-change; otherwise skips your design approval when the design "
                         "review agrees.", "<strong>Standard</strong>: skips your design approval when the design review agrees.",
                         "<strong>Complex</strong>: always asks you about its design.",
                         "Always asks, whatever the level: product.", "Every merge still asks you.", "Nothing can start now."):
                self.assertIn(said, page)
            self.assertTrue(paused(await schedule.describe()))  # nothing changed yet
            self.assertEqual(runlog.runs(PROJECT, "dispatch"), [])
            post = partial(asyncio.to_thread, self.post)
            status, headers, page = await post("resume", schedule=sid, to="backlog", confirmed="yes")
            self.assertEqual((status, headers["location"]), (303, f"{back}&done=resume"), page)
            self.assertFalse(paused(await schedule.describe()))
            page = (await get(headers["location"]))[2]
            for said in ("Dispatch is on: it is looking at the approved tasks now", ">On<", "Turn dispatch off"):
                self.assertIn(said, page)
            looked = self.client.get_workflow_handle(f"flow/{PROJECT}/dispatch/one")
            for _ in range(200):  # turned on, it looks at once
                with contextlib.suppress(Exception):  # not started yet
                    if (await looked.describe()).close_time is not None:
                        break
                await asyncio.sleep(0.1)
            got = await asyncio.wait_for(looked.result(), timeout=60)
            said = got.model_dump() if hasattr(got, "model_dump") else dict(got)
            # it looks at its trigger (sdlc.trigger_read): nothing approved, so no run is recorded
            self.assertEqual((said["state"], said["summary"]), ("skipped", "nothing to do: nothing is approved"))
            self.assertEqual(runlog.runs(PROJECT, "dispatch"), [])
            going = runlog.start(PROJECT, "", "feature-delivery", target="task", subject="T-9", data={runlog.SLOT: "yes"})
            status, headers, page = await post("pause", schedule=sid, to="backlog")
            self.assertEqual((status, headers["location"]), (303, f"{back}&done=pause"), page)
            self.assertTrue(paused(await schedule.describe()))
            self.assertIn("Dispatch is off: nothing new starts; runs already started go on.", (await get(headers["location"]))[2])
            self.assertFalse(runlog.get(going.id).ended)
            # turned off by a person or after failures, the Overview and the flow's page lead to the same page
            await ops.pause(self.client, self.settings, sid, "paused after 3 failed runs in a row")
            self.desk.readings.changed()
            for where in ("/", "/flow?" + urlencode({"project": PROJECT, "process": "dispatch"})):
                with self.subTest(where):
                    page = (await get(where))[2]
                    self.assertRegex(page, r'<form method="get" action="/confirm" class="inline"><input type="hidden" name="action" '
                                           rf'value="resume"><input type="hidden" name="schedule" value="{sid}">')
            [loner] = await ops.flow_schedule_ids(self.client, str(self.repo), "loner")
            [plain] = await ops.flow_schedule_ids(self.client, str(self.repo), "plain")
            page = (await get("/confirm?" + urlencode({"action": "resume", "schedule": loner})))[2]
            self.assertIn("loner runs now, and again whenever what it listens to happens.", page)
            self.assertEqual((await get("/confirm?" + urlencode({"action": "resume", "schedule": plain})))[0], 404)

    async def test_the_feed_reads_a_change_made_in_the_tracker_itself(self):
        tracker = self.tracker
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


class ApprovedOnTheDesk(unittest.TestCase):
    """What the Desk draws of the Approved stage, from a board built in memory."""

    NOW = dt.datetime(2026, 12, 5, tzinfo=dt.timezone.utc)
    SETTINGS = tasks_settings.parse('[tracker]\nkind = "memory"\n[buckets]\norder = ["M1"]\n'
                                    '[[kinds]]\nid = "feature"\ndepartment = "engineering"\n', "tasks.toml")

    def view(self, *tasks: tuple[str, str, str], **filters: object) -> backlog.BoardView:
        """The board of (key, status, kind) tasks, all in M1."""
        made = [tasks_model.Task(key=k, title=f"Task {k}", status=s, kind=kind, bucket="M1",
                                 updated="2026-12-01T00:00:00Z") for k, s, kind in tasks]
        bound = factory_bindings.Bindings()
        built = factory_board.build("o/r", self.SETTINGS, made, [], None, [], {}, bound, "", factory_board.Filters(**filters),
                                    {"engineering": "Engineering"}, now=self.NOW)
        return backlog.BoardView(board=built, settings=self.SETTINGS, bindings=bound, actions={}, default_flow="",
                                 can=frozenset({"create", "update"}))

    def card(self, page: str, key: str) -> str:
        return re.search(rf'<article [^>]*data-key="{key}"[^>]*>', page).group()

    def test_the_board_lays_out_however_many_columns_it_has(self):
        """The columns are the board's own: the grid places one per cell, so no count of columns is written down."""
        from engine.desk import backlog_pages as bp
        v = self.view(("1", "open", "feature"), ("2", "approved", "feature"))
        page = bp.board_html(v, v.board, "o/r")
        self.assertIn('<div class="colheads">', page)
        self.assertIn('<div class="lane-cols">', page)
        self.assertNotRegex(bp.STYLE, r"\.cols-\d")
        self.assertRegex(bp.STYLE, r"\.colheads,\.lane-cols\{[^}]*grid-auto-flow:column;"
                                   r"grid-auto-columns:minmax\(var\(--colw\),1fr\)")

    def test_a_card_is_dragged_into_the_stage_and_back(self):
        from engine.desk import backlog_pages as bp
        v = self.view(("1", "open", "feature"), ("2", "approved", "feature"), ("3", "open", "epic"))
        page = bp.board_html(v, v.board, "o/r")
        self.assertIn("act=task.approve&amp;task=1", self.card(page, "1"))
        self.assertNotIn("data-unapprove", self.card(page, "1"))
        self.assertIn("act=task.unapprove&amp;task=2", self.card(page, "2"))
        self.assertNotIn("data-approve", self.card(page, "2"))
        self.assertNotIn("approve", self.card(page, "3"))  # unmapped: it would not move
        self.assertIn('data-col="approved" data-accept="approve" data-label="Approved · To do"', page)
        self.assertIn('data-col="open" data-accept="unapprove"', page)

        def drawer(key: str) -> str:
            return bp.drawer_html(v, v.board, v.board.card(key), "o/r", False, "")

        for key, word in (("1", ">Approve…<"), ("2", ">Un-approve…<"), ("3", ">Approve…<")):
            with self.subTest(key):
                self.assertIn(word, drawer(key))
        self.assertNotIn(">Approve…<", drawer("2"))

    def test_the_drawer_shows_the_comments_under_the_ask(self):
        from engine.desk import backlog_pages as bp
        task = tasks_model.Task(key="1", title="Task 1", body="Add the cases.", kind="feature", bucket="M1",
                                updated="2026-12-01T00:00:00Z",
                                comments=({"author": "ana", "at": "2026-12-02T09:30:00Z", "body": "Also <the> rule."},))
        bound = factory_bindings.Bindings()
        built = factory_board.build("o/r", self.SETTINGS, [task], [], None, [], {}, bound, "", factory_board.Filters(),
                                    {"engineering": "Engineering"}, now=self.NOW)
        v = backlog.BoardView(board=built, settings=self.SETTINGS, bindings=bound, actions={}, default_flow="",
                              can=frozenset({"create", "update"}))
        page = bp.drawer_html(v, built, built.card("1"), "o/r", False, "")
        self.assertLess(page.index("Add the cases."), page.index("Also &lt;the&gt; rule."))
        self.assertIn("ana", page)

    def test_the_list_the_plan_a_folded_lane_and_the_finding_say_approved(self):
        from engine.desk import backlog_pages as bp
        two = (("1", "open", "feature"), ("2", "approved", "feature"))
        v = self.view(*two, view="list")
        row = next(r for r in bp.list_html(v, v.board, "o/r").split("<tr") if "Task 2" in r)
        self.assertIn("Approved · To do", row)
        plan = bp.plan_html(v.board, "o/r")
        self.assertRegex(plan, r'bucket=M1&amp;column=approved">1</a>')
        self.assertIn("Approved · To do", plan)
        folded = self.view(*two, fold=("M1",)).board
        self.assertEqual(bp.lane_summary(folded.lanes[0], folded), "1 open, 1 approved · to do")
        self.assertIn("2 open: 1 approved.", bp.finding(v.board, "o/r"))
        self.assertNotIn("approved", bp.finding(self.view(("1", "open", "feature")).board, "o/r"))

    def test_tasks_settings_show_jiras_unnamed_stage_as_an_empty_box(self):
        from engine.desk import backlog_pages as bp
        jira = tasks_settings.parse('[tracker]\nkind = "jira"\nurl = "https://x.atlassian.net"\nproject = "FO"\n', "t.toml")
        shown = backlog.SettingsView("o/r", "t.toml", True, ("github", "jira"), jira, "Jira · FO", "", frozenset(), (),
                                     None, 60, 3600)
        page = bp.settings_page(EngineSettings(repos=(), time_zone="UTC"), shown, None, "", {})
        self.assertIn('name="map.approved" value=""', page)


class TheDispatchStrip(unittest.TestCase):
    """What the Backlog says about dispatch, from a queue built by hand."""

    @staticmethod
    def task(key: str, title: str) -> factory_dispatch.Candidate:
        return factory_dispatch.Candidate(key, title, "feature", "", "", "", ("feature-delivery",), (), (), True)

    def strip(self, *ready: factory_dispatch.Candidate, held: tuple[factory_dispatch.Held, ...] = (), free: int = 1,
              running: int = 1, over: dict[str, str] | None = None, schedule: object = "on", readable: bool = True,
              unattended: bool = True) -> str:
        from engine.desk import backlog_pages as bp
        if isinstance(schedule, str):
            schedule = ops.ScheduleView("schedule/o/r/flow-dispatch-5", "o/r", "flow-dispatch-5", schedule != "on",
                                        "" if schedule == "on" else schedule, None, coalesce=True)
        return bp.dispatch_strip(factory_dispatch.Queue(ready, held, free, running, 2), over or {}, schedule, readable,
                                 unattended, "f")

    def test_on_off_not_set_up_held_and_unreadable(self):
        on = self.strip()
        self.assertIn('<div class="value">On</div><div class="note">starts when you approve or a place frees</div>', on)
        self.assertIn('action="/act/pause"', on)
        for note, said in ((schedules.NEW_FLOW_NOTE, "never turned on"), ("by <me>", "by &lt;me&gt;")):
            off = self.strip(schedule=note)
            self.assertIn(f'<div class="value">Off</div><div class="note">{said}</div>', off)
            self.assertIn("Turn dispatch on…", off)
            self.assertNotIn("/act/", off)  # a page first: it spends money
        held = self.strip(unattended=False)
        self.assertIn('<div class="value">On, held</div>', held)
        self.assertIn("unattended runs are off</a>: nothing starts", held)
        for given, word in (({"schedule": None}, "Not set up"), ({"schedule": None, "readable": False}, "Unknown")):
            shown = self.strip(**given)
            self.assertIn(f'<div class="value">{word}</div>', shown)
            self.assertNotIn("<button", shown)

    def test_how_full_it_is(self):
        self.assertIn('<div class="value">1 of 2</div><div class="note">runs at once</div>', self.strip())
        self.assertIn('<div class="value">1 of 2</div><div class="note">waiting: this machine is at its limit</div>',
                      self.strip(free=0))
        self.assertIn('<div class="value">2 of 2</div><div class="note">runs at once</div>', self.strip(free=0, running=2))

    def test_what_starts_next(self):
        one, two = self.task("7", "A <b>"), self.task("8", "Two")
        self.assertIn('<div class="value">#7</div><div class="note">A &lt;b&gt;</div>', self.strip(one, two))
        why = {"7": "passed over: its files are in PR 4"}
        self.assertIn('<div class="value">#8</div><div class="note">Two</div>', self.strip(one, two, over=why))
        self.assertIn('<div class="value">None</div><div class="note">#7 passed over: its files are in PR 4</div>',
                      self.strip(one, over=why))
        held = (factory_dispatch.Held("9", "blocked by #7"), factory_dispatch.Held("10", "a run is going"))
        self.assertIn("2 held. First: #9, blocked by #7", self.strip(held=held))
        self.assertIn("nothing is approved", self.strip())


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
