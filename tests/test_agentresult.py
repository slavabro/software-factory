"""What an agent session said and what it was refused (sfactory/agentresult.py), and the `[agent]` keys that choose how
its output is read."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import agentresult, config, runner  # noqa: E402

REPLY = {"result": "I could not read the task.", "is_error": False, "permission_denials": [
    {"tool_name": "Bash", "tool_input": {"command": "scripts/factory task show 221"}},
    {"tool_name": "Bash", "tool_input": {"command": "gh issue view 221 --repo o/r"}},
    {"tool_name": "Bash", "tool_input": {"command": "make ci"}},
    {"tool_name": "WebFetch", "tool_input": {"url": "https://example.com"}}]}
GARBAGE = ["", "\n", "{", '{"result":', '{"result": 1', "[]", "null", '{"result": null}', "\x00\xff", "x" * 100_000,
           '{"result": "ok", "permission_denials": [1, null, {"tool_name": 3}, {"tool_input": []}]}']


class EveryFormatTest(unittest.TestCase):
    def test_a_reader_never_raises_and_keeps_what_it_cannot_read(self):
        for name, read in agentresult.FORMATS.items():
            for raw in GARBAGE:
                with self.subTest(format=name, raw=raw[:20]):
                    got = agentresult.read(name, raw)
                    self.assertIsInstance(got, agentresult.AgentResult)
                    self.assertIsInstance(got.message, str)
        for name in agentresult.FORMATS:
            self.assertEqual(agentresult.read(name, "killed half way").message, "killed half way")
        self.assertEqual(agentresult.read("no-such-format", "plain").message, "plain")

    def test_a_format_that_has_no_structure_reports_no_refusals(self):
        self.assertEqual(agentresult.read("text", json.dumps(REPLY)).denials, ())


class ClaudeJsonTest(unittest.TestCase):
    def test_the_message_and_every_refusal_are_read_after_warning_lines(self):
        raw = 'Plugin "x" is enabled but not installed\n' + json.dumps(REPLY) + "\n"
        got = agentresult.read("claude-json", raw)
        self.assertEqual(got.message, "I could not read the task.")
        self.assertEqual([(d.tool, d.what) for d in got.denials],
                         [("Bash", "scripts/factory task show 221"), ("Bash", "gh issue view 221 --repo o/r"),
                          ("Bash", "make ci"), ("WebFetch", "")])
        self.assertFalse(got.failed)

    def test_the_last_session_counts_when_a_retry_appended_to_the_same_output(self):
        first = json.dumps({**REPLY, "result": "first"})
        second = json.dumps({"result": "second", "permission_denials": []})
        got = agentresult.read("claude-json", first + "\n" + second + "\n")
        self.assertEqual((got.message, got.denials), ("second", ()))

    def test_a_session_the_client_calls_an_error_says_so(self):
        self.assertTrue(agentresult.read("claude-json", json.dumps({"result": "x", "is_error": True})).failed)

    def test_the_rule_that_would_allow_a_refusal(self):
        rule = lambda tool, what="": agentresult.Denial(tool, what).rule()  # noqa: E731
        self.assertEqual(rule("Bash", "scripts/factory task show 221"), "Bash(scripts/factory task show *)")
        self.assertEqual(rule("Bash", "make ci"), "Bash(make ci)")  # short: exactly, never `make *`
        self.assertEqual(rule("WebFetch"), "WebFetch")

    def test_the_reason_names_each_rule_once_and_stays_short(self):
        denials = tuple(agentresult.Denial("Bash", f"tool{i} run now {i}") for i in range(12)) * 2
        said = agentresult.blocked(denials)
        self.assertIn("refused 24 commands", said)
        self.assertIn("and 4 more", said)
        self.assertEqual(said.count("Bash(tool0 run now *)"), 1)


FIXTURES = Path(__file__).parent / "fixtures"


def event(kind: str, *items: dict, **top) -> str:
    return json.dumps({"type": kind, "message": {"content": list(items)}, **top})


def shell(call: str, command: str) -> str:
    return event("assistant", {"type": "tool_use", "id": call, "name": "Bash", "input": {"command": command}})


def answer(call: str, text: str, error: bool) -> str:
    return event("user", {"type": "tool_result", "tool_use_id": call, "content": text, "is_error": error})


class ClaudeStreamTest(unittest.TestCase):
    """`claude -p --output-format stream-json --verbose`, from recorded streams and built ones."""

    def read(self, *lines: str) -> agentresult.AgentResult:
        return agentresult.read("claude-stream", "\n".join(lines) + "\n")

    def test_a_recorded_session_where_the_box_refused_a_command(self):
        got = agentresult.read("claude-stream", (FIXTURES / "stream-box.jsonl").read_text())
        self.assertEqual([(b.command, "operation not permitted" in b.line) for b in got.boxed],
                         [("ps -o pid= -p 1", True)])
        self.assertEqual((got.trail, got.denials, got.failed), (("ps -o pid= -p 1",), (), False))
        self.assertIn("sandbox", got.message)
        note = agentresult.boxed_note(got.boxed)
        self.assertEqual(note.count("`ps -o pid= -p 1`"), 1)
        self.assertIn("must_run", note)

    def test_a_recorded_ordinary_session_has_no_refusal_and_its_trail(self):
        got = agentresult.read("claude-stream", (FIXTURES / "stream-ok.jsonl").read_text())
        self.assertEqual((got.boxed, got.trail, got.failed), ((), ("sleep 6", "echo done"), False))
        self.assertTrue(got.message.startswith("ok"))

    def test_the_final_event_gives_what_claude_json_gives(self):
        final = {"type": "result", **REPLY}
        stream = self.read(shell("1", "make ci"), json.dumps(final))
        old = agentresult.read("claude-json", json.dumps(REPLY))
        self.assertEqual((stream.message, stream.denials, stream.failed), (old.message, old.denials, old.failed))
        self.assertTrue(self.read(json.dumps({"type": "result", "result": "x", "is_error": True})).failed)

    def test_the_same_words_where_they_are_not_a_box_refusal_are_not_one(self):
        said = "Operation not permitted: ps"
        for lines in (
            [shell("1", "echo hi"), answer("1", said, False)],  # a passing command printed it
            [event("assistant", {"type": "text", "text": said})],  # the agent's own words
            [shell("1", "cat expected.txt"), answer("1", "fine", False)],
            [event("assistant", {"type": "tool_use", "id": "9", "name": "Read", "input": {}}), answer("9", said, True)],
        ):
            with self.subTest(lines=lines[0][:60]):
                self.assertEqual(self.read(*lines).boxed, ())

    def test_a_failed_test_run_that_printed_the_refusal_many_times_is_one_note(self):
        noisy = "\n".join(f"PermissionError: [Errno 1] Operation not permitted: 'ps' ({n})" for n in range(80))
        got = self.read(shell("1", "python -m unittest"), answer("1", noisy, True))
        self.assertEqual(len(got.boxed), 1)
        self.assertEqual(agentresult.boxed_note(got.boxed).count("python -m unittest"), 1)

    def test_sqlite_refusing_a_folder_is_a_box_refusal_only_in_a_failed_shell_result(self):
        said = "sqlite3.OperationalError: unable to open database file"
        got = self.read(shell("1", "python -m unittest tests.x"), answer("1", said, True))
        self.assertEqual([b.command for b in got.boxed], ["python -m unittest tests.x"])
        for lines in (
            [shell("1", "echo hi"), answer("1", said, False)],  # a passing command printed it
            [event("assistant", {"type": "text", "text": said})],  # the agent's own words
            [shell("1", "sqlite3 missing.db"), answer("1", "Error: unable to open", True)],  # other words
        ):
            with self.subTest(lines=lines[0][:60]):
                self.assertEqual(self.read(*lines).boxed, ())

    def test_a_killed_agent_leaves_its_last_words_and_its_trail(self):
        got = self.read(shell("1", "make build"), event("assistant", {"type": "text", "text": "Running the build now."}),
                        '{"type": "assistant", "message": {"content": [{"type": "tex')  # cut mid-line
        self.assertEqual((got.message, got.trail), ("Running the build now.", ("make build",)))
        self.assertIn("make build", agentresult.trail_note(got.trail, 20, ""))

    def test_the_trail_is_an_excerpt_that_says_where_every_command_is(self):
        note = agentresult.trail_note(tuple(f"cmd {n}" for n in range(30)), 20, "/runs/r/agent.jsonl")
        self.assertTrue(note.startswith("its commands:\n(last 20 of 30 lines; whole: /runs/r/agent.jsonl)\n"), note)
        self.assertIn("cmd 29", note)
        self.assertNotIn("cmd 9`", note)
        self.assertEqual(agentresult.trail_note(("make build",), 20, "/x"), "its commands:\n- `make build`")


# Written from each client's documented events, trimmed, not captured: a person replaces Claude's with what
# `claude -p --session-id <uuid>` then `claude -p --resume <uuid>` print (design #456, Constraints & Verification).
SESSIONS = FIXTURES / "agent-sessions"


def use(id_: str, tool: str, **given: str) -> str:
    return json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": id_, "name": tool, "input": given}]}})


def failed(id_: str, text: str) -> str:
    return json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": id_, "is_error": True, "content": text}]}})


class RepeatsTest(unittest.TestCase):
    """A failing call made again, failing the same way, with nothing that could change the work between: a cause the
    session's own record tells without guessing (agentresult.Repeats). Only a format that declares its read-only tools
    tells it at all."""

    def seen(self, *lines: str, fmt: str = "claude-stream", chunks: int = 1) -> str:
        text = "".join(line + "\n" for line in lines)
        repeats = agentresult.Repeats(fmt)
        size = max(1, len(text) // chunks + 1)
        found = ""
        for start in range(0, len(text), size):  # fed as the heartbeat reads it: lines cut anywhere
            found = repeats.feed(text[start:start + size]) or found
        return found

    def test_the_same_failure_with_only_reads_between_is_seen(self):
        fact = self.seen(use("1", "Bash", command="pytest -x"), failed("1", "1 failed: test_a"),
                         use("2", "Read", file_path="a.py"),
                         use("3", "Bash", command="pytest -x"), failed("3", "1 failed: test_a"), chunks=7)
        self.assertIn("pytest -x", fact)
        self.assertIn("failed the same way twice with nothing changed between", fact)
        self.assertIn("1 failed: test_a", fact)

    def test_a_change_between_or_another_failure_is_not(self):
        for between, second in (([use("2", "Edit", file_path="a.py")], "1 failed: test_a"),
                                ([use("2", "Bash", command="sed -i s/a/b/ a.py")], "1 failed: test_a"),
                                ([], "2 failed: test_a, test_b")):
            with self.subTest(between=between, second=second):
                self.assertEqual(self.seen(use("1", "Bash", command="pytest -x"), failed("1", "1 failed: test_a"),
                                           *between, use("3", "Bash", command="pytest -x"), failed("3", second)), "")

    def test_a_format_that_declares_no_read_only_tools_tells_nothing(self):
        self.assertEqual(self.seen(use("1", "Bash", command="x"), failed("1", "e"), use("2", "Bash", command="x"),
                                   failed("2", "e"), fmt="codex-json"), "")


def retry(delay: int) -> str:
    return json.dumps({"type": "system", "subtype": "api_retry", "attempt": 1, "retry_delay_ms": delay,
                       "error": "overloaded", "uuid": "r1"})


def done(id_: str) -> str:
    return json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": id_, "content": "ok"}]}})


class HeardTest(unittest.TestCase):
    """What a session is doing, as its own record says (agentresult.Heard), and the bound that state itself declares:
    a tool call that names its own timeout, or the client's cited default for one. Nothing else has a bound."""

    def doing(self, *lines: str, env: dict[str, str] | None = None, fmt: str = "claude-stream") -> agentresult.Doing:
        heard = agentresult.Heard(fmt, env or {})
        heard.feed("".join(line + "\n" for line in lines))
        return heard.doing

    def test_a_shell_call_in_flight_declares_its_own_timeout_or_the_clients_default(self):
        own = self.doing(use("1", "Bash", command="pytest -x", timeout=300000))
        self.assertEqual((own.bound_ms, own.key), (300000, "1"))
        self.assertIn("a Bash call in flight: pytest -x", own.what)
        self.assertEqual(self.doing(use("1", "Bash", command="make")).bound_ms, 120000)  # the client's cited default
        self.assertEqual(self.doing(use("1", "Bash", command="make"), env={"BASH_DEFAULT_TIMEOUT_MS": "5000"}).bound_ms,
                         5000)

    def test_a_call_answered_a_tool_with_no_bound_a_retry_or_a_stream_declare_none(self):
        for lines in ((use("1", "Bash", command="make"), done("1")), (use("1", "WebFetch", url="https://x"),),
                      (retry(30000),), ()):
            with self.subTest(lines=lines):
                self.assertIsNone(self.doing(*lines).bound_ms)
        self.assertIn("waiting on the model", self.doing(use("1", "Bash", command="make"), done("1")).what)
        self.assertIn("retries the model request", self.doing(retry(30000)).what)

    def test_a_format_that_reads_no_events_hears_nothing(self):
        self.assertEqual(self.doing(use("1", "Bash", command="x"), fmt="codex-json").what, "")


class SessionTest(unittest.TestCase):
    """T3: the session a client's output names, from the kept samples (`claude -p --session-id`, then `--resume`;
    `codex exec --json`)."""

    def test_claude_names_the_session_it_was_given_and_the_one_it_resumed(self):
        new = agentresult.read("claude-stream", (SESSIONS / "claude-new.jsonl").read_text())
        resumed = agentresult.read("claude-stream", (SESSIONS / "claude-resumed.jsonl").read_text())
        self.assertEqual(new.session, "3f9a1c2e-7b4d-4e8a-9c61-2d5f0b8e4a17")
        self.assertEqual(resumed.session, new.session)
        self.assertEqual((new.message, new.trail, new.failed), ("Wrote the design to design.md.", ("ls docs",), False))

    def test_claude_names_it_before_the_session_ends(self):
        first = (SESSIONS / "claude-new.jsonl").read_text().splitlines()[0]  # what the engine reads while it runs
        self.assertEqual(agentresult.read("claude-stream", first + "\n").session, "3f9a1c2e-7b4d-4e8a-9c61-2d5f0b8e4a17")
        self.assertEqual(agentresult.read("claude-json", json.dumps({**REPLY, "session_id": "s-9"})).session, "s-9")

    def test_codex_names_its_thread_and_its_last_message(self):
        got = agentresult.read("codex-json", (SESSIONS / "codex-exec.jsonl").read_text())
        self.assertEqual((got.session, got.message, got.failed),
                         ("0199a213-81c0-7800-8aa1-bbab2a035a53", "Wrote the design to design.md.", False))
        cut = (SESSIONS / "codex-exec.jsonl").read_text().splitlines()[0] + "\n"  # killed after it named the thread
        self.assertEqual(agentresult.read("codex-json", cut).session, "0199a213-81c0-7800-8aa1-bbab2a035a53")

    def test_a_codex_turn_that_failed_says_so(self):
        raw = "\n".join(json.dumps(e) for e in ({"type": "thread.started", "thread_id": "t-1"},
                                                 {"type": "turn.failed", "error": {"message": "stream error"}}))
        self.assertEqual((agentresult.read("codex-json", raw).failed, agentresult.read("codex-json", raw).session),
                         (True, "t-1"))

    def test_output_that_names_no_session_has_none(self):
        for name in agentresult.FORMATS:
            for raw in GARBAGE:
                with self.subTest(format=name, raw=raw[:20]):
                    self.assertEqual(agentresult.read(name, raw).session, "")


class StepResultTest(unittest.TestCase):
    """The step's typed result, `done` or `blocked` with a question, as each client returns it; none is the contract's
    failure, which the reader says by giving none, never by guessing from the words."""

    DONE, BLOCKED = {"status": "done"}, {"status": "blocked", "question": "Which of the two tables is the source?"}

    def test_claude_returns_it_as_structured_output_and_the_message_stays_its_words(self):
        for fmt, final in (("claude-stream", lambda d: json.dumps({"type": "result", "result": json.dumps(d),
                                                                     "structured_output": d})),
                           ("claude-json", lambda d: json.dumps({"result": json.dumps(d), "structured_output": d}))):
            with self.subTest(fmt):
                said = event("assistant", {"type": "text", "text": "Wrote the plan."})
                got = agentresult.read(fmt, said + "\n" + final(self.DONE) + "\n")
                self.assertEqual(got.answer, agentresult.Answer("done"))
                if fmt == "claude-stream":
                    self.assertEqual(got.message, "Wrote the plan.")
                asked = agentresult.read(fmt, final(self.BLOCKED) + "\n").answer
                self.assertEqual(asked, agentresult.Answer("blocked", self.BLOCKED["question"]))

    def test_a_text_client_says_it_on_its_last_line(self):
        got = agentresult.read("text", "built it\n" + json.dumps(self.BLOCKED) + "\n")
        self.assertEqual((got.answer, got.message), (agentresult.Answer("blocked", self.BLOCKED["question"]), "built it"))
        self.assertIsNone(agentresult.read("text", json.dumps(self.DONE) + "\nthen more words\n").answer)

    def test_codex_says_it_in_its_last_message(self):
        raw = "\n".join(json.dumps(e) for e in (
            {"type": "thread.started", "thread_id": "t-1"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(self.DONE)}}))
        self.assertEqual(agentresult.read("codex-json", raw).answer, agentresult.Answer("done"))

    def test_none_given_or_one_that_is_not_the_contract_is_none(self):
        bad = [None, {}, {"status": "maybe"}, {"status": "blocked"}, {"status": "blocked", "question": "  "},
               ["done"], "done"]
        for given in bad:
            with self.subTest(given=given):
                self.assertIsNone(agentresult.answer_of(given))
                final = json.dumps({"type": "result", "result": "x", **({"structured_output": given} if given else {})})
                self.assertIsNone(agentresult.read("claude-stream", final + "\n").answer)
        for name in agentresult.FORMATS:
            for raw in GARBAGE:
                with self.subTest(format=name, raw=raw[:20]):
                    self.assertIsNone(agentresult.read(name, raw).answer)

    def test_the_schema_is_what_the_reader_takes(self):
        schema = agentresult.SCHEMA
        self.assertEqual(schema["properties"]["status"]["enum"], list(agentresult.STATUSES))
        self.assertEqual(schema["required"], ["status"])
        self.assertTrue(all(p.get("description") for p in schema["properties"].values()))  # the agent reads what each means


class SettleTest(unittest.TestCase):
    """runner.settle_agent_output: the digest a stopped or finished step leaves, from the one raw file every step shares."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "run.log"
        self.raw = self.log.with_suffix(".agent.raw")
        self.digest = self.log.with_suffix(".agent.md")
        self.cfg = config.Config(Path(tmp.name), agent_result="claude-stream")

    def settle(self, **kw):
        from sfactory import runner
        return runner.settle_agent_output(self.cfg, self.log, **kw)

    def test_only_this_attempts_output_is_read_not_the_steps_before_it(self):
        earlier = json.dumps({"type": "result", "result": "the earlier step's answer", "is_error": False}) + "\n"
        self.raw.write_text(earlier)
        mine = event("assistant", {"type": "text", "text": "Halfway through."}) + "\n"
        with open(self.raw, "a") as f:
            f.write(mine)
        got = self.settle(stop="cancelled", since=len(earlier), attempt=1)
        self.assertEqual(got.message, "Halfway through.")  # not the earlier step's final answer
        self.assertNotIn("earlier step", self.digest.read_text())

    def test_a_retried_step_adds_an_attempt_section_and_never_overwrites_or_doubles(self):
        self.raw.write_text(shell("1", "make a") + "\n")
        self.settle(stop="signal", since=0, attempt=1)
        size = self.raw.stat().st_size
        with open(self.raw, "a") as f:
            f.write(shell("2", "make b") + "\n")
        self.settle(stop=None, since=size, attempt=2)
        text = self.digest.read_text()
        self.assertEqual((text.count("## attempt 1"), text.count("## attempt 2")), (1, 1))
        self.assertLess(text.index("make a"), text.index("## attempt 2"))
        self.assertIn("stopped by a signal", text)

    def test_every_stop_has_its_words_and_an_agent_that_said_nothing_is_still_a_digest(self):
        from sfactory import runner
        self.assertEqual(sorted(runner.STOPS), ["cancelled", "signal", "stuck"])  # no wall time stops an agent
        self.settle(stop="cancelled", attempt=1)
        self.assertIn("Stopped: the step was cancelled", self.digest.read_text())


class PartsTest(unittest.TestCase):
    ALLOWED = ["Read", "Bash(grep *)", "Bash(mkdir *)", "Bash(cp *)", "Bash(ls *)", "Bash(cat *)", "Bash(head *)", "Bash(sed *)"]

    def test_a_line_is_its_simple_commands(self):
        line = "mkdir -p a b\ncd a\ncat > d.md <<'EOF'\n# x; rm -rf y | z\nEOF\ngrep -n foo f | head; ls && pwd || true"
        self.assertEqual(agentresult.simple_commands(line),
                         ["mkdir -p a b", "cd a", "cat > d.md <<'EOF'", "grep -n foo f", "head", "ls", "pwd", "true"])

    def test_only_the_parts_the_allow_list_misses_get_a_rule(self):
        denial = agentresult.Denial("Bash", "grep -rn foo . | head; scripts/factory task show 221; mkdir -p x")
        said = agentresult.blocked((denial,), self.ALLOWED)
        self.assertIn("Bash(scripts/factory task show *)", said)
        self.assertNotIn("grep", said)
        self.assertNotIn("mkdir", said)

    def test_a_refusal_the_list_would_permit_is_about_where_it_reached(self):
        denial = agentresult.Denial("Bash", "mkdir -p /elsewhere/out && cp a /elsewhere/out")
        said = agentresult.blocked((denial,), self.ALLOWED)
        self.assertIn("dir_args", said)
        self.assertNotIn("extra_allowed_tools", said)

    def test_without_an_allow_list_every_part_is_named(self):
        said = agentresult.blocked((agentresult.Denial("Bash", "a one; b two"),))
        self.assertIn("Bash(a one)", said)
        self.assertIn("Bash(b two)", said)


def refused(command: str) -> bool:
    """What the client makes of a command line under the factory's own deny list: a part it matches refuses it."""
    return any(agentresult.covered(part, runner.FLOW_DENIED) for part in agentresult.simple_commands(command))


class TheMarkerStays(unittest.TestCase):
    """Every flow agent is denied what clears or shows the variable that marks a flow step, and nothing wider: setting a
    variable of its own is no part of that."""

    def test_setting_a_variable_runs_and_clearing_or_showing_the_environment_does_not(self):
        for line in ("export FOO=1", "export FACTORY_OUT=/x/report-1", "export PYTHONPATH=plugins/factory; make ci"):
            self.assertFalse(refused(line), line)
        for line in ("export -n FACTORY_FLOW_RUN", "export -n X", "export", "export -p", "env", "env | head",
                     "env -i factory pr queue 7", "env -u X sh", "printenv", "unset X", "echo $FACTORY_FLOW_RUN"):
            self.assertTrue(refused(line), line)


class GivenRulesTest(unittest.TestCase):
    """A refusal is read against the rules the session was given: a sandboxed session may run the whole shell, so only a
    deny rule (the factory's own, or the project's) or the client's own reach refuses it."""

    def rules(self, **over) -> tuple[list[str], list[str]]:
        cfg = config.Config(root=Path("/r"), project="p", default_branch="main")
        for k, v in over.items():
            setattr(cfg, k, v)
        return runner.given(cfg, sandboxed=True)

    def said(self, command: str, worked: bool = False, **over) -> str:
        allowed, denied = self.rules(**over)
        return agentresult.blocked((agentresult.Denial("Bash", command),), allowed, denied, runner.FLOW_DENIED, worked)

    def test_a_part_the_factory_denies_is_named_with_its_cause_and_no_setting_is_offered(self):
        said = self.said("env | head")
        self.assertIn("`env`", said)
        self.assertIn("denied to every flow agent", said)
        self.assertNotIn("head", said)  # the shell is allowed whole: `head` was never refused
        self.assertNotIn("extra_allowed_tools", said)

    def test_a_part_the_project_denies_names_its_setting(self):
        said = self.said("sudo make install")
        self.assertIn("`sudo make install`", said)
        self.assertIn("`[agent] disallowed_tools`", said)
        self.assertNotIn("extra_allowed_tools", said)

    def test_needed_is_said_only_when_the_step_failed_for_it(self):
        failed, went_on = self.said("env"), self.said("env", worked=True)
        self.assertIn("it needed, so the step cannot have done its work", failed)
        self.assertNotIn("needed", went_on)
        self.assertNotIn("cannot have done", went_on)
        self.assertIn("the step produced its work another way, so it goes on", went_on)

    def test_the_rules_given_are_the_sessions_own(self):
        allowed, denied = self.rules()
        self.assertEqual(allowed[-1], "Bash")  # sandboxed: the shell whole
        self.assertIn("Bash(git push* main)", denied)  # the default branch filled in, as the session gets it
        self.assertTrue(set(runner.FLOW_DENIED) <= set(denied))
        argv = runner.agent_argv(config.Config(root=Path("/r"), project="p", default_branch="main"), "x")
        self.assertIn(",".join(runner.given(config.Config(root=Path("/r"), project="p", default_branch="main"))[1]),
                      argv)


class DirArgsTest(unittest.TestCase):
    def argv(self, toml: str, **kw) -> list[str]:
        from sfactory import runner
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".factory.toml").write_text(toml)
            return runner.agent_argv(config.load(Path(tmp)), "p", **kw)

    def test_each_folder_is_given_to_the_agent(self):
        argv = self.argv("", dirs=("/x/one", "/x/two"))
        self.assertEqual([(a, b) for a, b in zip(argv, argv[1:]) if a == "--add-dir"],
                         [("--add-dir", "/x/one"), ("--add-dir", "/x/two")])

    def test_none_given_adds_nothing_and_a_client_may_have_no_flag(self):
        self.assertNotIn("--add-dir", self.argv(""))
        self.assertEqual(self.argv("[agent]\ndir_args = []\n", dirs=("/x",)), self.argv("[agent]\ndir_args = []\n"))


class ResultArgsTest(unittest.TestCase):
    """A flow step asks its agent for its result by the client's own structured output (`[agent] result_args`)."""

    def test_each_client_is_asked_its_own_way_and_only_when_a_step_wants_it(self):
        from sfactory import agentclients, runner
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            schema = root / "result-schema.json"
            (root / ".factory.toml").write_text("")
            cfg = config.load(root)
            argv = runner.agent_argv(cfg, "p", result_schema=schema)
            given = argv[argv.index("--json-schema") + 1]
            self.assertEqual(json.loads(given), agentresult.SCHEMA)
            self.assertNotIn("--json-schema", runner.agent_argv(cfg, "p"))  # not a flow step: no result asked
            cfg.agent_result_args = list(agentclients.CLIENTS["codex"].result_args)
            argv = runner.agent_argv(cfg, "p", result_schema=schema)
            self.assertEqual(argv[argv.index("--output-schema") + 1], str(schema))
            (root / ".factory.toml").write_text('[agent]\ncommand = ["x", "{prompt}"]\n')
            self.assertEqual(runner.agent_argv(config.load(root), "p", result_schema=schema), ["x", "p"])

    def test_the_schema_file_is_written_in_the_runs_folder(self):
        from sfactory import runner
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".factory.toml").write_text('[agent]\ncommand = ["sh", "{prompt}"]\nresult_args = ["--schema", "{result_schema_file}"]\n')
            argv, _ = runner.agent_invocation(config.load(root), "p", root, {"PATH": "/bin:/usr/bin"}, result=True)
            written = Path(argv[argv.index("--schema") + 1])
            self.assertEqual(json.loads(written.read_text()), agentresult.SCHEMA)


class DidWorkTest(unittest.TestCase):
    def setUp(self):
        import subprocess
        from sfactory import outputs, runner
        self.runner, self.outputs = runner, outputs
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tree = Path(self.tmp.name) / "tree"
        self.tree.mkdir()
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *args], cwd=self.tree, check=True)
        self.before = outputs.snapshot(self.tree)

    def test_a_step_that_changed_nothing_produced_nothing(self):
        self.assertFalse(self.runner.did_work(self.tree, self.before, [], 0))

    def test_a_changed_tree_is_work_even_when_the_agent_committed_it(self):
        (self.tree / "a.md").write_text("x")
        self.assertTrue(self.runner.did_work(self.tree, self.before, [], 0))

    def test_a_file_in_the_run_folder_is_work(self):
        folder = Path(self.tmp.name) / "out"
        folder.mkdir()
        (folder / "design.md").write_text("x")
        self.assertTrue(self.runner.did_work(self.tree, self.before, [folder], 0))
        self.assertFalse(self.runner.did_work(self.tree, self.before, [folder], 4_000_000_000))  # older than the step


class ConfigTest(unittest.TestCase):
    def load(self, toml: str) -> config.Config:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".factory.toml").write_text(toml)
            return config.load(Path(tmp))

    def test_the_default_agent_prints_json_and_is_read_as_json(self):
        cfg = self.load("")
        self.assertEqual(cfg.agent_command[-3:], ["--output-format", "stream-json", "--verbose"])
        self.assertEqual((cfg.agent_result, cfg.agent_on_denied), ("claude-stream", "fail"))

    def test_a_command_a_repo_sets_is_read_as_text_unless_it_says_otherwise(self):
        self.assertEqual(self.load('[agent]\ncommand = ["x"]\n').agent_result, "text")
        self.assertEqual(self.load('[agent]\ncommand = ["x"]\nresult = "claude-json"\n').agent_result, "claude-json")

    def test_a_format_or_policy_that_does_not_exist_is_refused(self):
        for body, word in (('result = "yaml"', "agent.result"), ('on_denied = "ignore"', "agent.on_denied")):
            with self.subTest(body), self.assertRaisesRegex(config.ConfigError, word):
                self.load(f"[agent]\n{body}\n")


if __name__ == "__main__":
    unittest.main()
