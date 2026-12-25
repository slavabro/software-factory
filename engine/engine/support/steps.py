"""What the support blocks run (`factory engine support step NAME`), inside a flow run. Each makes one call of `Support`
and turns files into its arguments and its answer into files; the rules are the module's.

    open        claims the run's case (FACTORY_DATA_CASE) and writes what is known about it
    route       settles what the triage proposed
    mend        does the operation the case is set to
    file        keeps a diagnosis, and files the ticket for its fix
    escalate    makes the case a person's, and writes what their decision shows
    answer      records what they decided
    close       closes a case by hand
    merge       no case: the default branch into a factory branch (FACTORY_DATA_BRANCH), or `conflict`
    push        no case: the merged and checked branch to origin; the run that stopped on it goes on
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from temporalio.client import Client

from factory_runtime.support.core import model
from factory_runtime.support.core.support import NOTHING, Question, Support

from engine import ops
from engine.factory import config, flow as factory_flow, outputs, runlog, tasks_port, tasks_steps
from engine.settings import EngineSettings
from engine.support import service
from engine.support.adapters import EngineOperator, git, refused_branch, run_of


class StepError(Exception):
    """The step can't do its work; the message says why (the step fails with it)."""


@dataclass(frozen=True)
class Job:
    """What a step works with: its run, the project as the run's rules have it, and the composed department."""
    run: Any  # runlog.Run
    root: Path  # the project's served checkout
    cfg: Any
    settings: EngineSettings
    support: Support
    operator: EngineOperator
    env: Mapping[str, str]
    now: dt.datetime

    @property
    def out(self) -> Path:
        folder = Path(self.env["FACTORY_OUT"])
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def given(self, name: str) -> str:
        return self.env.get(f"FACTORY_DATA_{name.upper()}", "").strip()

    def case(self) -> model.Case:
        """The run's case, when it is one of its own project's."""
        id = self.given("case")
        case = self.support.log.get(int(id)) if id.isdigit() else None
        if case is None or case.project != self.run.project:
            raise StepError(f"{self.run.project} has no support case {id or '(none was given)'}")
        return case

    def read(self, name: str) -> dict[str, object]:
        """A file an agent step wrote: a JSON object, or why not, in words it can act on."""
        try:
            found = json.loads(Path(self.env.get(f"FACTORY_IN_{name.upper()}", "")).read_text())
        except (OSError, ValueError) as e:
            raise StepError(f"{name}.json could not be read: {e}") from None
        if not isinstance(found, dict):
            raise StepError(f"{name}.json must be a JSON object")
        return found


Said = tuple[str, str]  # (the step's summary, its outcome word or "")


def open_(job: Job) -> Said:
    case = job.case()
    what = job.support.open(case.id, job.run.id, job.given("step"), job.now)
    now = job.support.log.get(case.id) or case
    (job.out / "case.md").write_text(service.case_page(job.settings, job.support, job.root, job.cfg, now))
    if what == NOTHING:
        return f"Case {case.id}: nothing to do, it was taken, closed or changed meanwhile", NOTHING
    return f"Case {case.id}: {case.summary}", what if what == model.QUESTION else ""


def route(job: Job) -> Said:
    case = job.case()
    what = job.support.choose(case.id, job.run.id, job.read("triage"), job.now)
    said = {model.OPERATE: "an operation fits", model.DIAGNOSE: "its cause must be found",
            model.QUESTION: "a person is asked next", model.MERGE: "it is another open case's trouble",
            NOTHING: "nothing to do, it is no longer this run's"}[what]
    return f"Case {case.id}: {said}", "" if what == model.DIAGNOSE else what


def mend(job: Job) -> Said:
    case = job.case()
    done = job.support.mend(case.id, job.run.id, job.now)
    return f"Case {case.id}: {done.says}" + ("" if done.done else " (not done)"), ""


def file(job: Job) -> Said:
    case = job.case()
    key = job.support.file(case.id, job.run.id, job.read("diagnosis"), job.now)
    return f"Case {case.id}: " + (f"task {key} filed for the fix" if key else "no fix to file, a person is asked next"), ""


def _options(asked: Question, quiet_hours: int) -> list[dict[str, object]]:
    names = {"approved": f"Approve: {asked.offer.says if asked.offer else 'try again'}",
             "changes": "Ask for changes: try again with your note", "rejected": "Reject: leave it"}
    does = {"approved": (f"Support will {asked.offer.says}. If that does not hold, it may do it again while the "
                         "project's tries are left (asking you first if this operation is set to ask), then looks for "
                         "the cause, then asks you." if asked.offer
                         else "A new round: an operation if one fits, then a new diagnosis, which may file a new ticket."),
            "changes": "The same, and the diagnosis reads your words.",
            "rejected": f"The case closes, and the same cause stays quiet for {quiet_hours} hours."}
    undo = {"rejected": "it opens a new case if it fails after that"}
    return [{"label": label, "effect": does[key], "reversible": undo.get(key, "close the case"),
             "recommended": asked.recommended == key} for key, label in names.items()]


def _section(title: str, text: str) -> str:
    return f"## {title}\n\n{text.strip() or 'Nothing.'}\n"


def escalate(job: Job) -> Said:
    case = job.case()
    asked = job.support.ask(case.id, job.run.id, job.now)
    if asked is None:
        files = {"ask.md": "The case is no longer this run's: nothing is asked.\n", "finding.txt": f"{case.summary}\n",
                 "words.txt": "Nothing is asked.\n", "decisions.json": "[]", "unknown.json": "[]"}
    else:
        tried = "; ".join(asked.tried)
        files = {
            "finding.txt": " ".join(f"{case.summary}. {asked.finding}".split()) + "\n" if asked.finding
            else f"{case.summary}\n",
            "words.txt": f"Tried: {tried or 'nothing yet'}\n",
            "decisions.json": json.dumps([{"question": "What should support do about it?", "why": asked.recommendation,
                                           "status": "open",
                                           "options": _options(asked, job.support.policy.reopen_hours)}], indent=1),
            "unknown.json": json.dumps([asked.unknown] if asked.unknown else []),
            "ask.md": f"# {case.summary}\n\n" + "\n".join([
                _section("What is wrong", asked.finding or case.summary),
                _section("What was tried", "\n".join(f"- {t}" for t in asked.tried)),
                _section("What support recommends you do", asked.recommendation),
                _section("What is not known", asked.unknown)])}
    for name, text in files.items():
        (job.out / name).write_text(text)
    if asked is None:
        return f"Case {case.id}: nothing to ask, it is no longer this run's", NOTHING
    return f"Case {case.id}: you are asked" + ("" if asked.delivered else "; the notification was not delivered"), ""


def answer(job: Job) -> Said:
    case, outcome = job.case(), job.env.get("FACTORY_IN_DECISION", "")
    row = next((r for r in reversed(job.run.steps) if r.ended and r.result == outcome), None)
    if row is None:
        raise StepError("no decision was given in this run")
    note = next((str(o["note"]) for o in runlog.outputs(job.run.id) if o["seq"] == row.seq and o["note"]), "")
    after = job.support.answer(case.id, job.run.id, outcome, note, job.now)
    if after is None:
        return f"Case {case.id}: nothing to do, it is no longer this run's", ""
    return f"Case {case.id}: " + ("closed, left as it is" if after.state == model.CLOSED else "tried again"), ""


def close(job: Job) -> Said:
    case, reason = job.case(), job.given("reason")
    if not reason:
        raise StepError("say why the case is closed (its input `reason`)")
    if job.support.close(case.id, reason, job.now) is None:
        return f"Case {case.id} was closed already: {case.closed_why}", ""
    return f"Case {case.id} closed: {reason}", ""


def _branch(job: Job, owned: bool = False) -> tuple[str, Path]:
    """The factory branch the run works for, and the run's own worktree. `owned`: an open run on it is no refusal."""
    branch = job.given("branch")
    if branch == job.cfg.default_branch:
        raise StepError(f"{branch} is the default branch")
    if said := refused_branch(job.settings, job.root, branch, owned=owned):
        raise StepError(said)
    return branch, Path(job.run.root)


def _pushed(tree: Path, branch: str) -> bool:
    """Whether origin's branch is the worktree's HEAD already: this step's own push, when it is tried again."""
    there = git(tree, "ls-remote", "origin", f"refs/heads/{branch}").stdout.split()
    head = git(tree, "rev-parse", "HEAD").stdout.strip()
    return bool(there and head) and there[0] == head


def merge(job: Job) -> Said:
    branch, tree = _branch(job)
    main = f"origin/{job.cfg.default_branch}"
    done = git(tree, "merge", "--no-edit", main)
    if done.returncode == 0:
        return f"{main} is merged into {branch}", ""
    conflicts = git(tree, "diff", "--name-only", "--diff-filter=U").stdout.splitlines()
    if git(tree, "rev-parse", "--verify", "--quiet", "MERGE_HEAD").returncode == 0:
        git(tree, "merge", "--abort")
    if not conflicts:
        raise StepError(f"{main} could not be merged into {branch}: {(done.stderr or done.stdout).strip()[-300:]}")
    return f"{branch} conflicts with {main} in " + ", ".join(conflicts[:10]), "conflict"


def push(job: Job) -> Said:
    """Safe twice: when origin has the worktree's HEAD already, the push was done (a try that died before its result
    was recorded, after it resumed the run that now owns the branch), so it is not refused for that run."""
    tree = Path(job.run.root)
    pushed = _pushed(tree, job.given("branch"))
    branch, tree = _branch(job, owned=pushed)
    if not pushed and (done := git(tree, "push", "origin", f"HEAD:refs/heads/{branch}")).returncode:
        raise StepError(f"origin refused the push to {branch}: {(done.stderr or done.stdout).strip()[-300:]}")
    said, run = f"{branch} is up to date on origin", run_of(job.settings, branch)
    if run is None or run.result not in ("failed", "interrupted") and not factory_flow.asks_again(run):
        return said, ""
    try:
        return f"{said}; {job.operator.resume(run.id).says}", ""
    except Exception as e:  # noqa: BLE001 — the push stands whatever the run's resume says
        return f"{said}; run {run.id} could not be resumed: {str(e)[:200]}", ""


STEPS: dict[str, Callable[[Job], Said]] = {
    "open": open_, "route": route, "mend": mend, "file": file, "escalate": escalate, "answer": answer, "close": close,
    "merge": merge, "push": push}


def _leave(out: Path, summary: str, outcome: str) -> None:
    """The summary and the word in the step's result file, beside what a filed ticket already left there."""
    path = outputs.result_path(out)
    try:
        kept = json.loads(path.read_text())
    except (OSError, ValueError):
        kept = {}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**kept, "summary": summary, **({"outcome": outcome} if outcome else {})}))


async def main(client: Client, settings: EngineSettings, name: str, env: Mapping[str, str] | None = None,
               now: dt.datetime | None = None) -> int:
    """Run one step. On the engine's loop, with the step itself off it: what it asks of Temporal runs here."""
    env = os.environ if env is None else env
    try:
        run = await asyncio.to_thread(runlog.get, env.get("FACTORY_RUN", ""))
        if run is None or not env.get("FACTORY_OUT"):
            raise StepError("a support step runs inside a flow run (no FACTORY_RUN)")
        root = await asyncio.to_thread(ops.repo_root, settings, run.project)
        cfg = await asyncio.to_thread(config.governing, root, run.project, run.id)
        job = Job(run, root, cfg, settings, service.compose(client, settings, root, cfg),
                  EngineOperator(client, settings, cfg, root), env, now or service.now())
        summary, outcome = await asyncio.to_thread(STEPS[name], job)
        _leave(Path(env["FACTORY_OUT"]), summary, outcome)
    except (StepError, ValueError, OSError, ops.OpError, tasks_steps.StepError, tasks_port.TrackerError) as e:
        print(f"factory engine support step {name}: {e}", file=sys.stderr)
        return 1
    print(summary)
    return 0
