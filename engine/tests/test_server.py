"""Against a real local Temporal server (the SDK's dev server, namespace `factory`): flows' schedules reconcile from
each repo's default branch, and a versioned worker runs a flow pinned to its Build ID."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from temporalio.client import Client
from temporalio.common import VersioningBehavior

from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
from engine import attributes
from engine import schedules
from engine import ops
from engine.cli import COMMANDS, parser
from engine.factory import install
from engine.settings import DEPLOYMENT, NAMESPACE, EngineSettings
from engine.worker import make_worker
from tests.repo_fixture import QA_SCHEDULE, git, make_repo

SID = QA_SCHEDULE


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await local_env(search_attributes=attributes.KEYS,
            namespace=NAMESPACE, data_converter=data_converter())
        self.addAsyncCleanup(self.env.shutdown)
        self.client: Client = self.env.client
        self.repo, _, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="UTC")
        tmp_toml = tempfile.TemporaryDirectory()  # the spend switch as this test sets it, never the machine's
        self.addCleanup(tmp_toml.cleanup)
        self.toml = Path(tmp_toml.name) / "engine.toml"
        self.toml.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nunattended = false\n')
        patch = mock.patch.object(install, "SETTINGS", self.toml)
        patch.start()
        self.addCleanup(patch.stop)

    async def state(self) -> tuple[bool, str]:
        st = (await self.client.get_schedule_handle(SID).describe()).schedule.state
        return st.paused, st.note or ""

    async def test_schedules_follow_the_config_and_keep_their_pause(self):
        report = await schedules.reconcile(self.client, self.settings)
        self.assertIn(f"created {SID} (0 2 * * *, paused until a first run by hand)", report)
        for flow_id in ("dispatch", "landing"):  # every project's, off until turned on
            theirs = [line for line in report if f"/flow-{flow_id}-" in line]
            self.assertEqual((len(theirs), "paused until a first run by hand" in theirs[0]), (1, True))
        sweep = [line for line in report if any(s in line for s in schedules.MACHINE_SCHEDULES)]
        heard = [line for line in report if schedules.EVENTS_SCHEDULE in line]
        self.assertEqual(len(heard), 1)  # the bundled flows' steps wait for GitHub's CI: its events are read
        self.assertEqual(len(report), 2 + len(sweep) + len(heard) + 1)
        self.assertEqual(await self.state(), (True, schedules.NEW_FLOW_NOTE))
        await self.client.get_schedule_handle(SID).unpause(note="first run was good")
        await schedules.reconcile(self.client, self.settings)  # an update keeps a person's pause and note
        self.assertEqual(await self.state(), (False, "first run was good"))
        desc = await self.client.get_schedule_handle(SID).describe()
        nxt = desc.info.next_action_times[0]  # the server keeps cron as calendars: exactly 02:00 UTC, no random delay
        self.assertEqual((nxt.hour, nxt.minute, nxt.second), (2, 0, 0))
        self.settings = EngineSettings(repos=())
        report = await schedules.reconcile(self.client, self.settings)
        self.assertIn(f"deleted {SID} (no longer in config)", report)

    async def test_two_reconciles_give_identical_schedule_specs_with_no_random_delay(self):
        async def specs() -> dict[str, tuple[object, ...]]:
            out = {}
            async for listed in await self.client.list_schedules():
                if listed.id.startswith(schedules.PREFIX):
                    desc = await self.client.get_schedule_handle(listed.id).describe()
                    out[listed.id] = (desc.schedule.spec, tuple(desc.info.next_action_times))
            return out
        await schedules.reconcile(self.client, self.settings)
        first = await specs()
        await schedules.reconcile(self.client, self.settings)
        self.assertEqual(await specs(), first)
        self.assertEqual({spec.jitter for spec, _ in first.values()}, {None})

    async def test_an_unchanged_schedule_is_left_alone_and_a_changed_one_updated(self):
        await schedules.reconcile(self.client, self.settings)
        handle = self.client.get_schedule_handle(SID)
        before = (await handle.describe()).info.last_updated_at
        self.assertEqual(await schedules.reconcile(self.client, self.settings), [])  # nothing changed, nothing said
        self.assertEqual((await handle.describe()).info.last_updated_at, before)  # and the server was not written to
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="Asia/Jerusalem")
        report = await schedules.reconcile(self.client, self.settings)
        self.assertIn(f"updated {SID} (0 2 * * *)", report)
        flow_file = self.repo / ".factory/processes/qa.json"
        flow_file.write_text(flow_file.read_text().replace('"0 2 * * *"', '"0 3 * * *"'))
        git("commit", "-qam", "later", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        self.assertEqual(await schedules.reconcile(self.client, self.settings), [f"updated {SID} (0 3 * * *)"])
        self.assertEqual(await schedules.reconcile(self.client, self.settings), [])

    async def test_a_schedule_edited_on_the_server_is_set_back(self):
        from dataclasses import replace

        from temporalio.client import ScheduleUpdate

        await schedules.reconcile(self.client, self.settings)
        handle = self.client.get_schedule_handle(SID)

        def edit(inp):  # as someone might in Temporal's UI: the digest stays, the time zone changes
            s = inp.description.schedule
            return ScheduleUpdate(schedule=replace(s, spec=replace(s.spec, time_zone_name="Asia/Tokyo")))

        await handle.update(edit)
        self.assertEqual(await schedules.reconcile(self.client, self.settings), [f"updated {SID} (0 2 * * *)"])
        self.assertEqual((await handle.describe()).schedule.spec.time_zone_name, "UTC")
        self.assertEqual(await schedules.reconcile(self.client, self.settings), [])

    async def test_a_machine_schedule_an_older_engine_left_is_deleted_and_nothing_else_is(self):
        # The engine's release and delivery were schedules once; this build has neither workflow, so a schedule that
        # still named one would fail every time it fired. Reconcile removes exactly the ones it knows were removed.
        from temporalio.client import Schedule, ScheduleActionStartWorkflow, ScheduleIntervalSpec, ScheduleSpec
        for sid in schedules.REMOVED_SCHEDULES:
            await self.client.create_schedule(sid, Schedule(
                action=ScheduleActionStartWorkflow("DeliveryControl", id=f"{sid}-run", task_queue="factory"),
                spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=timedelta(days=1))])))
        report = await schedules.reconcile(self.client, self.settings)
        for sid in schedules.REMOVED_SCHEDULES:
            self.assertTrue(any(line.startswith(f"deleted {sid} ") for line in report), report)
            with self.assertRaises(Exception):
                await self.client.get_schedule_handle(sid).describe()
        self.assertEqual(await self.state(), (True, schedules.NEW_FLOW_NOTE))  # a flow's schedule is not touched
        self.assertFalse(any(line.startswith("deleted") for line in await schedules.reconcile(self.client, self.settings)))

    async def test_schedules_follow_the_engine_time_zone(self):
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="Asia/Jerusalem")
        await schedules.reconcile(self.client, self.settings)
        desc = await self.client.get_schedule_handle(SID).describe()
        nxt = desc.info.next_action_times[0].astimezone(__import__("zoneinfo").ZoneInfo("Asia/Jerusalem"))
        self.assertEqual((nxt.hour, nxt.minute < 6), (2, True))  # 02:00 there, whatever UTC says

    async def test_a_stale_or_broken_checkout_never_blocks_what_is_merged(self):
        toml = self.repo / ".factory.toml"
        for stale in (toml.read_text() + '\n[teams.qa]\nprompt = "/x"\n', "not = [toml"):  # uncommitted
            toml.write_text(stale)
            await schedules.reconcile(self.client, self.settings)
            self.assertEqual(await self.state(), (True, schedules.NEW_FLOW_NOTE), stale)  # from origin/main
        git("checkout", "-q", "--", ".factory.toml", cwd=self.repo)

    async def test_a_repo_without_a_factory_toml_gets_no_schedules(self):
        (self.repo / ".factory.toml").unlink()
        git("commit", "-qam", "opt out", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        report = await schedules.reconcile(self.client, self.settings)
        self.assertEqual([line for line in report if not any(s in line for s in schedules.MACHINE_SCHEDULES)], [])  # the machine's own

    async def test_a_versioned_worker_runs_a_flow_pinned_to_its_build(self):
        build = f"test-{uuid.uuid4().hex[:8]}"
        worker = make_worker(self.client, self.settings, build=build)
        async with worker:
            args = parser().parse_args(["set-current", "--build-id", build])
            for _ in range(50):  # the version exists once the worker has polled
                try:
                    await COMMANDS["set-current"](self.client, self.settings, args)
                    break
                except Exception:
                    await asyncio.sleep(0.2)
            wid = await ops.run_flow(self.client, self.settings, str(self.repo), "qa")
            handle = self.client.get_workflow_handle(wid)
            result = await asyncio.wait_for(handle.result(), timeout=60)
            # the spend switch holds only agent sessions (D-22): this flow is one script step, so it runs (and passes:
            # the fixture states `true` as its gate)
            self.assertEqual(result["state"], "ok", result)
            desc = await handle.describe()
            info = desc.raw_description.workflow_execution_info.versioning_info
            self.assertEqual(info.behavior, VersioningBehavior.PINNED.value)
            self.assertEqual(info.deployment_version.build_id, build)
            self.assertEqual(info.deployment_version.deployment_name, DEPLOYMENT)
            self.assertEqual(await COMMANDS["drained"](self.client, self.settings, parser().parse_args(["drained", "--build-id", build])), 1)
            never = f"never-{uuid.uuid4().hex[:6]}"
            self.assertEqual(await COMMANDS["drained"](self.client, self.settings, parser().parse_args(["drained", "--build-id", never])), 0)


if __name__ == "__main__":
    unittest.main()
