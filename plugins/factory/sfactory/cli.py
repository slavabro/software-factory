"""factory — Solo's command line.

    factory config                         the repo's resolved .factory.toml
    factory upgrade scan [--json|--md]     what can be upgraded, how far, with release-notes links
    factory upgrade plan [--json]          the run's plan: what one PR takes, what waits, what becomes a task
    factory upgrade deprecations [FILE]    deprecation warnings from our own code in test/build output (stdin if no FILE)
    factory efficiency scan [--since 7d] [--all] [--json] [--top N]
                                           wasted tokens and repeated work in agent sessions, factory runs and the
                                           app's own model calls ([efficiency] in .factory.toml)
    factory efficiency show SESSION [--json]  one session's tool calls: names, paths, sizes, costs (no content)
    factory task ...                       the project's tasks (`factory task --help`): in its tracker when it has
                                           .factory/tasks.toml (board, show, new, run, change, drop, sync, check,
                                           setup, migrate, step); else its task files, or with [tasks] system =
                                           "commands" only `new --title T --body-file F [--priority P]` and
                                           `exists QUERY`, which run the repo's [tasks] new / exists
    factory sdlc ...                       the repo's SDLC: blocks, processes, gates (`factory sdlc --help`)
    factory flows step                     the factory:flow-apply block: a run's attach, detach or setting as one PR
    factory spec check                     every capability spec ([specs] dir) is well formed and each cited test exists
    factory os check                       OS-specific code only in the repo's owners of it ([os] in .factory.toml)
    factory notify TITLE MESSAGE           a desktop notification on this machine (printed where it can show none)
    factory page check PATH                a page made for a person draws as written where it is shown (keptpage.py)
    factory page style                     the Desk's look as CSS, to paste into such a page
    factory step open-pr [--branch B] [--title T] [--body-file F] [--draft] [--hold]
                                           push the branch and open its PR (or update the open one); the body is the
                                           run's record unless given. A flow's Open the PR step
    factory step publish-release [--tag T] [--notes F]
                                           once the run's PR merged, create or update the release with the notes
    factory step add-to-file [--file F] [--to PATH] [--at top|bottom]
                                           put a kept file at the top (below the title) or bottom of a repo file
    factory step add-to-file [--file F] --into FOLDER
                                           the same into a folder, as <date>-<the run's subject>.md
    factory step production-facts [--environment E]
                                           keep the run's environment's production facts as facts.md (read only)
    factory step changed                   did a step (input `step`), or the run's branch, change files
    factory step deprecations              run [upgrade] deprecation_check; fails on a deprecation from our code
    factory step settings-change           the run's settings change (kind, name, values) as one PR
                                           (sfactory/settingskinds.py; the `settings.change` action's step)
                                           (each `step` option defaults to the step's input of that name)
    factory brief RUN [--step S] [--json] [--facts-only]
                                           what a waiting decision shows: its views, kept files, form (D-31)
    factory inbox [--json]                 every decision that waits, from sessions and the engine, with its answer
    factory doc check [DOC] [--template T] every section of a document's template answered (default: the step's
                                           inputs `document` and `template`, $FACTORY_IN_DOCUMENT / _TEMPLATE)
    factory run CAPABILITY [--dry-run]     run a capability once, here and now, in a fresh worktree (e.g. `efficiency`);
                                           scheduled and event-driven runs belong to the engine
    factory engine ...                     the factory engine: install, upgrade, status, flow run … (`factory engine --help`)
    factory machine ...                    set up and leave this machine: setup, teardown, show (`factory machine --help`)
    factory cost ...                       agent spend by department, agent, task, repo, session or model; budgets;
                                           the costs page (`factory cost --help`, sfactory/cost.py)
    factory rules [NAME]                   the engineering rules every system the factory builds follows
                                           (plugins/factory/rules/; NAME picks one file, e.g. `engineering`)
    factory practices [show NAME | --applicable ...]
                                           best practice per technology (workflows, data layer, LLM, frontend, tests), read by
                                           builders and reviewers; which apply here (sfactory/practices.py)

Every command takes --repo PATH (default: the git root of the current directory).
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from . import config as config_mod
from . import deprecations, efficiency, engine, runner, sdlc, specs, taskfiles, upgrade


def _root(path: Path | None) -> Path:
    base = path or Path.cwd()
    out = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=base, capture_output=True, text=True)
    return Path(out.stdout.strip()) if out.returncode == 0 else base.resolve()


def task(argv: list[str], repo: Path | None) -> int:
    """`factory task …`: the factory's task system, or the repo's own commands when [tasks] system = "commands"."""
    if "--repo" in argv:  # also accepted after the subcommand
        i = argv.index("--repo")
        repo, argv = Path(argv[i + 1]), argv[:i] + argv[i + 2:]
    cfg = (config_mod.governing if argv[:1] == ["step"] else config_mod.load)(_root(repo))  # a flow step: the run's own
    from .tasks import cli as tasks_cli

    if argv[:1] == ["step"] or tasks_cli.uses_tracker(cfg):  # the tracker (docs/designs/backlog.md)
        return tasks_cli.main(argv, cfg)
    if cfg.tasks_system == "factory":  # the task files, until the project moves to a tracker (F-77)
        return taskfiles.main(argv, cfg.root)
    ap = argparse.ArgumentParser(prog="factory task", description="file or find a task with the repo's [tasks] commands")
    sub = ap.add_subparsers(dest="action", required=True)
    tn = sub.add_parser("new")
    tn.add_argument("--title", required=True)
    tn.add_argument("--body-file", required=True, type=Path)
    tn.add_argument("--priority", default="2")
    sub.add_parser("exists").add_argument("query")
    args = ap.parse_args(argv)
    if args.action == "new":
        values = {"title": args.title, "body_file": str(args.body_file.resolve()), "priority": args.priority}
        template = cfg.new_task
    else:
        values = {"query": args.query}
        template = cfg.task_exists
    cmd = template
    for k, v in values.items():
        cmd = cmd.replace("{" + k + "}", shlex.quote(v))
    return subprocess.run(cmd, shell=True, cwd=cfg.root).returncode


RULES = Path(__file__).resolve().parents[1] / "rules"


def show_rules(name: str) -> int:
    """`factory rules [NAME]`: the factory's rules files, so a project's skills read them from their one owner."""
    files = sorted(RULES.glob("*.md"))
    if name:
        files = [f for f in files if f.stem == name]
        if not files:
            known = ", ".join(f.stem for f in sorted(RULES.glob("*.md")))
            print(f"factory rules: no rules named {name!r} (known: {known})", file=sys.stderr)
            return 1
    print("\n\n".join(f.read_text().rstrip() for f in files))
    return 0


def show_brief(args: argparse.Namespace) -> int:
    """`factory brief RUN`: built from the run's checkout when it is there (and kept), else as it was kept when the
    run started waiting (an engine run's worktree is gone by then; a light run never had one, only its own folder)."""
    from . import brief, flow, runlog

    run = runlog.get(args.run)
    if run is None:
        print(f"factory brief: no run `{args.run}`", file=sys.stderr)
        return 1
    step = args.step or (run.open_step.step if run.open_step else "")
    if not step:
        print(f"factory brief: run `{run.id}` waits for no decision (give --step)", file=sys.stderr)
        return 1
    found = None
    root = Path(run.root)
    if (root / ".git").exists():
        try:
            cfg = config_mod.load(root)
            with flow.at_ref(root, f"origin/{cfg.default_branch}") as project:
                found = brief.build(project, run, step, write=not args.facts_only)
            brief.save(found)
        except (flow.FlowError, config_mod.ConfigError) as e:
            print(f"factory brief: {e}", file=sys.stderr)
            return 1
    found = found or brief.load(run.id, step)
    if found is None:
        print(f"factory brief: run `{run.id}`'s checkout is gone and no brief was kept for {step}", file=sys.stderr)
        return 1
    print(json.dumps(found, indent=2) if args.json else brief.text(found))
    return 0


def show_inbox(as_json: bool) -> int:
    from . import brief

    items = brief.waiting()
    if as_json:
        print(json.dumps(items, indent=2))
        return 0
    if not items:
        print("Nothing waits for you.")
        return 0
    for i in items:
        if i.get("unread"):
            print(f"{i['step_name']} · {i['name']} · {i['project']} · whether it waits for you is unknown: {i['unread']}")
            print(f"  run {i['run']}")
            continue
        where = "the engine" if i["executor"] == "engine" else "a session"
        print(f"{i['step_name']} · {i['name']} · {i['project']}" + (f" · {i['subject']}" if i["subject"] else "")
              + f" · in {where} since {i['since']}")
        print(f"  factory brief {i['run']}")
        print(f"  {i['answer'].replace('OUTCOME', ' | '.join(i['outcomes'] or ['OUTCOME']))}")
    return 0


def shown_inputs(cfg: config_mod.Config, run: Any, step: str) -> list[tuple[str, str]]:
    """The inputs the running step is given, in its flow's order, each under the name of the step that made it (its
    own name when given as text); by hand, with no run, the ones given ($FACTORY_IN_<NAME>), in name order."""
    import os

    from . import flow

    if run is None:
        return [(k.removeprefix("FACTORY_IN_").lower(), k.removeprefix("FACTORY_IN_").capitalize())
                for k in sorted(os.environ) if k.startswith("FACTORY_IN_")]
    with flow.at_ref(cfg.root, config_mod.governing_ref(cfg.root, cfg.default_branch, run.id)) as project:
        entries = {e["id"]: e for e in flow.plan(project, run.process)}
    made = entries.get(step, {}).get("inputs", {})
    return [(name, entries[item["from"]]["name"] if isinstance(item, dict) and item.get("from") in entries
             else name.capitalize()) for name, item in made.items()]


def step(cfg: config_mod.Config, args: argparse.Namespace) -> int:
    """A delivery Script (sfactory/delivery.py) as a flow step: options, else the step's inputs ($FACTORY_IN_<NAME>);
    its result (summary and link) into $FACTORY_RESULT; exit 1 with the reason when it can't."""
    import os

    from . import delivery, runlog

    def given(name: str) -> str:
        return os.environ.get(f"FACTORY_IN_{name.upper()}", "")

    def as_file(value: str) -> Path | None:
        return Path(value) if value else None

    run = runlog.get(os.environ["FACTORY_RUN"]) if os.environ.get("FACTORY_RUN") else None
    outcome = ""  # the word the step reports, for the flow to route on
    try:
        if args.action == "open-pr":
            if args.body_file is not None and not args.body_file.is_file():
                raise delivery.DeliveryError(f"no body at {args.body_file}")
            own = args.body_file.read_text() if args.body_file else ""  # replaces the run's record
            extra = delivery.given_text(given("body"))  # added below it: a file (e.g. a review a step kept) or text
            made = delivery.open_pr(cfg, run, title=args.title or given("title"), body=own, extra=extra,
                                    branch=args.branch or given("branch"),
                                    draft=args.draft or given("draft").lower() in ("yes", "true", "1"),
                                    hold=config_mod.trusted(cfg.root).merge.hold_label
                                    if args.hold or given("hold").lower() in ("yes", "true", "1") else "")
            summary = f"{'Updated' if made['updated'] else 'Opened'} PR #{made['number']} from {made['branch']}"
            links = [{"label": f"PR #{made['number']}", "url": made["url"]}]
        elif args.action == "publish-release":
            notes = args.notes or as_file(given("notes"))
            if notes is None:
                raise delivery.DeliveryError("give the release notes: the input `notes` (a file), or --notes")
            made = delivery.publish_release(cfg, run, args.tag or given("tag"), notes)  # else the run's data
            summary = f"{'Updated' if made['updated'] else 'Published'} the release {made['tag']}"
            links = [{"label": f"Release {made['tag']}", "url": made["url"]}] if made["url"] else []
        elif args.action == "production-facts":
            from .deploy import facts

            env = args.environment or (run.subject if run and run.target == "environment" else "")
            if not env:
                raise delivery.DeliveryError("give the environment: run it on one, or --environment")
            out = Path(os.environ["FACTORY_OUT"]) if os.environ.get("FACTORY_OUT") else Path.cwd()
            try:
                kept = facts.keep(cfg, env, out)
            except facts.FactsError as e:
                raise delivery.DeliveryError(str(e)) from None
            summary = f"Kept {env}'s production facts in {kept.name}"
            links = []
        elif args.action == "settings-change":
            summary, links = settings_change(cfg, run, os.environ)
        elif args.action == "changed":
            from . import flow

            if run is None:
                raise delivery.DeliveryError("this runs inside a flow run (no FACTORY_RUN)")
            ref = config_mod.governing_ref(cfg.root, cfg.default_branch, run.id)
            with flow.at_ref(cfg.root, ref) as project:  # the flow this run follows, not the one its branch may change
                if step := given("step"):
                    moved, name = flow.changed_since_tests(project, run, step, os.environ.get("FACTORY_STEP", ""))
                    summary = f"{name} changed {'' if moved else 'no '}files since the tests last passed"
                else:
                    moved = flow.branch_changed(project, run)
                    summary = f"This run's branch has {'changes' if moved else 'nothing'} to land"
            outcome, links = "changed" if moved else "unchanged", []
        elif args.action == "bar":
            summary, links = review_bar(cfg, run, given), []
        elif args.action == "skills-inventory":
            from . import skillsinventory

            out = Path(os.environ["FACTORY_OUT"]) if os.environ.get("FACTORY_OUT") else Path.cwd()
            summary, links = skillsinventory.write(cfg.root, out), []
        elif args.action in ("merge-brief", "design-brief"):
            from . import approvalpage

            out = Path(os.environ.get("FACTORY_OUT") or Path.cwd())
            try:
                if args.action == "merge-brief":
                    summary = approvalpage.merge(given, out, shown_inputs(cfg, run, os.environ.get("FACTORY_STEP", "")))
                else:
                    key = run.on("task") if run else ""
                    if not key:
                        raise approvalpage.PageError("the design's page is asked on a task: run it on one")
                    from .tasks import cli as tasks_cli

                    found: list[str] = []
                    if tasks_cli.design_path(cfg, key, found.append, must_exist=True):
                        raise approvalpage.PageError(f"task {key} has no design to approve")
                    summary = approvalpage.design(given, cfg.root / found[0], key, out)
            except approvalpage.PageError as e:
                raise delivery.DeliveryError(str(e)) from None
            links = []
        elif args.action == "deprecations":
            from . import upgrade

            summary, links = upgrade.check_deprecations(cfg), []
        elif args.action == "upgrade-plan":
            from . import upgrade

            made = upgrade.plan(cfg.root, upgrade.scan(cfg))
            out = Path(os.environ["FACTORY_OUT"]) if os.environ.get("FACTORY_OUT") else Path.cwd()
            summary, links, outcome = upgrade.write_plan(made, out), [], made["outcome"]
        elif args.action == "efficiency-patterns":
            def shown(session: str) -> str:
                s = efficiency.session_for_show(cfg, session)
                return efficiency.show_text(s) if s else f"no session {session} with model requests"

            made = efficiency.patterns(efficiency.scan(cfg), cfg.efficiency.max_tasks, shown)
            out = Path(os.environ["FACTORY_OUT"]) if os.environ.get("FACTORY_OUT") else Path.cwd()
            summary, links, outcome = efficiency.write_patterns(made, out), [], made["outcome"]
        else:
            src = args.file or as_file(given("file"))
            into = args.into or given("into")  # a folder: the file is named after the day and what the run acts on
            target = delivery.named_in(into, run) if into else args.to or given("to")
            if src is None or not target:
                raise delivery.DeliveryError("give the file to add (input `file`) and the repo file (input `to`) or "
                                             "the folder (input `into`)")
            path = delivery.add_to_file(cfg.root, src, target, args.at or given("at") or "top")
            summary = f"Added {src.name} to the {args.at or given('at') or 'top'} of {path.relative_to(cfg.root.resolve())}"
            links = []
    except (delivery.DeliveryError, ValueError) as e:
        if result := os.environ.get("FACTORY_RESULT"):
            said = getattr(e, "cause", "")
            Path(result).write_text(json.dumps({"summary": f"Not done: {e}", **({"cause": said} if said else {})}))
        print(f"factory step {args.action}: {e}", file=sys.stderr)
        return 1
    if result := os.environ.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": summary, "links": links,
                                            **({"outcome": outcome} if outcome else {})}))
    print(summary + "".join(f"\n{x['label']}: {x['url']}" for x in links))
    return 0


def _gate_reports(run: Any, report: Path) -> list[tuple[int, dict[str, Any]]]:
    """Every report the step that kept `report` kept in the run, with its attempt: the run's record of the gate."""
    from . import lenses, outputs, runlog

    kept = [(o["step"], int(o["attempt"])) for o in runlog.outputs(run.id)
            if any(k.get("name") == lenses.REPORT for k in o.get("kept") or [])]
    step = next((s for s, a in kept if outputs.folder(run.id, s, a) / lenses.REPORT == report), None)
    found = []
    for s, a in sorted({(s, a) for s, a in kept if s == step}):
        read, _ = lenses.read_report(outputs.folder(run.id, s, a) / lenses.REPORT)
        if read is not None:
            found.append((a, read))
    return found


def review_bar(cfg: config_mod.Config, run: Any, given: Callable[[str], str]) -> str:
    """The `bar` step: the review gate's report (input `review`) held to the bar (input `fix`). It renders the
    `## Review gate` block (review-gate.md) and what is left as one task for later (tasks.json, filed by the step
    that files what the run kept) into its folder. Findings at the bar
    fail it, listed, so its `on_fail` sends them back to the build; the same findings again after a build (a cause this
    step already failed with in the run: flow.seen) are not sent back once more: it passes with them open at the head
    of the block, and the person decides at the merge question. The summary."""
    import os

    from . import delivery, flow, lenses, runlog, targets
    from .tasks import steps as task_steps

    if run is None:
        raise delivery.DeliveryError("this runs inside a flow run (no FACTORY_RUN)")
    report, why = lenses.read_report(Path(given("review"))) if given("review") else \
        (None, f"give the review gate's {lenses.REPORT} (input `review`)")
    if report is None:
        raise delivery.DeliveryError(why)
    bar = lenses.bar_of(given("fix"))
    at = lenses.at_bar(report, bar)
    cause = "\n".join(sorted(lenses.lines(at)))  # the findings at the bar: what two tries of this step are told by
    open_at_bar = bool(at) and flow.seen(run.id, os.environ.get("FACTORY_STEP", ""), runlog.CHANGE, cause)
    out = Path(os.environ.get("FACTORY_OUT") or Path.cwd())
    (out / "review-gate.md").write_text(lenses.render(report, bar, open_at_bar, lenses.ran_at(
        _gate_reports(run, Path(given("review"))))))
    left = lenses.lines(lenses.below_bar(report, bar) + (at if open_at_bar else []))
    (out / task_steps.KEPT_TASKS).write_text(json.dumps({"tasks": [{
        "title": task_steps.left_title(cfg, run),
        "body": "\n".join(left) + f"\n\n{task_steps.LEFT} run `{run.id}`.\n"}] if left else []}))
    if at and not open_at_bar:
        raise delivery.DeliveryError(
            f"{len(at)} finding{'s' if len(at) != 1 else ''} at the review's bar ({', '.join(bar)}). Fix each, or say in "
            "build.md why it stands (the next review reads it):\n" + "\n".join(lenses.lines(at)), cause=cause)
    if open_at_bar:
        return (f"{len(at)} finding{'s' if len(at) != 1 else ''} at the bar still open, the same after a build: the "
                "merge question shows them first")
    return f"Nothing at the review's bar ({', '.join(bar)})"


def settings_change(cfg: config_mod.Config, run: Any, env: Mapping[str, str]) -> tuple[str, list[dict[str, str]]]:
    """The `settings.change` action's step: the run's kind, name and values (FACTORY_DATA_*) as one PR, under the
    run's id (a retry opens no second PR). (summary, links); DeliveryError with the reason when it can't."""
    from . import delivery, settingskinds
    from .tasks import steps as task_steps

    if run is None:
        raise delivery.DeliveryError("a settings change runs inside a flow run (no FACTORY_RUN)")
    given = task_steps.data(env)
    try:
        values = json.loads(given.get("values") or "{}")
    except json.JSONDecodeError as e:
        raise delivery.DeliveryError(f"values: not JSON ({e})") from None
    if not isinstance(values, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in values.items()):
        raise delivery.DeliveryError("values: a JSON object of text fields")
    try:
        root = engine.checkout_of(run.project, cfg.root)
        made = settingskinds.publish(config_mod.load(root, run.project), given.get("kind", ""), given.get("name", ""),
                                     values, run.id)
    except (settingskinds.KindError, LookupError) as e:
        raise delivery.DeliveryError(str(e)) from None
    number = made["url"].rstrip("/").rsplit("/", 1)[-1]
    return f"Opened {made['title']}", [{"label": f"PR #{number}" if number.isdigit() else "PR", "url": made["url"]}]


def doc_show(name: str) -> int:
    """Print the factory's own document `name` (its docs folder, without .md); 1 with the names there are."""
    from . import org

    folder = (org.FACTORY_ROOT / "docs").resolve()
    path = (folder / f"{name}.md").resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        names = sorted(str(p.relative_to(folder).with_suffix("")) for p in folder.glob("*.md"))
        print(f"factory doc show: no document `{name}` (there are {', '.join(names)}; and tasks/<id> under tasks)",
              file=sys.stderr)
        return 1
    print(path.read_text(), end="")
    return 0


def doc_check(cfg: config_mod.Config, document: Path | None, template: str) -> int:
    """Check a Document (D-31): every section of its template answered. Inside a step its inputs give both, and the
    result's summary says what is missing."""
    import os

    from . import templates

    doc = document or (Path(os.environ["FACTORY_IN_DOCUMENT"]) if os.environ.get("FACTORY_IN_DOCUMENT") else None)
    given = template or os.environ.get("FACTORY_IN_TEMPLATE", "")
    if doc is None or not given:
        print("factory doc check: give the document and its template (or run it as a step with inputs "
              "`document` and `template`)", file=sys.stderr)
        return 2
    path = Path(given)
    if path.suffix == ".md" and path.is_file():
        found = templates.parse(path.stem, path, path.read_text(), "given")
    else:
        found = templates.resolve(cfg.root / cfg.sdlc.dir, given)
        if found is None:
            print(f"factory doc check: no template `{given}` (see `factory sdlc templates`)", file=sys.stderr)
            return 2
    if not doc.is_file():
        print(f"factory doc check: no document at {doc}", file=sys.stderr)
        return 1
    problems = templates.check(found, doc.read_text())
    summary = (f"{doc.name}: every section of {found.name} answered" if not problems
               else f"{doc.name}: {len(problems)} of {len(found.sections)} sections unanswered: " + "; ".join(problems))
    if result := os.environ.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": summary}))
    print(summary if not problems else "\n".join([summary.split(": ", 1)[0] + ":", *(f"- {p}" for p in problems)]))
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    lead = 2 if argv[:1] == ["--repo"] else 0
    if argv[lead:lead + 1] == ["task"]:  # its own parser: options after `task` belong to it
        return task(argv[lead + 1:], Path(argv[1]) if lead else None)
    if argv[lead:lead + 1] == ["dispatch"]:
        from . import dispatch_steps

        return dispatch_steps.main(argv[lead + 1:])
    if argv[lead:lead + 1] == ["flows"]:
        import os

        from . import flow, flowsteps

        if argv[lead + 1:] != ["step"]:
            print("factory flows: only `step` (the factory:flow-apply block); read every flow with "
                  "`factory engine get /flows`", file=sys.stderr)
            return 2
        try:
            print(flowsteps.apply_step(os.environ, Path.cwd()))
        except (flow.FlowError, sdlc.SdlcError, config_mod.ConfigError, LookupError, ValueError) as e:
            if result := os.environ.get("FACTORY_RESULT"):
                Path(result).write_text(json.dumps({"summary": f"Not done: {e}"}))
            print(f"factory flows step: {e}", file=sys.stderr)
            return 1
        return 0
    if argv[lead:lead + 1] == ["report"]:  # its own parser, like task and sdlc
        from .reports import cli as report_cli

        rest, repo = argv[lead + 1:], Path(argv[1]) if lead else None
        if "--repo" in rest:
            i = rest.index("--repo")
            repo, rest = Path(rest[i + 1]), rest[:i] + rest[i + 2:]
        return report_cli.main(rest, config_mod.load(_root(repo)))
    if argv[lead:lead + 1] == ["sdlc"]:  # its own parser, like task
        rest, repo = argv[lead + 1:], Path(argv[1]) if lead else None
        if "--repo" in rest:
            i = rest.index("--repo")
            repo, rest = Path(rest[i + 1]), rest[:i] + rest[i + 2:]
        try:
            return sdlc.main(rest, config_mod.load(_root(repo)))
        except sdlc.SdlcError as e:  # a factory file is broken: say which, never a traceback
            print(f"factory sdlc: {e}", file=sys.stderr)
            return 1
    if argv[lead:lead + 1] == ["ci"]:  # its own parser, like task
        from .ci import cli as ci_cli

        return ci_cli.main(argv[lead + 1:], Path(argv[1]) if lead else None)
    if argv[lead:lead + 1] == ["skillcheck"]:  # the one lint of skills and CLAUDE.md files, through the command every flow already has
        from skillcheck import cli as skillcheck_cli

        return skillcheck_cli.main(argv[lead + 1:])
    if argv[lead:lead + 1] == ["verify"]:  # the project's own gate, for this branch's change: what the flow's verify step runs
        from . import gate

        return gate.main(argv[lead + 1:], config_mod.trusted(_root(Path(argv[1]) if lead else None)))
    if argv[lead:lead + 1] == ["look"]:  # looking at the pages a design declares: what the flow's look step runs
        from .look import cli as look_cli

        return look_cli.main(argv[lead + 1:], config_mod.trusted(_root(Path(argv[1]) if lead else None)))
    if argv[lead:lead + 1] == ["page"]:  # a page a step made for a person: will it draw where it is shown
        from . import keptpage

        return keptpage.main(argv[lead + 1:])
    if argv[lead:lead + 1] == ["practices"]:  # the project's practices (best practice read by builders and reviewers)
        from . import practices

        return practices.main(argv[lead + 1:], config_mod.trusted(_root(Path(argv[1]) if lead else None)))
    if argv[lead:lead + 1] == ["lenses"]:  # the project's reviewers for a change: its own parser, like pr
        from . import lenses

        return lenses.main(argv[lead + 1:], config_mod.trusted(_root(Path(argv[1]) if lead else None)))
    if argv[lead:lead + 1] == ["pr"]:  # the merge gate: its own parser, like ci
        from .merge import cli as merge_cli

        return merge_cli.main(argv[lead + 1:], Path(argv[1]) if lead else None)
    if argv[:1] == ["rules"]:  # the factory's own files: no repo needed
        return show_rules(argv[1] if len(argv) > 1 else "")
    if argv[:1] == ["engine"]:  # machine-wide, not per repo: it takes its own --repo options
        return engine.main(argv[1:])
    if argv[:1] == ["fleet"]:  # this machine in the fleet: join, report (sfactory/agent.py)
        from . import agent

        return agent.main(argv[1:])
    if argv[:1] == ["machine"]:  # this machine: set up and leave it (sfactory/machine/)
        from .machine import cli as machine_cli

        return machine_cli.main(argv[1:])
    if argv[:1] == ["notify"]:  # this machine's desktop: a notification where it can show one, else printed
        from . import hostos

        if len(argv) != 3:
            print("usage: factory notify TITLE MESSAGE", file=sys.stderr)
            return 2
        hostos.notify(argv[1], argv[2])
        return 0
    if argv[:1] == ["branches"]:  # this clone and its remote: merged branches leave no trace (sfactory/branches/)
        from .branches import tidy as branches_tidy

        return branches_tidy.main(argv[1:])
    if argv[:1] == ["cost"]:  # machine-wide too: every repo's spend
        from . import cost

        return cost.main(argv[1:])
    ap = argparse.ArgumentParser(prog="factory", description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", type=Path)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("config")
    up = sub.add_parser("upgrade").add_subparsers(dest="action", required=True)
    sc = up.add_parser("scan")
    sc.add_argument("--json", action="store_true")
    pl = up.add_parser("plan")
    pl.add_argument("--json", action="store_true")
    dp = up.add_parser("deprecations")
    dp.add_argument("file", nargs="?", type=Path)
    dp.add_argument("--json", action="store_true")
    dp.add_argument("--base", type=Path, help="directory the tool ran in (default: repo root)")
    spc = sub.add_parser("spec").add_subparsers(dest="action", required=True).add_parser("check")
    osc = sub.add_parser("os", help="OS-specific code only where [os] owners says: factory os check").add_subparsers(
        dest="action", required=True).add_parser("check")
    ag = sub.add_parser("agent", help="the agent's isolation: factory agent probe").add_subparsers(dest="action", required=True)
    agp = ag.add_parser("probe", help="run a fixed set of commands under a real run's sandbox and report what ran")
    agp.add_argument("--model", default="", help="the model tier (default: the catalog's cheap_model)")
    agp.add_argument("--keep", action="store_true", help="keep the scratch worktree")
    agp.add_argument("--if-changed", action="store_true",
                     help="no session when the last one proved this same client, version, settings and rules")
    ag.add_parser("check", help="the probes evaluated from the config, no model: what the settings and rules make of each")
    sub.add_parser("skillcheck", help="lint the repo's skills, commands, subagents and CLAUDE.md files: factory skillcheck --help")  # parsed by skillcheck.cli above
    sub.add_parser("verify", help="run the project's own gate for this branch's change ([verify] commands and the tiers it touches): factory verify --help")  # parsed by gate.main above
    sub.add_parser("look", help="look at the pages a design declares, at its widths and colour schemes: factory look --help")  # parsed by look.cli.main above
    sub.add_parser("practices", help="the practices (best practice for builders and reviewers) and which apply here: factory practices --help")  # parsed by practices.main
    sub.add_parser("lenses", help="which of the project's reviewers a change or a design calls for: factory lenses --help")  # parsed by lenses.main
    dr = sub.add_parser("doctor", help="does a run work here? prepare a scratch worktree like a run and check it")
    dr.add_argument("--no-agent", action="store_true", help="skip the sandbox probe (it runs one short agent session)")
    dr.add_argument("--model", default="", help="the model tier the probe uses (default: the catalog's cheap_model)")
    dr.add_argument("--keep", action="store_true", help="keep the scratch worktree")
    dr.add_argument("--ref", default="", help="check this branch or commit (e.g. origin/my-branch) instead of the default branch")
    dr.add_argument("what", nargs="?", choices=["report"], help="`report RUN`: the verdict step of a health check run")
    dr.add_argument("run_id", nargs="?")
    docs = sub.add_parser("doc").add_subparsers(dest="action", required=True)
    docs.add_parser("show", help="print one of the factory's own documents by name (e.g. factory-sdlc, "
                    "tasks/F-32-efficiency-scout)").add_argument("name")
    dc = docs.add_parser("check")
    dc.add_argument("document", nargs="?", type=Path)
    dc.add_argument("--template", default="", help="a template's name, or its file")
    bf = sub.add_parser("brief")
    bf.add_argument("run")
    bf.add_argument("--step", default="", help="a decision of the run (default: the one it waits for)")
    bf.add_argument("--json", action="store_true")
    bf.add_argument("--facts-only", action="store_true", help="no agent pass: the written views wait")
    ib = sub.add_parser("inbox")
    ib.add_argument("--json", action="store_true")
    st = sub.add_parser("step").add_subparsers(dest="action", required=True)
    so = st.add_parser("open-pr")
    so.add_argument("--branch", default="")
    so.add_argument("--title", default="")
    so.add_argument("--body-file", type=Path)
    so.add_argument("--draft", action="store_true")
    so.add_argument("--hold", action="store_true", help="open it with the merge gate's hold label (`[merge] hold_label`) on")
    sr = st.add_parser("publish-release")
    sr.add_argument("--tag", default="")
    sr.add_argument("--notes", type=Path)
    sa = st.add_parser("add-to-file")
    sa.add_argument("--file", type=Path)
    sa.add_argument("--to", default="")
    sa.add_argument("--at", default="")
    sa.add_argument("--into", default="")
    sf = st.add_parser("production-facts")
    sf.add_argument("--environment", default="")
    st.add_parser("settings-change", help="the run's settings change as one PR (inputs kind, name, values)")
    st.add_parser("changed", help="did a step (input step), or the run's branch, change files: reports `changed` or `unchanged`")
    st.add_parser("bar", help="hold the change to the review's bar (inputs review, fix): findings at it go back to the build")
    st.add_parser("skills-inventory", help="what loads into an agent's context here, its token cost, what names each "
                  "skill and skillcheck's findings, for the skills review")
    st.add_parser("merge-brief", help="the merge question's page and sentence from the run's records (inputs checks, "
                  "looks, evals, review)")
    st.add_parser("design-brief", help="the design approval's page and sentence from the design's REVIEW.md and the "
                  "looks plan (input looks)")
    st.add_parser("deprecations", help="run [upgrade] deprecation_check; fails on a deprecation from our code")
    st.add_parser("upgrade-plan", help="the upgrade's plan (plan.json, plan.md): what this run's PR takes, what waits, "
                  "what becomes a task; reports `nothing` when nothing is left for the agent")
    st.add_parser("efficiency-patterns", help="the scan's findings as ranked patterns with their typical fix and worst "
                  "session (patterns.json, patterns.md); reports `nothing` when there is none")
    ef = sub.add_parser("efficiency").add_subparsers(dest="action", required=True)
    es = ef.add_parser("scan")
    es.add_argument("--since", help="window: 7d, 24h, 2w or a date (default: [efficiency] since)")
    es.add_argument("--all", action="store_true", help="every project, not only this repo and its worktrees")
    es.add_argument("--json", action="store_true")
    es.add_argument("--top", type=int, default=20, help="rows in the top findings table")
    eh = ef.add_parser("show")
    eh.add_argument("session", help="a session id or its first characters")
    eh.add_argument("--json", action="store_true")
    sub.add_parser("task", help="the task system: factory task --help")  # parsed by task() above
    sub.add_parser("report", help="the report page for a piece of work: factory report --help")  # parsed by reports.cli above
    sub.add_parser("sdlc", help="the repo's SDLC: factory sdlc --help")  # parsed by sdlc.main above
    sub.add_parser("fleet", help="this machine in the factory's fleet: join, report: factory fleet --help")
    sub.add_parser("branches", help="merged branches leave no trace: factory branches tidy")  # parsed by branches above
    sub.add_parser("machine", help="set up and leave this machine: factory machine --help")
    sub.add_parser("ci", help="the repo's CI, and where it runs: factory ci --help")  # parsed by ci.cli above
    sub.add_parser("pr", help="the merge gate and the lane: may a pull request land, and landing it: factory pr --help")  # parsed by merge.cli above
    rn = sub.add_parser("run")
    rn.add_argument("capability")
    rn.add_argument("--dry-run", action="store_true")
    rn.add_argument("--keep", action="store_true", help="keep the worktree even if nothing was pushed")
    for p in (sc, dp, rn, spc, osc, es, eh, dc, so, sr, sa, bf, ib):
        p.add_argument("--repo", type=Path, default=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    cfg = (config_mod.governing if args.cmd == "step" else config_mod.load)(_root(args.repo))
    if args.cmd == "config":
        data = asdict(cfg)
        data["root"] = str(cfg.root)
        data["explicit"] = sorted(cfg.explicit)  # a set is not JSON
        print(json.dumps(data, indent=2))
        return 0
    if args.cmd == "upgrade" and args.action == "scan":
        result = upgrade.scan(cfg)
        print(json.dumps(result.as_dict(), indent=2) if args.json else upgrade.markdown(result))
        return 0
    if args.cmd == "upgrade" and args.action == "plan":
        made = upgrade.plan(cfg.root, upgrade.scan(cfg))
        if args.json:
            print(json.dumps(made, indent=2))
        else:
            import tempfile

            with tempfile.TemporaryDirectory() as tmp:
                upgrade.write_plan(made, tmp)
                print((Path(tmp) / "plan.md").read_text(), end="")
        return 0
    if args.cmd == "upgrade" and args.action == "deprecations":
        text = args.file.read_text(errors="replace") if args.file else sys.stdin.read()
        base = (cfg.root / args.base) if args.base and not args.base.is_absolute() else args.base
        found = deprecations.parse(text, cfg.root, base)
        if args.json:
            print(json.dumps([d.as_dict() for d in found], indent=2))
        else:
            for d in found:
                where = f"{d.file}:{d.line} " if d.file else ""
                print(f"{d.kind:<10} {where}{d.category}: {d.message}")
            print(f"{sum(d.kind == 'ours' for d in found)} in our code · {len(found)} total", file=sys.stderr)
        return 1 if any(d.kind == "ours" for d in found) else 0
    if args.cmd == "spec":
        report = specs.check(cfg.root, cfg.specs.dir, cfg.specs.resolver, cfg.tasks_id_pattern)
        for failure in report.failures:
            print(failure)
        counts = f"{report.specs} specs, {report.requirements} requirements, {report.proofs} proofs"
        if report.failures:
            print(f"spec check FAILED: {len(report.failures)} problems ({counts})", file=sys.stderr)
            return 1
        print(f"spec check passed: {counts}")
        return 0
    if args.cmd == "doc":
        if args.action == "show":
            return doc_show(args.name)
        return doc_check(cfg, args.document, args.template)
    if args.cmd == "doctor":
        from . import doctor

        if args.what == "report":
            return doctor.report(cfg, args.run_id or "")
        return doctor.run(cfg, agent=not args.no_agent, model=args.model, keep=args.keep, ref=args.ref)
    if args.cmd == "agent":
        from . import agentprobe

        if args.action == "check":
            return agentprobe.check_main(cfg)
        return agentprobe.run(cfg, args.model, args.keep, args.if_changed)
    if args.cmd == "os":
        from . import oscheck

        return oscheck.check(cfg.root, cfg.os)
    if args.cmd == "step":
        return step(cfg, args)
    if args.cmd == "brief":
        return show_brief(args)
    if args.cmd == "inbox":
        return show_inbox(args.json)
    if args.cmd == "efficiency" and args.action == "scan":
        try:
            report = efficiency.scan(cfg, since=args.since, all_repos=True if args.all else None)
        except ValueError as exc:
            print(f"factory: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(report.as_dict(), indent=2) if args.json else efficiency.markdown(report, args.top))
        return 0
    if args.cmd == "efficiency" and args.action == "show":
        s = efficiency.session_for_show(cfg, args.session)
        if s is None:
            print(f"factory: no session {args.session!r} with model requests", file=sys.stderr)
            return 1
        print(json.dumps(efficiency.timeline(s), indent=2) if args.json else efficiency.show_text(s))
        return 0
    if args.cmd == "run":
        return runner.run(cfg, args.capability, dry_run=args.dry_run, keep=args.keep)
    return 2


if __name__ == "__main__":
    sys.exit(main())
