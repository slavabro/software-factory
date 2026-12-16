"""`factory report ...`: look at a report, draw it as a page, write a block, check a template, handle template files.

    factory report show SUBJECT [--json]                  the report as text (or its JSON)
    factory report render SUBJECT [--template NAME] [-o FILE]   the page: the template, locked in its frame, as one file
    factory report check [SUBJECT]                        every template (lint, names), or one report's data
    factory report write SUBJECT BLOCK --file F [--create "title"]    an assistant's block, from a file ("-": stdin)
    factory report template list | show NAME | add FILE [--name N] | override NAME

`template add` and `override` are local file helpers: they put a checked file in the project's reports folder for you to
commit. Changing a template for the project, as a reviewed pull request, is the Desk's, the API's and the flows'.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .. import overlay
from ..config import Config
from . import layout, model, page, text


def _project_dir(cfg: Config) -> Path:
    return cfg.root / cfg.sdlc.dir


def _load(cfg: Config, subject: str) -> tuple[Path, dict]:
    kind, key = model.parse_subject(subject)
    path = model.path_of(cfg.project, kind, key)
    report = model.read(path)
    if report is None:
        raise model.ReportError(f"no report for {subject} (looked at {path})")
    return path, report


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="factory report", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show")
    s.add_argument("subject")
    s.add_argument("--json", action="store_true")
    r = sub.add_parser("render")
    r.add_argument("subject")
    r.add_argument("--template", default="")
    r.add_argument("-o", "--output", default="")
    c = sub.add_parser("check")
    c.add_argument("subject", nargs="?", default="")
    c.add_argument("--written", action="store_true", help="also fail unless an assistant has written the finding (a step that was to write it)")
    w = sub.add_parser("write")
    w.add_argument("subject")
    w.add_argument("block")
    w.add_argument("--file", required=True)
    w.add_argument("--create", default="", help="make the report with this title when there is none")
    t = sub.add_parser("template").add_subparsers(dest="action", required=True)
    t.add_parser("list")
    t.add_parser("show").add_argument("name")
    a = t.add_parser("add")
    a.add_argument("file")
    a.add_argument("--name", default="")
    t.add_parser("override").add_argument("name")
    return p


def main(argv: list[str], cfg: Config) -> int:
    args = build_parser().parse_args(argv)
    project = _project_dir(cfg)
    try:
        return _run(args, cfg, project)
    except (model.ReportError, KeyError) as e:
        print(f"factory report: {e}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace, cfg: Config, project: Path) -> int:
    if args.cmd == "show":
        _, report = _load(cfg, args.subject)
        print(json.dumps(report, indent=1, ensure_ascii=False) if args.json else text.render(report), end="" if not args.json else "\n")
        return 0
    if args.cmd == "render":
        _, report = _load(cfg, args.subject)
        if args.template:
            found = layout.available(project).get(args.template)
            if found is None:
                raise model.ReportError(f"no template `{args.template}` (the templates: {', '.join(layout.available(project))})")
            skipped: list[str] = []
        else:
            found, skipped = layout.usable(project, report)
        if found is None:
            raise model.ReportError("no template: the factory's default is missing")
        source = {"factory": "the factory's", "overridden": "your project's", "project": "your project's"}[found.source]
        out = page.render(report, found.path.read_text(errors="replace"), file=found.path.name, source=source, skipped=skipped)
        if args.output:
            Path(args.output).write_text(out)
            print(f"{args.output}: {found.path.name} ({source}), {len(out) // 1000} KB")
        else:
            sys.stdout.write(out)
        return 0
    if args.cmd == "check":
        if args.subject:
            _, report = _load(cfg, args.subject)
            problems = model.check(report)
            if args.written and not report.get("finding"):
                problems.append("no assistant has written the finding: the report holds only the engine's facts")
            names = [n for n in layout.names_for(report)]
            used, skipped = layout.usable(project, report)
            print(f"{args.subject}: " + ("fine" if not problems else "; ".join(problems)))
            print(f"drawn by: {used.path.name if used else 'nothing'} (looked for {', '.join(names)})" + (f"; skipped {'; '.join(skipped)}" if skipped else ""))
            return 1 if problems else 0
        bad = 0
        for name, found in layout.available(project).items():
            problems = layout.lint(found.path.read_text(errors="replace"))
            bad += bool(problems)
            print(f"{found.path.name} ({found.source}): " + ("fine" if not problems else "; ".join(problems)))
        for line in layout.name_problems(project):
            bad += 1
            print(line)
        return 1 if bad else 0
    if args.cmd == "write":
        kind, key = model.parse_subject(args.subject)
        raw = sys.stdin.read() if args.file == "-" else Path(args.file).read_text()
        try:
            value = json.loads(raw)
        except ValueError:
            value = raw.strip()  # plain words
        create = (kind, key, args.create) if args.create else None
        model.set_block(model.path_of(cfg.project, kind, key), "assistant", args.block, value, create=create)
        print(f"{args.subject}: wrote {args.block}")
        return 0
    return _template(args, project)


def _template(args: argparse.Namespace, project: Path) -> int:
    folder = overlay.project_folder(layout.KIND, project)
    if args.action == "list":
        for name, found in layout.available(project).items():
            note = " (the factory's has changed since you copied it)" if found.factory_changed else ""
            print(f"{name:<14} {found.source:<11} {found.path}{note}")
        return 0
    if args.action == "show":
        found = layout.available(project).get(args.name)
        if found is None:
            raise model.ReportError(f"no template `{args.name}`")
        print(found.path.read_text(errors="replace"), end="")
        return 0
    if args.action == "add":
        source = Path(args.file)
        name = args.name or source.stem
        if not overlay.NAME.fullmatch(name):
            raise model.ReportError(f"`{name}` is not a template name (lowercase letters, digits, dashes)")
        body = source.read_text(errors="replace")
        if problems := layout.lint(body):
            raise model.ReportError(f"{source.name} cannot be a template: " + "; ".join(problems))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.html").write_text(body)
        print(f"{folder / (name + '.html')}: commit it and it is used for work whose state or stage is `{name}`")
        for line in layout.name_problems(project):
            print(line)
        return 0
    if args.name not in overlay.factory_files(layout.KIND):
        raise model.ReportError(f"the factory has no template `{args.name}`")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{args.name}.html"
    if target.exists():
        raise model.ReportError(f"{target} exists")
    target.write_text(overlay.override_text(layout.KIND, args.name))
    print(f"{target}: a copy of the factory's `{args.name}`; change it and commit it")
    return 0
