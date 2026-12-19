"""`factory engine support …`: the support cases and what support may do, and the verbs the support flows run."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from temporalio.client import Client

from engine import actions, ops
from engine.factory import config, flow as factory_flow, identity
from engine.settings import EngineSettings
from engine.support import service, steps


def add_parser(sub: Any) -> None:
    p = sub.add_parser("support", help="the support cases: what failed, what was tried and what comes next")
    verbs = p.add_subparsers(dest="support_action", required=True)
    ls = verbs.add_parser("list", help="every project's open cases")
    ls.add_argument("--all", action="store_true", help="the closed ones too")
    ls.add_argument("--json", action="store_true")
    verbs.add_parser("show", help="one case: what is known, what was tried, the log").add_argument("case", type=int)
    op = verbs.add_parser("operations", help="what support may do on its own, and how each is set")
    op.add_argument("--json", action="store_true")
    cl = verbs.add_parser("close", help="close a case by hand, through its flow")
    cl.add_argument("case", type=int)
    cl.add_argument("--reason", required=True)
    rp = verbs.add_parser("report", help="report something wrong in this repo's project: a case opens for it")
    rp.add_argument("--key", required=True, help="what names the cause: the same key is the same case")
    rp.add_argument("--title", required=True, help="what is wrong, in one line")
    verbs.add_parser("step", help="a support flow's step (what its blocks run)").add_argument("name", choices=steps.STEPS)


def when(at: str) -> str:
    return at[:16].replace("T", " ") + " UTC"


def as_data(board: service.Board) -> dict[str, Any]:
    """A project's support as data, in the words the CLI and the API share."""
    return {
        "project": board.project, "enabled": board.enabled, "problems": list(board.problems),
        "cases": [{"id": x.case.id, "kind": x.case.kind, "summary": x.case.summary, "tried": x.tried,
                   "state": x.state(when), "count": x.case.count, "since": x.case.opened, "seen": x.case.seen,
                   "run": x.case.run, "task": x.case.task, "data": dict(x.case.data)} for x in board.lines],
        "operations": [{"id": o.id, "says": o.says, "kinds": list(o.kinds), "mode": mode,
                        "mode_says": service.MODE_WORDS[mode]} for o, mode in board.operations]}


def boards(settings: EngineSettings, closed: bool = False) -> list[service.Board]:
    waiting = ops.waiting_ids(settings)
    return [service.board(settings, root, waiting, closed) for root in settings.repo_paths()]


def _list(settings: EngineSettings, a: argparse.Namespace) -> int:
    found = [as_data(b) for b in boards(settings, a.all) if b.enabled or b.lines]
    if a.json:
        print(json.dumps(found, indent=1))
        return 0
    for b in found:
        for problem in b["problems"]:
            print(f"Support is not working for {b['project']}: {problem}")
        for c in b["cases"]:
            print(f"{c['id']}  {b['project']}  {c['summary']}\n    {c['state']}; tried: {c['tried']}; seen {c['count']} "
                  f"time{'' if c['count'] == 1 else 's'}, since {when(c['since'])}")
    if not any(b["cases"] for b in found):
        print("No support cases." if a.all else "No open support cases." if found else "No project has support on.")
    return 0


def _operations(settings: EngineSettings, a: argparse.Namespace) -> int:
    found = [as_data(b) for b in boards(settings) if b.enabled]
    if a.json:
        print(json.dumps([{k: b[k] for k in ("project", "problems", "operations")} for b in found], indent=1))
        return 0
    for b in found:
        print(b["project"])
        for o in b["operations"]:
            print(f"  {o['id']}: {o['says']} ({', '.join(o['kinds'])}): {o['mode_says']}")
    if not found:
        print("No project has support on.")
    return 0


def _project_of(settings: EngineSettings, case_id: int) -> str:
    case = service.case_log(settings).get(case_id)
    if case is None:
        raise ops.OpError(f"no support case {case_id}")
    return case.project


async def cmd_support(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    if a.support_action == "step":
        return await steps.main(client, settings, a.name)
    if a.support_action == "list":
        return await asyncio.to_thread(_list, settings, a)
    if a.support_action == "operations":
        return await asyncio.to_thread(_operations, settings, a)
    person = not factory_flow.inside_step()
    if a.support_action == "report":
        root = ops.repo_root(settings, identity.of(Path.cwd()))
        if not config.load_committed(root).support.enabled:
            raise ops.OpError(f"support is off for {identity.of(root)}: nothing takes the report")
        await ops.emit_event(client, settings, "support.reported", str(root), {"key": a.key, "title": a.title},
                             person=person)
        print(f"reported: {a.title}")
        return 0
    project = _project_of(settings, a.case)
    if a.support_action == "close":
        done = await actions.act(client, settings, project, "support.close",
                                 given={"case": str(a.case), "reason": a.reason}, person=person)
        print(f"started: {done.workflow_id}")
        return 0
    root = ops.repo_root(settings, project)
    cfg = config.load_committed(root)
    support = service.compose(client, settings, root, cfg)
    case = support.log.get(a.case)
    assert case is not None
    sys.stdout.write(await asyncio.to_thread(service.case_page, settings, support, root, cfg, case))
    return 0
