"""The brief: what a person sees before they decide (D-31, docs/designs/outputs.md section 5).

A "You decide" step's `review` (over .factory.toml [review], over the Quick look set) picks views, kept files shown
in full, how much, and a form. The brief is built from what the run's steps left:

- fact views from the record: Blast radius, Code diff, Tests and CI, Stored data, Mockup, Cost; Scope from the design's
  own block (designscope.py): the files it will change, the project's rules among them, and those a change in flight
  also changes;
- written views (Summary, Architecture, Risks, Choices made) and the form's answers from one cheap agent pass per
  head commit, kept beside the run's outputs, so asking again on the same commit costs nothing;
- a view that doesn't apply to the run says so and shows nothing.

The same brief is printed in the terminal (`factory brief RUN`), listed by `factory inbox` and shown on the Desk.
Either executor keeps it when a run starts waiting (flow.wait_for_person; a session's without the written views); the
run skill shows it before it asks.

    build(project, run, step) -> dict          the brief (JSON-able)
    save(brief) / load(run_id, step)           kept as <outputs>/<run>/brief-<step>.json
    text(brief) -> str                         for a terminal
    waiting(resolve, extra) -> list[dict]      every decision that waits, from sessions and the engine
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

from . import agentresult, causes, designscope, keptpage, lenses, outputs, runlog, sdlc, templates
from .ui import fmt as ui_fmt

DIFF_LIMIT = {"short": 0, "everything": 150_000}  # a code diff's bytes in the brief (short: the stat only)
WRITTEN_TIMEOUT = 300
TEXT = {".md", ".txt", ".json", ".toml", ".yaml", ".yml", ".csv", ".log", ".patch", ".diff", ".py", ".sql"}
PAGES = keptpage.PAGES
PICTURES = frozenset(keptpage.PICTURES)
NOT_APPLICABLE = re.compile(r"\A\s*not applicable\b", re.I)


# ---- what the run left --------------------------------------------------------------------------------------------

def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else ""


def record(run: runlog.Run) -> dict[str, Any]:
    """The run's changes as one: every changed file (the latest record of each path), the tree its first step
    started on, the tree and commit its last step left."""
    left = runlog.outputs(run.id)
    files: dict[str, dict[str, Any]] = {}
    for o in left:
        for f in o["files"]:
            files[f["path"]] = f
    bases = [o["base"] for o in left if o["base"]]
    afters = [o["after"] for o in left if o["after"]]
    heads = [o["head"] for o in left if o["head"]]
    return {"outputs": left, "files": sorted(files.values(), key=lambda f: f["path"]),
            "base": bases[0] if bases else "", "after": afters[-1] if afters else "", "head": heads[-1] if heads else ""}


def _kind(name: str) -> str:
    suffix = Path(name).suffix.lower()
    return "page" if suffix in PAGES else "picture" if suffix in PICTURES else "text" if suffix in TEXT else "other"


def _kept(project: sdlc.Project, run: runlog.Run) -> list[dict[str, Any]]:
    """Every file the run's steps kept, the latest attempt of each step's work winning: a revision's file is the step's
    it resumes, so it takes the original's place."""
    from . import flow

    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for o in flow.produced(project, run):
        for k in o["kept"]:
            path = outputs.folder(run.id, o["step"], o["attempt"]) / k["name"]
            latest[(o["work"], k["name"])] = {"name": k["name"], "from": o["work"], "attempt": o["attempt"],
                                              "path": str(path), "bytes": k["bytes"], "seq": o["seq"],
                                              "kind": _kind(k["name"])}
    return list(latest.values())


# ---- fact views ---------------------------------------------------------------------------------------------------

def _blast_radius(rec: dict[str, Any], **_: Any) -> dict[str, Any] | None:
    files = rec["files"]
    if not files:
        return None
    folders: dict[str, list[dict[str, Any]]] = {}
    for f in files:
        parts = f["path"].split("/")
        folders.setdefault("/".join(parts[:2]) + "/" if len(parts) > 2 else parts[0] + ("/" if len(parts) > 1 else ""),
                           []).append(f)
    added, removed = sum(f["added"] for f in files), sum(f["removed"] for f in files)
    lines = [f"{len(files)} files ({outputs.tally_words(files)}), +{added} −{removed} lines, in {len(folders)} places:"]
    for folder, fs in sorted(folders.items(), key=lambda kv: -sum(f["added"] + f["removed"] for f in kv[1])):
        lines.append(f"- {folder} {outputs.tally_words(fs)}, +{sum(f['added'] for f in fs)} −"
                     f"{sum(f['removed'] for f in fs)}")
    return {"text": "\n".join(lines)}


def _diff(root: Path, rec: dict[str, Any], paths: list[str], limit: int) -> str:
    left, right = rec["base"], rec["after"] or rec["head"]
    if not (paths and left and right):
        return ""
    stat = _git(root, "diff", "--stat=100", left, right, "--", *paths)
    if not limit:
        return f"```\n{stat}```" if stat else ""
    patch = _git(root, "diff", "--no-color", left, right, "--", *paths)
    cut = f"\n… cut at {limit // 1000} KB" if len(patch) > limit else ""
    return f"```\n{stat}```\n\n```diff\n{patch[:limit]}{cut}\n```"


def _code_diff(rec: dict[str, Any], root: Path, detail: str, **_: Any) -> dict[str, Any] | None:
    paths = [f["path"] for f in rec["files"] if f["kind"] in ("code", "tests")]
    text = _diff(root, rec, paths, DIFF_LIMIT[detail])
    return {"text": text} if text else None


def _stored_data(rec: dict[str, Any], root: Path, detail: str, **_: Any) -> dict[str, Any] | None:
    paths = [f["path"] for f in rec["files"] if f["kind"] == "schema"]
    if not paths:
        return None
    return {"text": "Changed: " + ", ".join(f"`{p}`" for p in paths) + "\n\n" + _diff(root, rec, paths,
                                                                                     DIFF_LIMIT["everything"])}


def gate_line(report: dict[str, Any]) -> str:
    """What the review gate's report (lenses.REPORT) says, in one line: how many of its lenses reported, which did
    not, and its findings by severity."""
    entries = [e for e in report.get("lenses", []) if isinstance(e, dict)]
    told = [e["name"] for e in entries if e.get("reported") is True]
    silent = [e["name"] for e in entries if e.get("reported") is not True]
    findings = [f for f in report.get("findings", []) if isinstance(f, dict)]
    counts = ", ".join(f"{n} {s}" for s in lenses.SEVERITIES if (n := sum(f.get("severity") == s for f in findings)))
    if not entries:
        return "Review gate: no lens is listed, so none reported"
    return (f"Review gate: {len(told)} of {len(entries)} lenses reported"
            + (f" ({', '.join(told)})" if told and not silent else "")
            + (f"; no report from {', '.join(silent)}" if silent else "")
            + (f"; findings: {counts}" if counts else "; no findings"))


def _tests_ci(rec: dict[str, Any], run: runlog.Run, plan: list[dict[str, Any]], kept: list[dict[str, Any]] | None = None,
              **_: Any) -> dict[str, Any] | None:
    kinds = {e["id"]: e for e in plan}
    lines = []
    tests = [f["path"] for f in rec["files"] if f["kind"] == "tests"]
    if tests:
        lines.append(f"Tests changed ({len(tests)}): " + ", ".join(f"`{p}`" for p in tests[:20])
                     + (" …" if len(tests) > 20 else ""))
    gates = sorted((k for k in kept or [] if k["name"] == lenses.REPORT), key=lambda k: k["seq"])
    report = lenses.read_report(Path(gates[-1]["path"]))[0] if gates else None  # the latest: its head is asked about
    if report is not None:
        attempt = f" (attempt {gates[-1]['attempt']})" if gates[-1]["attempt"] > 1 else ""
        lines.append(f"- {gate_line(report).replace('Review gate', 'Review gate' + attempt, 1)}")
    for s in run.steps:
        e = kinds.get(s.step)
        if e and e["kind"] == "script" and s.result:
            attempt = f" (attempt {s.attempt})" if s.attempt > 1 else ""
            lines.append(f"- {e['name']}{attempt}: {s.result}")
    rows = {s.seq: s for s in run.steps}
    # a check run again within one attempt (the agent fixed what it named) shows its final state, in its first place
    last: dict[tuple[Any, str, str], dict[str, Any]] = {}
    for h in runlog.checks(runlog.hooks(run.id)):
        last[(h["seq"], h["phase"], h["name"])] = h
    for h in last.values():
        verdict = "passed" if h["code"] == 0 else f"failed ({causes.said(h['code'])})"
        row = rows.get(h["seq"])
        step = row.step if row else h["seq"]
        attempt = f", attempt {row.attempt}" if row and row.attempt > 1 else ""
        where = f"a command of {step}{attempt}" if h["phase"] == "run" else f"{h['phase']} {step}{attempt}"
        lines.append(f"- {h['name']} ({where}): {verdict}")
    return {"text": "\n".join(lines)} if lines else None


DOC_KINDS = ("page", "picture", "text")


def written_files(run: runlog.Run, rec: dict[str, Any]) -> list[dict[str, Any]]:
    """The documents, pages and pictures the run wrote or changed in the repo, read as they are at the run's head
    commit: {"path", "title", "kind", "bytes"}. By kind of file, never by name: whatever a flow's steps write (a design,
    a review, a mockup, a report) is found the same way. Tests and config are the code views' business."""
    head = rec["head"]
    out = []
    for f in rec["files"]:
        kind = _kind(f["path"])
        if kind not in DOC_KINDS or f["kind"] in ("tests", "config", "schema") or f["removed"] and not f["added"]:
            continue
        body = _git(Path(run.root), "show", f"{head}:{f['path']}") if head else ""
        out.append({"path": f["path"], "kind": kind, "bytes": len(body.encode()),
                    "title": title_of(f["path"], body if kind == "text" else "")})
    return out


def changed_file(run: runlog.Run, path: str) -> bytes | None:
    """A file the run changed, as it is at the run's head commit, by a path its record lists (never a client's own
    path); None when the record has no such file or the commit is gone."""
    rec = record(run)
    if not rec["head"] or path not in {f["path"] for f in rec["files"]}:
        return None
    done = subprocess.run(["git", "show", f"{rec['head']}:{path}"], cwd=run.root, capture_output=True)
    return done.stdout if done.returncode == 0 else None


def title_of(path: str, body: str) -> str:
    """What a document is called to a reader: its first heading, else its file's name in words."""
    for line in body.splitlines():
        if line.startswith("#") and line.strip("# ").strip():
            return line.strip("# ").strip()
    return Path(path).stem.replace("-", " ").replace("_", " ").capitalize()


def lead_of(body: str, lines: int = 6) -> str:
    """The first words of a document past its heading: enough to know what it is before opening it."""
    kept = [ln for ln in body.splitlines() if ln.strip() and not ln.startswith("#")]
    return "\n".join(kept[:lines])


def _documents(rec: dict[str, Any], run: runlog.Run, **_: Any) -> dict[str, Any] | None:
    found = [d for d in written_files(run, rec) if d["kind"] == "text"]
    if not found:
        return None
    head = rec["head"]
    lines = []
    for d in found:
        lead = lead_of(_git(Path(run.root), "show", f"{head}:{d['path']}"), 3) if head else ""
        lines.append(f"- {d['title']} ({d['path']})" + (f"\n  {lead.replace(chr(10), ' ')[:300]}" if lead else ""))
    return {"text": "\n".join(lines), "items": found}


def _mockup(kept: list[dict[str, Any]], rec: dict[str, Any], run: runlog.Run,
            listed: frozenset[tuple[str, str]] = frozenset(), **_: Any) -> dict[str, Any] | None:
    """Pages and pictures to look at. A file the review shows itself (`listed`) is not one, nor is what a listed page's
    step kept beside it: those are the report and its illustrations."""
    paged = {step for step, name in listed if _kind(name) == "page"}
    shown = [k for k in kept if k["kind"] in ("page", "picture") and k["from"] not in paged
             and (k["from"], k["name"]) not in listed]
    shown += [{**d, "name": d["title"], "from": "the change"} for d in written_files(run, rec)
              if d["kind"] in ("page", "picture")]
    if not shown:
        return None
    return {"text": "\n".join(f"- {k['name']} from {k['from']}" for k in shown), "items": shown}


def _cost(run: runlog.Run, records: list[Any] | None, **_: Any) -> dict[str, Any] | None:
    if records is None:
        return None
    from . import flow

    timeline = flow.run_timelines([run], records)[0]
    if not timeline["tokens"]:
        return None
    lines = [f"{flow.usd(timeline['cost'])} in all, {timeline['tokens']:,} tokens:"]
    for s in timeline["steps"]:
        if s["tokens"]:
            attempt = f" (attempt {s['attempt']})" if s["attempt"] > 1 else ""
            lines.append(f"- {s['step']}{attempt}: {flow.usd(s['cost'])}, {s['tokens']:,} tokens")
    return {"text": "\n".join(lines)}


def _scope(rec: dict[str, Any], run: runlog.Run, root: Path, project: sdlc.Project, **_: Any) -> dict[str, Any] | None:
    """What the run's design declares it will change, as the work stands: the files, the project's rules among them
    (the build may change those once the design is approved, and nothing else of the rules), and each one a change in
    flight also changes."""
    key = run.on("task")
    text = designscope.at(root, designscope.designs_pattern(project.cfg), key, rec["head"]) if key else None
    if text is None:
        return None
    found, problems = designscope.read(text)
    if found is None:
        return {"text": "Not known: " + "; ".join(problems) + "."}
    rules = designscope.rules(project.cfg, found.files)
    lines = [f"{len(found.files)} files." + (f" Blocked by {', '.join(found.blocked_by)}." if found.blocked_by else "")]
    if rules:
        lines += ["", "The project's rules among them: approving lets the build change these, and no other rule:"]
        lines += [f"- {f}" for f in rules]
    before = designscope.approved(project, run, root)  # what a person approved earlier in this run, if anything
    if wider := [f for f in rules if before is not None and f not in designscope.rules(project.cfg, before.files)]:
        lines += ["", "New since the design was approved: the build found it needs these, and the approval asked for "
                      "now is for them:"]
        lines += [f"- {f}" for f in wider]
    prs, unread = designscope.open_prs(root)
    overlap = designscope.in_flight(run, found.files, prs)
    if overlap:
        lines += ["", "Also changed by a change in flight:"]
        lines += [f"- {f}: {'; '.join(where)}" for f, where in overlap]
    else:
        lines += ["", "No change in flight changes them."]
    if unread:
        lines.append(f"Open pull requests could not be read ({unread}): this covers the open runs only.")
    return {"text": "\n".join(lines), "items": [{"path": f, "rules": f in rules,
                                                 "in_flight": dict(overlap).get(f, [])} for f in found.files]}


FACTS: dict[str, Callable[..., dict[str, Any] | None]] = {
    "blast_radius": _blast_radius, "code_diff": _code_diff, "stored_data": _stored_data, "tests_ci": _tests_ci,
    "mockup": _mockup, "documents": _documents, "cost": _cost, designscope.VIEW: _scope,
}


def _records(run: runlog.Run) -> list[Any] | None:
    """The run's turns as the costs page prices them; None when the usage store can't be read."""
    try:
        from . import cost

        settings = cost.load()
        since = runlog.parse_ts(run.started) or dt.datetime.now(dt.timezone.utc)
        return [r for r in cost.session_records(settings, since) if r.project == run.project]
    except Exception:  # noqa: BLE001 — Cost is one view; the brief stands without it
        return None


# ---- written views: one cheap agent pass per head commit ----------------------------------------------------------

def _written_path(run_id: str, head: str, form: str) -> Path:
    return outputs.root() / run_id / f"brief-written-{(head or 'none')[:12]}{'-' + form if form else ''}.json"


def _prompt(project: sdlc.Project, run: runlog.Run, rec: dict[str, Any], kept: list[dict[str, Any]],
            form: templates.Template | None) -> str:
    """What the written pass is told: the run, the change and the files its steps kept, whole when they fit the
    writer's window (the catalog's [windows]), so it spends no turn reading them. What does not fit is given as its
    path and size, the smallest kept files inline first; the change's stat, what it most needs, is always there."""
    written = {vid: v for vid, v in project.catalog.views.items() if v["made"] == "written"}
    steps = "\n".join(f"- {o['step']}: {o['summary'] or 'no summary'}" for o in rec["outputs"])
    keys = {vid: f"{v['name']}: {v['does']}" for vid, v in written.items()}
    if form:
        keys["form"] = ("an object answering each of these questions from what the run did, by its title: "
                        + "; ".join(f"{s.title}: {s.guidance}" for s in form.sections))
    root, paths = Path(run.root), [f["path"] for f in rec["files"]]
    stat = _diff(root, rec, paths, 0)
    texts = [(f"--- {k['name']} (kept by {k['from']})", Path(k["path"])) for k in kept
             if k["kind"] == "text" and Path(k["path"]).is_file()]
    patch = _patch(root, rec, paths)

    def told(parts: list[str]) -> str:
        return ("You write the brief a person reads before deciding on a software change. Use only what is below and "
                "the files it names; say \"Not applicable\" for anything the change doesn't touch. Plain words, short "
                "lines, no colour words. Start the summary with one sentence that says what is being decided about: "
                "no heading, no preamble, no task number.\n\n"
                f"Acts on: {run.about or 'the project'} (flow {run.process})\nSteps so far:\n{steps or '- none'}\n"
                f"Files: {outputs.tally_words(rec['files']) or 'none'}\n{stat}" + "".join(f"\n\n{p}" for p in parts)
                + "\n\nReply with one JSON object and nothing else, with these keys (each value Markdown text):\n"
                + "\n".join(f"- {k}: {v}" for k, v in keys.items()))

    whole = [f"{head} ---\n{path.read_text(errors='replace')}" for head, path in texts]
    whole += [f"```diff\n{patch}\n```"] if patch else []
    model = project.catalog.cheap_model
    if project.catalog.fits(model, prompt := told(whole)):
        return prompt
    parts: list[str] = []
    for head, path in sorted(texts, key=lambda t: t[1].stat().st_size):
        inline = f"{head} ---\n{path.read_text(errors='replace')}"
        parts.append(inline if project.catalog.fits(model, told([*parts, inline])) else
                     f"{head}: in {path} ({ui_fmt.size(path.stat().st_size)}). Read what you need of it.")
    if patch:
        kept_patch = outputs.root() / run.id / "brief-change.diff"
        kept_patch.parent.mkdir(parents=True, exist_ok=True)
        kept_patch.write_text(patch)
        parts.append(f"The whole patch is in {kept_patch} ({ui_fmt.size(len(patch.encode()))}), too long to give here. "
                     "Read what you need of it: the stat above says which files changed and how much.")
    return told(parts)


def _patch(root: Path, rec: dict[str, Any], paths: list[str]) -> str:
    """The change's patch, whole; "" when there is none to tell."""
    left, right = rec["base"], rec["after"] or rec["head"]
    return _git(root, "diff", "--no-color", left, right, "--", *paths) if paths and left and right else ""


WRITER_TOOLS = ("Read", "Glob", "Grep")  # the brief writer's only tools: it reads, and replies on stdout


def writer_env(run: runlog.Run) -> dict[str, str]:
    """The brief writer's environment: the caller's, marked as a step of the run (flow.IN_FLOW)."""
    from .flow import IN_FLOW

    return {**os.environ, IN_FLOW: run.id}


def _parse(reply: str) -> dict[str, Any]:
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the reply")
    found = json.loads(reply[start:end + 1])
    if not isinstance(found, dict):
        raise ValueError("the reply is not a JSON object")
    return found


def written(project: sdlc.Project, run: runlog.Run, rec: dict[str, Any], kept: list[dict[str, Any]],
            form: templates.Template | None) -> tuple[dict[str, Any], str]:
    """The written views and the form's answers for the run's head commit: kept, else one agent pass on the catalog's
    cheap model (its `cheap_model`). (texts by view id, plus "form"; "" or why there are none)"""
    from . import runner

    head = rec["head"] or _git(Path(run.root), "rev-parse", "HEAD").strip()
    path = _written_path(run.id, head, form.name if form else "")
    if path.is_file():
        return json.loads(path.read_text()), ""
    prompt = _prompt(project, run, rec, kept, form)
    # it reads what the run left and replies with the brief: no Bash, and it runs as a step of the run, so the CLI
    # refuses it an answer even if what it reads tells it to give one
    argv = runner.agent_argv(project.cfg, prompt, project.catalog.cheap_model, tools=list(WRITER_TOOLS),
                              deny=("Bash",))
    try:
        done = subprocess.run(argv, cwd=run.root if Path(run.root).is_dir() else None, capture_output=True,
                              text=True, timeout=WRITTEN_TIMEOUT, env=writer_env(run))
        if done.returncode:
            return {}, f"the agent exited {done.returncode}: {(done.stderr or done.stdout).strip()[-200:]}"
        reply = agentresult.read(project.cfg.agent_result, done.stdout)
        if reply.failed:
            return {}, f"the agent ended in error: {reply.message.strip()[-200:]}"
        texts = _parse(reply.message)
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        return {}, f"not written: {e}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(texts, indent=2))
    return texts, ""


# ---- the brief ----------------------------------------------------------------------------------------------------

def answer_command(run: runlog.Run, step: str) -> str:
    if run.executor == "engine":
        return f"factory engine flow answer {run.id} {step} OUTCOME"
    return f"factory sdlc run answer {run.id} {step} OUTCOME --repo {run.root}"


SPEND_OFF = "not written: the spend switch was off when the decision opened (its written views are an agent pass)"


def build(project: sdlc.Project, run: runlog.Run, step: str, *, write: bool = True,
          records: list[Any] | None | bool = True, unwritten: str = "") -> dict[str, Any]:
    """The brief for the decision `step` of `run`. `write=False` leaves the written views out (no agent pass), and
    `unwritten` says why on each of them and in the brief (SPEND_OFF); `records`: the run's usage records for Cost
    (True: read them; None: no Cost)."""
    from . import flow

    plan = flow.plan(project, run.process)
    entry = next((e for e in plan if e["id"] == step), None)
    if entry is not None and entry["kind"] == "agent" and (item := flow.waiting(project, run)) and item["step"] == step:
        # an agent step blocked on a question: what is decided is its answer, and nothing else is under review
        return {**item, "finding": item["question"], "set": "", "set_name": "The agent asks", "detail": "a question",
                "head": record(run)["head"], "views": [], "files": [], "form": None, "written": "",
                "answer": answer_command(run, step) + " --note 'your answer'", "revised": ""}
    if entry is None or entry["kind"] != "human":
        raise flow.FlowError(f"`{step}` is not a decision of {run.process}")
    review = sdlc.effective_review(project, entry)
    rec = record(run)
    kept = _kept(project, run)
    root = Path(run.root)
    listed = frozenset((w["from"], w["file"]) for w in review["files"])
    form = templates.resolve(project.dir, review["form"]) if review["form"] else None
    wants_written = any(project.catalog.views[v]["made"] == "written" for v in review["views"]) or form is not None
    texts, why = (written(project, run, rec, kept, form) if write and wants_written
                  else ({}, unwritten if wants_written else ""))
    used = _records(run) if records is True and "cost" in review["views"] else (records or None)
    views = []
    for vid in review["views"]:
        v = project.catalog.views[vid]
        if v["made"] == "fact":
            made = FACTS[vid](rec=rec, root=root, detail=review["detail"], run=run, plan=plan, kept=kept,
                              records=used, listed=listed, project=project)
        else:
            text = texts.get(vid)
            made = None if text is None or NOT_APPLICABLE.match(str(text)) else {"text": str(text)}
            if text is None and wants_written:
                made = {"text": "", "pending": why or "written when the brief is built with its agent pass"}
        views.append({"id": vid, "name": v["name"], "group": v["group"], "group_name": sdlc.VIEW_GROUPS[v["group"]],
                      "made": v["made"], "applies": made is not None, **(made or {"text": ""})})
    files = []
    for want in review["files"]:
        found = next((k for k in kept if k["from"] == want["from"] and k["name"] == want["file"]), None)
        item = {"name": want["file"], "from": want["from"], "path": found["path"] if found else "",
                "seq": found["seq"] if found else 0,
                "kind": _kind(want["file"]), "bytes": found["bytes"] if found else 0, "text": None,
                "missing": found is None}
        if found and item["kind"] == "text" and Path(found["path"]).is_file():  # what is decided about: whole
            item["text"] = Path(found["path"]).read_text(errors="replace")
        files.append(item)
    form_part = None
    if form:
        answers = texts.get("form") if isinstance(texts.get("form"), dict) else {}
        form_part = {"template": form.name, "purpose": form.purpose,
                     "sections": [{"title": s.title, "answer": str(answers.get(s.title, ""))} for s in form.sections],
                     "boxes": list(form.boxes)}
    open_step = run.open_step
    return {
        "run": run.id, "project": run.project, "process": run.process,
        "name": str(project.processes[run.process].get("name", run.process)),
        "target": run.target, "subject": run.subject,
        "executor": run.executor, "step": step, "step_name": entry["name"], "asks": entry.get("asks", "always"),
        "shows": entry.get("shows", ""), "finding": first_sentence(_report_files(run).get("headline", "")),
        "since": open_step.begun if open_step and open_step.step == step else "",
        "set": review["set"], "set_name": review["set_name"], "detail": review["detail"], "head": rec["head"],
        "views": views, "files": files, "form": form_part, "written": why,
        "outcomes": list(entry.get("outcomes", [])), "answer": answer_command(run, step),
        **flow.answer_facts(project, run, entry), "revised": revised(project, run, step),
    }


def path_for(run_id: str, step: str) -> Path:
    return outputs.root() / run_id / f"brief-{step}.json"


def save(brief: dict[str, Any]) -> Path:
    path = path_for(brief["run"], brief["step"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(brief, indent=2))
    return path


def load(run_id: str, step: str) -> dict[str, Any] | None:
    path = path_for(run_id, step)
    return json.loads(path.read_text()) if path.is_file() else None


def text(brief: dict[str, Any]) -> str:
    """The brief for a terminal: the decision, each view under its group, the files in full, the form, the answer."""
    lines = [f"{brief['step_name']} · {brief['name']} · {brief['project']}" + (f" · {brief['subject']}" if brief["subject"]
                                                                               else ""),
             f"{brief['set_name']} ({brief['detail']})" + (f" · {brief['shows']}" if brief["shows"] else ""), ""]
    if brief.get("finding"):  # a brief kept before this has none
        lines += [brief["finding"], ""]
    group = ""
    for v in brief["views"]:
        if v["group_name"] != group:
            group = v["group_name"]
            lines += [f"== {group} ==", ""]
        if v.get("pending"):
            lines += [f"## {v['name']}", f"(not written yet: {v['pending']})", ""]
        elif not v["applies"]:
            lines += [f"## {v['name']}: doesn't apply to this run", ""]
        else:
            lines += [f"## {v['name']}", v["text"].rstrip(), ""]
    for f in brief["files"]:
        if f["missing"]:
            lines += [f"== {f['name']} from {f['from']}: not kept in this run ==", ""]
        elif f["text"] is not None:
            lines += [f"== {f['name']} from {f['from']} ==", f["text"].rstrip(), ""]
        else:
            lines += [f"== {f['name']} from {f['from']}: open {f['path']} ==", ""]
    if brief["form"]:
        lines += [f"== Form: {brief['form']['template']} =="]
        for s in brief["form"]["sections"]:
            lines += [f"## {s['title']}", s["answer"] or "(not answered)", ""]
        lines += [f"[ ] {b}" for b in brief["form"]["boxes"]]
        if brief["form"]["boxes"]:
            lines += ["(tick every box before you approve)", ""]
    lines.append("Answer: " + brief["answer"].replace("OUTCOME", " | ".join(brief["outcomes"]) or "OUTCOME"))
    return "\n".join(lines)


def form_boxes(project: sdlc.Project, process: str, step: str) -> list[str]:
    """The boxes of a decision's form: what the person confirms before Approve."""
    from . import flow

    entry = next((e for e in flow.plan(project, process) if e["id"] == step), None)
    form = sdlc.effective_review(project, entry)["form"] if entry and entry["kind"] == "human" else ""
    found = templates.resolve(project.dir, form) if form else None
    return list(found.boxes) if found else []


def unticked(project: sdlc.Project, process: str, step: str, outcome: str, ticked: set[int] | bool) -> list[str]:
    """The form's boxes an approval leaves unticked (`ticked`: their indexes, or True for all): none may be."""
    if outcome != "approved" or ticked is True:
        return []
    return [b for i, b in enumerate(form_boxes(project, process, step)) if not ticked or i not in ticked]


def deliverables(project: sdlc.Project, run: runlog.Run) -> dict[str, Any]:
    """What the run's steps left, whatever the step, for a list to link: the files they kept ({"name", "from",
    "seq"}), the documents, pages and pictures they wrote in the repo ({"path", "title", "kind"}), and how many
    other files they changed."""
    rec = record(run)
    kept = [{"name": k["name"], "from": k["from"], "seq": k["seq"]} for k in _kept(project, run)]
    docs = written_files(run, rec)
    shown = {d["path"] for d in docs}
    return {"kept": kept, "documents": docs, "other": sum(1 for f in rec["files"] if f["path"] not in shown)}


# ---- the case: what a list and a panel lead with ------------------------------------------------------------------

CASE_FILES = {"finding.txt": "headline", "words.txt": "words", "decisions.json": "asks", "unknown.json": "unknown"}
HEADLINE_LIMIT = 280
_PREAMBLE = re.compile(r"\A(task \S+.*in plain words\.?|not applicable\b.*|summary:?)\Z", re.I)
_LABEL = re.compile(r"\A(what (the run )?changed|why|status):\s*", re.I)


def first_sentence(body: str) -> str:
    """The first thing a written text actually says: its first line that is prose, past headings, preambles and
    fences; a long one is cut at a sentence's end."""
    fenced = False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        text = line.strip()
        if fenced or not text or text.startswith("#"):
            continue
        text = _LABEL.sub("", text.lstrip("-*> ").replace("**", "")).strip()
        if not text or _PREAMBLE.match(text):
            continue
        if len(text) > HEADLINE_LIMIT:
            cut = text[:HEADLINE_LIMIT]
            end = cut.rfind(". ")
            return cut[:end + 1] if end > 40 else cut.rsplit(" ", 1)[0] + "…"
        return text[:1].upper() + text[1:]
    return ""


def _report_files(run: runlog.Run) -> dict[str, str]:
    """The newest case files the run's steps kept since its last decision: what a report step wrote for this one, and
    never what was written for an earlier question."""
    answered = max((s.seq for s in run.steps if (s.who or s.auto) and s.result), default=0)
    found: dict[str, str] = {}
    for o in runlog.outputs(run.id):
        if o["seq"] <= answered:
            continue
        for k in o["kept"]:
            path = outputs.folder(run.id, o["step"], o["attempt"]) / k["name"]
            if k["name"] in CASE_FILES and path.is_file():
                found[CASE_FILES[k["name"]]] = path.read_text(errors="replace")
    return found


def _json_list(body: str) -> list[Any]:
    try:
        found = json.loads(body) if body else []
    except ValueError:
        return []
    return found if isinstance(found, list) else []


def revised(project: sdlc.Project, run: runlog.Run, step: str) -> str:
    """What the revision this decision asks about again did: the summary of the `resume` step that ended ok since the
    step's last answer (how many files it changed when it left none, as a discussion may); "" when none did."""
    from . import flow

    answers = [s.seq for s in run.steps if s.step == step and s.ended]
    revising = {e["id"] for e in flow.plan(project, run.process) if e.get("resume")}
    row = next((s for s in reversed(run.steps) if answers and s.seq > answers[-1] and s.step in revising
                and s.result == "ok"), None)
    if row is None:
        return ""
    left: dict[str, Any] = next((o for o in runlog.outputs(run.id) if o["seq"] == row.seq), {})
    count = len(left.get("files") or []) or len(left.get("kept") or [])
    return str(left.get("summary") or "") or f"{count} file{'' if count == 1 else 's'} changed"


def case(run: runlog.Run, brief: dict[str, Any] | None) -> dict[str, Any]:
    """What a decision leads with: {"finding", "headline", "words", "question", "why", "options", "unknown", "revised"}. A report
    step since the last decision says it in its own files: "finding" is the report's own sentence, or "". The headline
    is that sentence, else the first thing the written summary says, else the title of the first file under review.
    Anything not there is left empty, never made up. An agent step's question leads with itself: the run's report says
    nothing about it."""
    if brief and brief.get("question"):
        return {"finding": "", "headline": str(brief["question"]), "question": "", "why": "", "options": [],
                "revised": "", "unknown": [],
                "words": (f"The agent of “{brief.get('step_name', brief.get('step', ''))}” stopped to ask you this. "
                          "Your answer goes back to it, in the same session, and it goes on.")}
    said = _report_files(run)
    ask = next((a for a in _json_list(said.get("asks", "")) if isinstance(a, dict) and a.get("status") == "open"), {})
    summary = next((v["text"] for v in (brief or {}).get("views", [])
                    if v["id"] == "summary" and v["applies"] and not v.get("pending")), "")
    options = ask.get("options")
    reviewed = next((title_of(f["name"], f["text"]) for f in (brief or {}).get("files", []) if f.get("text")), "")
    return {
        "finding": first_sentence(said.get("headline", "")),
        "headline": first_sentence(said.get("headline", "")) or first_sentence(summary) or reviewed,
        "words": said.get("words", "").strip(),
        "question": str(ask.get("question", "")),
        "why": str(ask.get("why", "")),
        "options": [{k: o.get(k, "") for k in ("label", "effect", "reversible", "recommended")}
                    for o in (options if isinstance(options, list) else [])
                    if isinstance(o, dict) and not o.get("later")],
        "revised": str((brief or {}).get("revised") or ""),
        "unknown": [str(u) for u in _json_list(said.get("unknown", ""))],
    }


def waiting(resolve: Callable[[runlog.Run], Any] | None = None,
            extra: Callable[[sdlc.Project, runlog.Run, dict[str, Any]], None] | None = None,
            handled: bool = False) -> list[dict[str, Any]]:
    """Every decision that waits, oldest first, from sessions and the engine: a run waits when its open step is a human
    step (flow.waiting). It reads only. `resolve(run)` is a context manager giving the project as merged (default: the
    run's own checkout on origin's default branch; the engine passes its own); `extra` adds what a face shows to each
    item. Without `extra` a kept brief answers without opening the checkout. A run whose wait can't be read (its
    checkout is gone, its project won't load) is listed too, as unknown: its `unread` says why, and it offers no answer.
    It is never hidden, and never taken for one that waits (`waiting_runs`). A wait support's case asks the person
    about instead (its `handled`) is left out unless `handled`: it waits, and the person is asked once, by the case."""
    from . import config, flow

    def own(run: runlog.Run) -> Any:
        root = Path(run.root)
        if not root.is_dir():
            raise FileNotFoundError(f"its checkout {root} is removed")
        return flow.at_ref(root, f"origin/{config.load(root).default_branch}")

    found = []
    for run in runlog.open_runs():
        open_step = run.open_step
        if open_step is None:
            continue
        saved = load(run.id, open_step.step) if extra is None else None
        if saved is None:
            try:
                opened = (resolve(run) if resolve else None) or own(run)
                with opened as project:
                    item = flow.waiting(project, run)
                    if item is None:
                        continue
                    if extra is not None:
                        extra(project, run, item)
            except Exception as e:  # noqa: BLE001 — one unreadable run hides no other, and is itself listed as unknown
                found.append(_unread(run, open_step.step, f"{type(e).__name__}: {e}"[:300]))
                continue
            saved = {**item, "answer": answer_command(run, item["step"])}
        if saved.get("handled") and not handled:
            continue
        found.append({**saved, "since": open_step.begun})
    return found


def _unread(run: runlog.Run, step: str, why: str) -> dict[str, Any]:
    """A run whose wait could not be read, as an item of `waiting`: where the run log says it stands and why it is
    unknown; nothing to answer."""
    return {"run": run.id, "project": run.project, "process": run.process, "name": run.process, "target": run.target,
            "subject": run.subject, "step": step, "step_name": step, "executor": run.executor, "shows": "",
            "outcomes": [], "exits": {}, "since": next((s.begun for s in reversed(run.steps) if s.step == step), ""),
            "unread": why}


def waiting_runs(resolve: Callable[[runlog.Run], Any] | None = None) -> set[str]:
    """The runs known to wait for a person: a run whose wait can't be read is not one (it holds its place), nor one whose
    session works on while it asks (`working`: overdue)."""
    return {i["run"] for i in waiting(resolve, handled=True) if not i.get("unread") and not i.get("working")}
