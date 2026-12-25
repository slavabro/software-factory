"""Agent sessions: every client entry keeps the contract the flow and the engine rely on (sfactory/agentclients.py,
built into a Config the way `[agent] client` builds it), and the session IDs kept per run and step
(sfactory/agentsession.py). Nothing here starts an agent.
Run: python3 -m unittest discover -s tests"""

import dataclasses
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import agentclients, agentsession, config, runner  # noqa: E402

OWN_COMMAND = ["my-agent", "{prompt}"]  # `custom` is a project's own command: the entry has none


def configured(name: str) -> config.Config:
    """A Config whose `[agent]` is client `name` and nothing else, through the same keys `config.load` reads, so an
    entry `[agent] client` still refuses (codex) is proven all the same."""
    spec = agentclients.CLIENTS[name]
    cfg = config.Config(root=Path("."))
    cfg.agent_client = name
    config._client_keys(cfg, {} if spec.command else {"command": OWN_COMMAND}, spec, Path(".factory.toml"))
    return cfg


def within(part: list[str], whole: list[str]) -> bool:
    """`part` appears in `whole` in a row."""
    return any(whole[i:i + len(part)] == part for i in range(len(whole) - len(part) + 1))


class ClientContractTest(unittest.TestCase):
    """T1: what every entry of CLIENTS promises, whatever the client."""

    def test_a_resume_names_the_session_and_no_entry_continues_the_latest(self):
        for name, spec in agentclients.CLIENTS.items():
            with self.subTest(name):
                if spec.resume_args:
                    self.assertTrue(any("{session}" in a for a in spec.resume_args))
                every = [a for f in dataclasses.fields(spec) if isinstance(v := getattr(spec, f.name), tuple) for a in v]
                self.assertNotIn("--continue", every)  # the latest session in the folder may be another step's

    def test_each_argument_is_placed_once_new_resumed_and_interactive(self):
        for name, spec in agentclients.CLIENTS.items():
            cfg = configured(name)
            given = dict(model="sonnet", dirs=("/runs/out",), session="S-17")
            new = runner.agent_argv(cfg, "do the work", **given)
            resumed = runner.agent_argv(cfg, "do the work", resume=True, **given)
            session = [a.replace("{session}", "S-17") for a in cfg.agent_session_args]
            resume = [a.replace("{session}", "S-17") for a in cfg.agent_resume_args]
            with self.subTest(name):
                for argv in (new, resumed):
                    self.assertEqual(argv.count("do the work"), 1)
                    self.assertFalse([a for a in argv if a in ("{args}", "{resume}")])  # every place filled
                    if cfg.agent_model_args:
                        self.assertEqual(argv.count("sonnet"), 1)
                    if cfg.agent_dir_args:
                        self.assertEqual(argv.count("/runs/out"), 1)
                # a new session is named where the client lets the factory name it, and nothing is resumed
                self.assertEqual(new.count("S-17"), 1 if session else 0)
                if session:
                    self.assertTrue(within(session, new))
                # a resume continues that session by its ID, and names no new one
                self.assertEqual(resumed.count("S-17"), 1 if resume else 0)
                if resume:
                    self.assertTrue(within(resume, resumed))
                if session and session[0] not in resume:
                    self.assertNotIn(session[0], resumed)

    def test_a_prompt_that_holds_a_place_name_is_text(self):
        for name in agentclients.CLIENTS:
            with self.subTest(name):
                argv = runner.agent_argv(configured(name), "write {args} and {resume} literally", session="S", resume=True)
                self.assertIn("write {args} and {resume} literally", argv)

    def test_a_person_opens_the_same_session_with_the_interactive_command(self):
        for name, spec in agentclients.CLIENTS.items():
            if not spec.interactive_command:
                continue
            cfg = configured(name)
            with self.subTest(name):
                argv = runner.agent_argv(cfg, "ask the person", session="S-17", resume=True, interactive=True)
                self.assertEqual(argv[0], spec.interactive_command[0])
                self.assertEqual(argv.count("S-17"), 1 if cfg.agent_resume_args else 0)
                self.assertIn("ask the person", argv)

    def test_a_fenced_client_carries_the_deny_list_in_every_command(self):
        for name, spec in agentclients.CLIENTS.items():
            if not spec.fenced or not spec.command:
                continue
            cfg = configured(name)
            with self.subTest(name):
                for command, interactive in ((spec.command, False), (spec.interactive_command, True)):
                    if not command:
                        continue
                    self.assertTrue(any("{disallowed_tools}" in a for a in command))
                    argv = " ".join(runner.agent_argv(cfg, "p", interactive=interactive))
                    for rule in ("Bash(factory engine flow answer*)", "Bash(factory engine flow discuss*)",
                                 "Bash(factory engine do discuss*)"):
                        self.assertIn(rule, argv)  # the agent can neither answer nor open a discussion

    def test_a_projects_own_command_offers_no_session_and_no_discussion(self):
        custom = agentclients.CLIENTS["custom"]
        self.assertEqual((custom.session_args, custom.resume_args, custom.interactive_command), ((), (), ()))
        cfg = configured("custom")
        self.assertEqual(runner.agent_argv(cfg, "fix it", session="S", resume=True), ["my-agent", "fix it"])


class StoreTest(unittest.TestCase):
    """T2: the session records in the state folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(Path(tmp.name) / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.run_id = "run-1"

    def test_the_newest_record_among_the_steps_wins_by_its_time_not_the_order_written(self):
        agentsession.keep(self.run_id, "revise-design", "claude", "the-revision", at=200)
        agentsession.keep(self.run_id, "design", "claude", "the-design", at=100)  # written last, recorded earlier
        self.assertEqual(agentsession.latest(self.run_id, ["design", "revise-design"], "claude"), "the-revision")
        self.assertEqual(agentsession.latest(self.run_id, ["design"], "claude"), "the-design")

    def test_another_client_a_damaged_record_or_none_is_no_session(self):
        agentsession.keep(self.run_id, "design", "claude", "the-design", at=100)
        self.assertEqual(agentsession.latest(self.run_id, ["design"], "codex"), "")
        self.assertEqual(agentsession.latest(self.run_id, ["build"], "claude"), "")
        self.assertEqual(agentsession.latest("another-run", ["design"], "claude"), "")
        for damaged in ("{", "[]", '{"client": "claude"}', '{"client": "claude", "session": "x", "at": "soon"}'):
            with self.subTest(damaged):
                (agentsession.folder(self.run_id) / "design.json").write_text(damaged)
                self.assertEqual(agentsession.latest(self.run_id, ["design"], "claude"), "")

    def test_an_empty_id_records_nothing_and_forget_removes_the_runs_records(self):
        agentsession.keep(self.run_id, "design", "claude", "")
        self.assertFalse(agentsession.folder(self.run_id).exists())
        agentsession.keep(self.run_id, "design", "claude", "the-design")
        agentsession.keep("other-run", "design", "claude", "theirs")
        agentsession.forget(self.run_id)
        self.assertFalse(agentsession.folder(self.run_id).exists())
        self.assertEqual(agentsession.latest("other-run", ["design"], "claude"), "theirs")  # only this run's
        agentsession.forget(self.run_id)  # twice: nothing to remove is fine

    def test_the_choice_resumes_what_is_wanted_else_starts_fresh_and_says_why(self):
        agentsession.keep(self.run_id, "design", "claude", "the-design", at=100)
        choose = lambda **kw: agentsession.choose(self.run_id, **{  # noqa: E731
            "step": "revise-design", "resume_from": "design", "own": False, "client": "claude", "can_resume": True,
            "can_name": True, **kw})
        self.assertEqual(choose(), agentsession.Choice("the-design", True, "resumed the design step's session"))
        agentsession.keep(self.run_id, "revise-design", "claude", "the-revision", at=200)
        self.assertEqual(choose().session, "the-revision")  # a second revision continues the first
        self.assertEqual(choose(own=True, resume_from="").session, "the-revision")  # a check sent back: its own
        for kw, why in (({"fresh": True}, "the session could not be resumed"),
                        ({"client": "codex"}, "no session to resume"),
                        ({"can_resume": False}, "no session to resume")):
            with self.subTest(**kw):
                fresh = choose(**kw)
                self.assertEqual((fresh.resume, fresh.said), (False, f"started fresh: {why}"))
                self.assertEqual(str(uuid.UUID(fresh.session)), fresh.session)  # named here: the client allows it
        self.assertEqual(choose(fresh=True, can_name=False).session, "")  # the client names its own
        first = agentsession.choose(self.run_id, "build", "", False, "claude", True, True)
        self.assertEqual((first.resume, first.said), (False, ""))  # nothing wanted: nothing to say


if __name__ == "__main__":
    unittest.main()
