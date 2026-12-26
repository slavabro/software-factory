"""`factory task …` for a project whose tasks live in a tracker (`.factory/tasks.toml`; docs/designs/backlog.md).

    factory task board [--view board|list|plan] [--q TEXT] [--kind K] [--department D] [--bucket B] [--priority P]
                       [--size S] [--column C] [--blocked] [--in-flow] [--has-pr] [--days N] [--lanes L] [--json]
    factory task show KEY [--json]               a task: every field, its comments, its links, its runs, what it can run
    factory task new --title T [--kind K] [--bucket B] [--priority P] [--size S] [--body-file F] [--preview]
    factory task run KEY [--flow ID] [--preview] start the task: its kind's flow, or another that takes it
    factory task change KEY [--title T] [--kind K] [--bucket B] [--priority P] [--size S] [--preview]
    factory task drop KEY --reason TEXT [--preview]
    factory task approve KEY [--preview]         move it to Approved · To do
    factory task unapprove KEY [--preview]       move it back to Open
    factory task sync [--full]                   the engine's feed reads the tracker now
    factory task check                           the settings, the tracker's mapping, the bound flows
    factory task setup                           make what the mapping needs in the tracker (labels, milestones)
    factory task migrate --from FILE [--dry-run] the move job's step: tasks from a JSON file into the tracker
    factory task step NAME                       what a task block runs inside a flow (sfactory/tasks/steps.py)

Reads come from the projection the engine's feed keeps (a terminal never waits on the tracker); every change is the
action's flow run in the engine (`factory engine task act`), the same as the Desk's buttons and the API.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .. import board as board_mod
from .. import sdlc
from ..config import Config
from . import migrate, settings as settings_mod, steps
from .model import STATUS_WORDS
from .port import TrackerError, open_tracker


def _engine(args: list[str]) -> int:
    from .. import engine

    return engine.main(["task", *args])


def _act(cfg: Config, action: str, task: str, inputs: dict[str, str], flow: str = "", preview: bool = False,
         as_json: bool = False, images: list[str] | None = None) -> int:
    argv = ["plan" if preview else "act", "--project", cfg.project, "--action", action]
    argv += ["--task", task] if task else []
    argv += ["--flow", flow] if flow else []
    for name, value in inputs.items():
        if value:
            argv += ["--input", f"{name}={value}"]
    for image in images or []:
        argv += ["--image", image]
    return _engine(argv + (["--json"] if as_json else []))


def _filters(a: argparse.Namespace) -> board_mod.Filters:
    query = {k: str(v) for k, v in vars(a).items() if isinstance(v, str) and v}
    query.update({k: "1" for k in ("blocked", "in_flow", "has_pr") if getattr(a, k, False)})
    return board_mod.Filters.parse(query)


def _when(iso: str) -> str:
    return iso[:10] if iso else ""


def card_line(c: board_mod.Card, board: board_mod.Board) -> str:
    t = c.task
    marks = []
    if c.run:
        marks.append(f"◆ waits for you at {c.run.step}" if c.waits else f"▶ {c.run.flow_name}: {c.run.step}")
    if c.stopped:
        marks.append(f"■ stopped at {c.stopped.stage or c.stopped.step} ({c.stopped.result})")
    if c.blocked:
        marks.append("⊘ blocked by " + ", ".join(k for k, _, _ in c.blocked))
    if c.open_prs:
        marks.append("PR " + ", ".join(f"#{p['number']}" for p in c.open_prs))
    if c.unmapped:
        marks.append("? " + "; ".join(c.unmapped))
    what = " · ".join(x for x in (c.kind_name, t.priority, t.size) if x)
    return f"  {t.key:>6}  {t.title}" + (f"  [{what}]" if what else "") + ("  " + "  ".join(marks) if marks else "")


def render_board(b: board_mod.Board) -> str:
    out = [header(b)]
    for lane in b.lanes:
        out.append(f"\n{lane.name} · {lane.count}" + (f" · {lane.note}" if lane.note else ""))
        for col in b.columns:
            cards = lane.cards.get(col.id, [])
            if cards:
                out.append(f" {col.name} · {len(cards)}")
                out += [card_line(c, b) for c in cards]
    return "\n".join(out)


def render_list(b: board_mod.Board) -> str:
    out = [header(b), ""]
    names = {c.id: c.name for c in b.columns}
    for c in b.cards:
        t = c.task
        out.append(f"{t.key:>6}  {t.title[:60]:<60}  {names.get(c.column, c.column):<22} {t.bucket or '—':<10} "
                   f"{c.kind_name or '—':<10} {t.priority or '—':<3} {t.size or '—':<3} {_when(t.updated)}")
    return "\n".join(out)


def render_plan(b: board_mod.Board) -> str:
    cols = [c for c in b.columns]
    width = {c.id: max(len(c.name) + 2, 8) for c in cols}
    out = [header(b), "", f"{'Bucket':<20}" + "".join(f"{c.name:>{width[c.id]}}" for c in cols)]
    lane_cards: dict[str, list[board_mod.Card]] = {}
    for c in b.cards:
        lane_cards.setdefault(c.task.bucket or "", []).append(c)
    for bucket in b.bucket_order:
        cards = lane_cards.get(bucket, [])
        if not cards:
            continue
        row = f"{(bucket or board_mod.NO_BUCKET)[:19]:<20}"
        row += "".join(f"{sum(1 for c in cards if c.column == col.id) or '·':>{width[col.id]}}" for col in cols)
        out.append(row)
    return "\n".join(out)


def header(b: board_mod.Board) -> str:
    n = b.counts
    feed = b.feed
    age = f"read {feed.read_at[:16].replace('T', ' ')} UTC" if feed and feed.read_at else "not read yet: factory task sync"
    line = (f"{b.project} backlog · {n['open']} open · {n['approved']} approved · {n['in_flow']} in a flow · "
            f"{n['by_hand']} in progress by hand · {n['blocked']} blocked · {b.source} · {age}")
    if b.filters.active:
        line += "\nfiltered: " + ", ".join(f"{k}={v}" for k, v in b.filters.active) + f" ({n['shown']} shown)"
    return line + "".join(f"\n! {p}" for p in b.problems)


def render_task(c: board_mod.Card, b: board_mod.Board, flows: list[tuple[board_mod.FlowInfo, bool]]) -> str:
    t = c.task
    col = b.column(c.column)
    out = [f"{t.key} {t.title}", f"  {STATUS_WORDS[t.status]} · on the board: "
           f"{col.name if col else c.column}"]
    rows = [("kind", c.kind_name), ("department", c.department), ("bucket", t.bucket), ("priority", t.priority),
            ("size", t.size), ("parent", t.parent), ("blocked by", ", ".join(f"{k} ({w})" for k, _, w in c.blocked)),
            ("design", c.design), ("url", t.url), ("created", t.created), ("updated", t.updated),
            ("closed", t.closed), *((k, json.dumps(v) if not isinstance(v, str) else v) for k, v in t.extra.items())]
    out += [f"  {k}: {v}" for k, v in rows if v]
    if t.prs:
        out.append("  PRs: " + ", ".join(f"#{p['number']} {p['state']}" for p in t.prs))
    if c.runs:
        out.append("  runs:")
        out += [f"    {m.flow_name} · {m.stage or m.step} · {m.result or ('waits for you' if m.waits else 'running')} "
                f"· {m.started[:16]} ({m.run})" for m in c.runs]
    out.append("  can run: " + ", ".join(f.name + (" (its kind's)" if bound else "") for f, bound in flows))
    if t.body:
        out += ["", *("  " + line for line in t.body.splitlines())]
    for c in t.comments:  # part of the ask: whoever reads the task reads them
        out += ["", f"  comment by {c['author'] or 'someone'}, {c['at'][:16].replace('T', ' ')}:",
                *("    " + line for line in c["body"].splitlines())]
    return "\n".join(out)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="factory task", description="the project's tasks, in its tracker")
    sub = p.add_subparsers(dest="cmd", required=True)
    bd = sub.add_parser("board", help="the backlog: board, list or plan")
    bd.add_argument("--view", choices=board_mod.VIEWS, default="board")
    for name in ("q", "kind", "department", "bucket", "priority", "size", "column", "sort"):
        bd.add_argument(f"--{name}", default="")
    bd.add_argument("--lanes", choices=board_mod.LANES, default="bucket")
    bd.add_argument("--days", default="", help=f"Done and Dropped from the last N days, or {board_mod.ALL} (default: "
                                               "the open work's, closed in a bucket still open or since the oldest "
                                               "open task began)")
    for name in ("blocked", "in-flow", "has-pr"):
        bd.add_argument(f"--{name}", action="store_true", dest=name.replace("-", "_"))
    bd.add_argument("--json", action="store_true")
    sh = sub.add_parser("show", help="one task")
    sh.add_argument("key")
    sh.add_argument("--json", action="store_true")
    nw = sub.add_parser("new", help="a new task (runs task.create's flow)")
    words = nw.add_mutually_exclusive_group(required=True)
    words.add_argument("--title", default="")
    words.add_argument("--ask", default="", help="in your own words: an agent drafts the task, you approve it")
    nw.add_argument("--image", action="append", default=[], metavar="FILE",
                    help="with --ask: an image the drafting agent reads (PNG, JPEG, GIF, WebP); kept only while the draft is open")
    for name in ("kind", "bucket", "priority", "size"):
        nw.add_argument(f"--{name}", default="")
    nw.add_argument("--parent", default="", help="the key of the task this is a part of")
    nw.add_argument("--body-file", type=Path)
    rn = sub.add_parser("run", help="start the task (its kind's flow), or run another flow that takes it")
    rn.add_argument("key")
    rn.add_argument("--flow", default="")
    ch = sub.add_parser("change", help="change a task's fields (runs task.update's flow)")
    ch.add_argument("key")
    for name in ("title", "kind", "bucket", "priority", "size"):
        ch.add_argument(f"--{name}", default="")
    dr = sub.add_parser("drop", help="drop a task (runs task.drop's flow)")
    dr.add_argument("key")
    dr.add_argument("--reason", required=True)
    ap = sub.add_parser("approve", help="approve a task: Approved · To do (runs task.approve's flow)")
    ap.add_argument("key")
    un = sub.add_parser("unapprove", help="move an approved task back to Open")
    un.add_argument("key")
    for q in (nw, rn, ch, dr, ap, un):
        q.add_argument("--preview", action="store_true", help="say what would run; start nothing")
        q.add_argument("--json", action="store_true")
    sy = sub.add_parser("sync", help="the engine's feed reads the tracker now")
    sy.add_argument("--full", action="store_true")
    sub.add_parser("check", help="the settings, the tracker's mapping and the bound flows")
    sub.add_parser("setup", help="make what the mapping needs in the tracker")
    mg = sub.add_parser("migrate", help="the move job: tasks from a JSON file into the tracker")
    mg.add_argument("--from", dest="source", required=True, type=Path)
    mg.add_argument("--dry-run", action="store_true")
    mg.add_argument("--pace", type=float, default=None,
                    help="seconds between writes (default: the tracker's own, as its rate limits ask)")
    dp = sub.add_parser("design-path", help="where the task's design lives (tasks.toml `designs`): the existing file, or the one to write")
    dp.add_argument("key")
    dp.add_argument("--exists", action="store_true", help="exit 1 unless the design file is there (a step that must leave one checks)")
    dc = sub.add_parser("design-check", help="a design's shape: sections in order, status line, principles, and the "
                        "files its checklist and examples change in its Files table; lists paths named, not in scope")
    dc.add_argument("design", type=Path)
    rf = sub.add_parser("review-files", help="REVIEW.md's file lists as the design's Files table draws them")
    rf.add_argument("design", type=Path)
    st = sub.add_parser("step", help="what a task block runs inside a flow")
    st.add_argument("name", choices=sorted(steps.STEPS))
    return p


def design_path(cfg: Config, key: str, out=print, must_exist: bool = False) -> int:
    """`factory task design-path KEY`: the one owner of where a task's design is. The existing file when there is one, else the
    path to write, from tasks.toml's `designs` with the task's key and a slug of its title. 1 for a task not on the board."""
    settings = settings_mod.load(cfg)
    pattern = settings.designs if settings else settings_mod.DEFAULT_DESIGNS
    try:
        task = open_tracker(settings, cfg.root, cfg.project).get(key) if settings else None
    except TrackerError as e:
        print(f"factory task design-path: {e}", file=sys.stderr)
        return 1
    if task is None:
        print(f"factory task design-path: no {cfg.sdlc.dir}/tasks.toml, so no task `{key}`", file=sys.stderr)
        return 1
    path, exists = board_mod.design_file(cfg.root, pattern, task)
    if must_exist and not exists:
        print(f"factory task design-path: task {task.key} has no design file ({pattern})", file=sys.stderr)
        return 1
    out(path)
    return 0


def design_check(cfg: Config, path: Path, out=print) -> int:
    """`factory task design-check DESIGN`: what the design's check after each design step finds in its shape, as a
    person reads it (the step keeps the same text as design-check.md). 1 when something is wrong."""
    from .. import designcheck, designscope

    if not path.is_file():
        print(f"factory task design-check: no design file {path}", file=sys.stderr)
        return 1
    text = path.read_text()
    found, problems = designscope.read(text, strict=True)  # a design written now: the table owns its files
    if found is None:
        out("\n".join(f"- {p}" for p in problems))
        return 1
    shape = designcheck.check(text, found.files, steps.principle_ids(cfg))
    out(designcheck.said(shape, len(found.files)).rstrip("\n"))
    return 1 if shape.problems else 0


def main(argv: list[str], cfg: Config) -> int:
    a = parser().parse_args(argv)
    if a.cmd == "step":
        return steps.main(a.name)
    if a.cmd == "review-files":
        from .. import designscope

        if not a.design.is_file():
            print(f"factory task review-files: no design file {a.design}", file=sys.stderr)
            return 1
        rows, problems = designscope.table(a.design.read_text())
        print("\n".join(f"- {p}" for p in problems) if problems else designscope.review_lists(rows).rstrip("\n"))
        return 1 if problems else 0
    if a.cmd == "design-check":
        return design_check(cfg, a.design)
    if a.cmd == "design-path":
        return design_path(cfg, a.key.lstrip("#"), must_exist=a.exists)
    if a.cmd == "check":
        project = sdlc.load(cfg)
        problems = settings_mod.problems(cfg, project)
        for problem in problems:
            print(f"factory task check: {problem}", file=sys.stderr)
        if not problems:
            print("factory task check: the task settings hold")
        return 1 if problems else 0
    if a.cmd in ("setup", "migrate"):
        settings = settings_mod.load(cfg)
        if settings is None:
            print(f"factory task {a.cmd}: no {cfg.sdlc.dir}/tasks.toml", file=sys.stderr)
            return 1
        try:
            tracker = open_tracker(settings, cfg.root, cfg.project)
            if a.cmd == "setup":
                made = tracker.setup()
                print("\n".join(f"made {m}" for m in made) or "factory task setup: everything is there")
                return 0
            return migrate.main(tracker, a.source, dry_run=a.dry_run, pace=a.pace)
        except TrackerError as e:
            print(f"factory task {a.cmd}: {e}", file=sys.stderr)
            return 1
    if a.cmd == "sync":
        return _engine(["sync", "--project", cfg.project, *(["--full"] if a.full else [])])
    if a.cmd == "new" and a.ask:
        return _act(cfg, "task.capture", "", {"ask": a.ask}, preview=a.preview, as_json=a.json,
                    images=a.image)
    if a.cmd == "new":
        body = a.body_file.read_text() if a.body_file else ""
        return _act(cfg, "task.create", "", {"title": a.title, "kind": a.kind, "bucket": a.bucket,
                                             "priority": a.priority, "size": a.size, "body": body,
                                             "parent": a.parent.lstrip("#")},
                    preview=a.preview, as_json=a.json)
    if a.cmd == "run":
        return _act(cfg, "task.start", a.key.lstrip("#"), {}, flow=a.flow, preview=a.preview, as_json=a.json)
    if a.cmd == "change":
        return _act(cfg, "task.update", a.key.lstrip("#"), {k: getattr(a, k) for k in ("title", "kind", "bucket",
                                                                                     "priority", "size")},
                    preview=a.preview, as_json=a.json)
    if a.cmd == "drop":
        return _act(cfg, "task.drop", a.key.lstrip("#"), {"reason": a.reason}, preview=a.preview, as_json=a.json)
    if a.cmd in ("approve", "unapprove"):
        return _act(cfg, f"task.{a.cmd}", a.key.lstrip("#"), {}, preview=a.preview, as_json=a.json)
    # board, show: the read model over the default branch's settings and flows
    from ..flow import FlowError, at_ref

    filters = _filters(a) if a.cmd == "board" else board_mod.Filters(days=None)  # show: the task wherever it sits
    runs = None if a.cmd == "board" else board_mod.runs_of(cfg.project, board_mod.Filters().days, [a.key.lstrip("#")])
    try:
        with at_ref(cfg.root, f"origin/{cfg.default_branch}") as project:
            built, settings, bindings = board_mod.load(project, filters, runs=runs, designs_root=cfg.root)
            default = project.catalog.actions.get("task.start", {}).get("flow", "")
    except (board_mod.BoardError, FlowError) as e:
        print(f"factory task {a.cmd}: {e}", file=sys.stderr)
        return 1
    if a.cmd == "board":
        if a.json:
            print(json.dumps(board_mod.board_json(built), indent=1))
        else:
            print({"board": render_board, "list": render_list, "plan": render_plan}[filters.view](built))
        return 0
    card = built.card(a.key.lstrip("#"))
    if card is None:
        print(f"factory task show: no task {a.key} in the board's copy (factory task sync reads it again)",
              file=sys.stderr)
        return 1
    flows = board_mod.runnable(settings, bindings, built.flows, card.task.kind, default)
    if a.json:
        print(json.dumps({**board_mod.card_json(card), "can_run": [
            {"flow": f.id, "name": f.name, "department": f.department, "bound": bound} for f, bound in flows]},
            indent=1))
    else:
        print(render_task(card, built, flows))
    return 0


def uses_tracker(cfg: Config) -> bool:
    """Whether `factory task` is this module for the repo: it has tasks.toml (else its own task files)."""
    return (cfg.root / cfg.sdlc.dir / settings_mod.FILE).is_file()


__all__: list[Any] = ["main", "uses_tracker"]
