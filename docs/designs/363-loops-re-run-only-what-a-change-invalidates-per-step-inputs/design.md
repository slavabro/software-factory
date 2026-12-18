# #363: A re-entered step gets the person's feedback, its previous output and what changed; reviews re-check incrementally

**Design:** reviewed

## Description

When a person answers "changes", the run goes back to a named step and every step after it runs again in full. A
step that runs again gets only a paragraph in its prompt (`flow.reentry`): it is not told what it made last time or what
changed since, so the Opus design review re-runs every lens on every round. This task gives every agent step that runs
again three fixed files (the person's feedback, its previous output, what changed since), and teaches `review-design`
to re-check incrementally from them, as CodeRabbit and Devin review a new push. The paragraph stays in the prompt word
for word, so every skill that reads it today, the factory's and every consumer project's, keeps working; `feedback.md`
is the same text. Nothing in the engine, the Desk or the run store changes.

## Prior art

Read on 2026-12-17 and 2026-12-18 (the research note behind the re-scope). Each row says what this design takes.

| System | What it does | This design | Source |
|---|---|---|---|
| Anthropic, "Building effective agents" | Add complexity "only when it demonstrably improves outcomes". | The smallest change that carries the saving; the engine part waits for the measure (#366). | [building-effective-agents](https://www.anthropic.com/engineering/building-effective-agents) |
| Anthropic, harness design for long-running apps | "Every component in a harness encodes an assumption about what the model can't do on its own"; components were removed one at a time to see which carried load. | Spend per step is measured before and after; it decides whether #366 is built. | [harness-design-long-running-apps](https://www.anthropic.com/engineering/harness-design-long-running-apps) |
| Claude Agent SDK | "Capture the results you need ... as application state and pass them into a fresh session's prompt. This is often more robust" than resuming. | Three files for a fresh agent, not a resumed session. | [sessions](https://code.claude.com/docs/en/agent-sdk/sessions) |
| Anthropic, context engineering | "The smallest possible set of high-signal tokens"; just-in-time references (paths) over pre-loading. | The files are named in one prompt line; `changes.md` gives paths and the git command, not a pasted patch. | [effective-context-engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) |
| CodeRabbit | `@coderabbitai review` reviews the commits since its last review; `full review` reviews every file again from scratch. | Incremental by default on re-entry; the words "full review" in the person's answer force a full pass. | [review commands](https://docs.coderabbit.ai/reference/review-commands) |
| Devin Review | On a new push it "carries earlier findings forward and checks whether the new commits fixed them", and reviews the whole PR again when the change is large. | The review keeps its findings, re-checks them against the diff, carries untouched lenses forward, and runs in full on a large change. | [Devin Review](https://docs.devin.ai/work-with-devin/devin-review) |
| Cursor Bugbot | Reads its earlier comments to avoid repeating itself. | The earlier `review-findings.md` is the reviewer's memory. | [bugbot](https://cursor.com/docs/bugbot) |
| LangGraph | After a checkpoint, the nodes past the re-entry point run again. | The engine keeps that rule; the saving is inside the reviewer. | [time travel](https://docs.langchain.com/oss/python/langgraph/time-travel) |

**The saving, stated honestly.** The `design` step runs on every round and almost always edits the design, so an
engine that keeps a step "when nothing it reads changed" would keep almost nothing in the design loop, and the merge
loop has no step it could keep. The real saving is inside the Opus review: lenses whose domain the round did not touch
are carried forward instead of run again. `design` and `report` still run in full each round. How much that saves is not
known until it is measured; the first and last checklist items measure it, and that measure is the only evidence for
#366.

## Deliberately not built / follow-up tasks

| Not built | Why not now | Where it goes |
|---|---|---|
| Script-step outcome routing: the merge gate reports `conflict` and the flow takes a short path instead of `on_fail` back to Build (run e7d0, #346) | It is routing (`flow._after`), not context or review; it is the larger loss today (a conflict repeats Build to the gate and cancels the head-bound approval). | **#365**, P1, a separate task built first. |
| The `if-changed` keep-the-result policy, the `kept` row, the "Run every step again" box, reads digests | Saves almost nothing in today's loops (above). Its first design bumped the `runs` store v5 to v6, and the factory never migrates a store (`plugins/factory/sfactory/stores.py`): the bump wipes run history, usual step times and approval trust streaks. | **#366**, only if the measure here shows rounds where a whole step could have been kept; it must not bump the run store (reads go in files beside the step's outputs, or in a store that migrates). |
| Incremental review in the merge loop's gate (`review-code`) | The gate is the last full review before merge, and its block is what the merge bar checks (`[merge] review_check`): carrying a lens forward needs a "carried forward" form in the block and the `pr-review` template, not a small change. It gets the three files from this task already. | A follow-up task, once the design loop's measure shows incremental review saves without missing findings. |
| A Desk hint or box for a full pass | Needs a Desk and engine change; the words "full review" in the note do it without one. | With #366's box, if ever. |
| A triage step, a model-written re-run plan, part providers, areas, a `words` input, `full_after`, more policies, a ledger, a max-rounds cap, a per-step switch for the files, resuming the step's previous agent session | Each was in an earlier version; none is needed by a reviewer given the words, its findings and the diff. Both loops pass through a person each round. | Only if a measured round shows the need. |

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sfactory/flow.py` | Modify | `REENTRY_FILES`, `reentry_files` (pure: names them, in a `reentry/` folder of the inputs folder), `_write_reentry` (writes them once per attempt, after the catch-up merge), `feedback` (today's `reentry` paragraph word for word, plus a line for an interrupted last attempt), `_reasons`, `sent_back` (the catch-up condition), `_previous_text`, `_changes_text`; `context` keeps the paragraph inline and names the files; `_begin` writes them; `reentry` is replaced by `feedback`. |
| 1b | `plugins/factory/sfactory/outputs.py` | Modify | `changes` (and `_git`) take a `timeout` (default 300 s as today), so `changes.md`'s reads are capped at `REENTRY_GIT_TIMEOUT` without a second copy of the diff parsing (build review). |
| 2 | `tests/test_reentry.py` | Create | Phase A: the files end to end on a temp run log and git repo, session and engine executors. Phase B: the review step through a changes answer, and the skills' contract. |
| 3 | `plugins/factory/skills/review-design/SKILL.md` | Modify | Keep `review-findings.md`; on re-entry review incrementally from the three files; full on "full review", no earlier findings, an unknown change or a rewrite. |
| 4 | `docs/factory-sdlc.md` | Modify | The re-entry files and "full review" in the answer's note. |

Four files, and a `timeout` parameter in `outputs.py` (1b, from the build review). The mockup of the earlier version
is deleted: nothing a person sees on the Desk changes. The earlier rows for `implement-feature`, `design-task` and
`draft-task` are removed (architect lens): the paragraph they read stays in the prompt word for word, so they need no
change, and neither does a consumer project's own skill or step `instructions`.

## Technical Design

### What a step that runs again receives

An agent step that ended before in this run (any attempt, any result) is given three files in a folder of their own,
`reentry/` inside its inputs folder (`flow.inputs_folder(run, step, attempt) / "reentry"`, beside its output folder,
never in the repo, never committed). Their own folder because the inputs folder has other writers: templates and
sources are written there as `<name>.md` (a project may add a template called `changes`), and `production-act.json`.

| File | Holds |
|---|---|
| `feedback.md` | The paragraph the prompt carries, the same text (`feedback`): today's `reentry` paragraph word for word ("This step runs again. What sent it back:", each thing that sent it back since its last attempt: a person's `changes` with their words verbatim, or a pointer to the comments when they gave none; a step that `failed` or was `rejected`, with its note; on the engine the catch-up merge note; the "done on paper" check). New: a line when its own last attempt ended `interrupted` (the machine slept), and, with nothing else to say, "Nothing sent it back: the run came round to it again." |
| `previous.md` | Its last attempt: the attempt and its result, its output folder and kept files, the repo paths it changed and its commit, its summary. |
| `changes.md` | Each path that differs between the work as its last attempt left it (that attempt's `head` commit, else its `after` snapshot) and the work as this attempt begins (the tree `_open_outputs` recorded for it), with kind of change and line counts, at most `FILES_SHOWN` (20) by name after the count line, and the command for one path's patch: `git diff <base> -- <path>`, with the note that a path added since and not committed shows no patch there. "Nothing in the work changed." when none; "It could not be told: read the work as it is." when git cannot say (no base, a base git no longer has, a git that fails or takes more than `REENTRY_GIT_TIMEOUT`, 30 s). |

The prompt (`context`) keeps the paragraph inline, as today, then names the files in one line: "Read also, in
<folder>: previous.md (...) and changes.md (...); feedback.md holds this paragraph. A file missing there could not be
written." The person's words thus stay in
every prompt: `design-task`, `implement-feature` and `draft-task`, and any consumer project's skills and step
`instructions`, read what they read today. A step that ran before but that nothing sent back (a run that came round
to it, a step the machine's sleep cut short) now gets the paragraph too, with the line that says so; the catch-up merge
condition (`sent_back`) does not change. No setting turns the files on or off and no step is named: every agent step of
every flow gets them, in a session and on the engine alike.

### Where they are named and written

```
flow_next (engine) ─ advance ─ context(..., attempt) ── the paragraph and the files' names  (pure: the run log only)
flow_begin / session begin ─ _begin:
      catch_up (engine, when sent back) → runlog.begin → _open_outputs → _write_reentry   (writes what is missing)
```

- **Named in `context`, written in `_begin`.** The engine builds the prompt in `flow_next`, before `flow_begin` merges
  main into the branch (#362). The paragraph (`feedback`) and the names (`reentry_files`) are pure functions of the
  run log, so `flow_next` can give them then; the files are written in `_begin` after the merge, so `changes.md` holds
  what the merge brought in. A session run gets the same context from `begin`.
- **Once per attempt.** `_write_reentry` writes only the files that are missing, each through a temporary file and a
  rename, under the step attempt's lock (`_one`). A `flow_begin` tried again finds the step open and calls it again
  (`workflows.idempotent-activities`): one that was cut off before it wrote them writes the rest; one that wrote them
  changes nothing. `changes.md` compares against the tree `_open_outputs` recorded for the attempt (`INSERT OR IGNORE`:
  the first begin's), never a fresh snapshot, so a file filled in late, even after the agent worked, still describes
  the work as the attempt began. A file that cannot be written (`OSError`: a full disk, a folder that cannot be made)
  is left unwritten and the step begins as usual: its inputs are prepared and its `before` actions run. Looking for
  the files is inside the same guard, so a folder the step may not look in (`PermissionError`) never fails the begin.
- **Time.** `_write_reentry` takes no snapshot of its own: it reads the tree `_open_outputs` already recorded. It adds
  two `git diff` reads (`outputs.changes`) to `flow_begin`, whose `STATE` timeout is 2 minutes
  (`engine/engine/workflows/flow.py`), each capped at `REENTRY_GIT_TIMEOUT` (30 s, `outputs.changes(..., timeout=)`):
  seconds on a design-sized tree, beside the catch-up fetch and merge it already holds. A git that fails or hangs
  (`OSError`, `subprocess.SubprocessError`, `TimeoutExpired` among them) makes `changes.md` say "could not be told"; it
  never fails the step (workflows lens).
- **Replay.** Nothing in the workflow changes: the files are effects of the `flow_begin` activity, and the prompt
  string is the `flow_next` activity's result, as today (`workflows.effects-in-activities`).
- **The catch-up condition is unchanged in meaning.** `_begin` merges main when `sent_back(...)` holds: something sent
  the step back, which is exactly when today's `reentry(...)` returned text.

### Incremental review lives in `review-design`

The engine knows nothing of lenses. The skill gets two additions (text below, used as written):

- **Keep the findings.** In a flow it saves `review-findings.md` in its kept-files folder on every run: per lens, ran at
  attempt N or carried forward from attempt M, and each finding applied or not with why. `previous.md` names that
  folder on the next round.
- **Review what changed.** On re-entry it reads the three files. Full review when the person's words contain
  "full review", when there are no earlier findings or the last review did not end ok, when `changes.md` could not
  tell, or when the design file's changed lines are more than half of its lines now. Otherwise it re-runs a lens that
  is newly applicable, had a finding not applied, whose domain the patch or the words touch, or whose ground moved (a
  path the design names, a `CLAUDE.md` or a rules file changed outside the design folder); when unsure, it runs it,
  giving the lens its
  earlier findings, the diff command and the words; every other lens is carried forward. The coherence pass always
  runs.

The person asks for a full pass by writing "full review" in the answer's note ("What to change" on the Desk,
`--note` on the CLI): the words reach the prompt and `feedback.md` verbatim, as CodeRabbit's command does. No engine
field, Desk control or run-store column is needed.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Re-entry context | Three fixed files for every agent step that ran before, no setting | Agent SDK: results passed to a fresh session; a file nobody reads costs one prompt line |
| Where the files live | A `reentry/` folder in the step attempt's inputs folder | The place for what a step is given, outside the repo, so never committed or reviewed; a folder of their own so no template or source called `changes` can overwrite one (architect lens) |
| When they are written | `_begin`, after the catch-up merge; named earlier by a pure function | `changes.md` must include what the merge brought in; the engine names them in `flow_next` before the merge |
| `changes.md` content | Paths, kinds, line counts and the `git diff` command | Just-in-time: the agent reads a patch only for the paths it needs |
| The base of `changes.md` | The last attempt's `head` commit, else its `after` snapshot | A commit on the branch is never pruned; a snapshot tree can be, after `git gc` while a run waits |
| What `changes.md` compares it with | The tree `_open_outputs` recorded for the new attempt, not a second snapshot | Saves a `git add -A` inside `flow_begin`'s 2 minutes, and a file filled in late never lists the agent's own work |
| Today's `reentry` text | Stays in the prompt word for word, built by `feedback`, which also writes it to `feedback.md` | One owner (`feedback`) of why a step runs again; moving the person's words out of the prompt would break every consumer skill that reads the paragraph (architect lens) |
| Where the rendering lives | In `flow.py` beside `context` | About 60 lines; `feedback` needs the flow's plan and run log as `reentry` did; a new module is not worth a fifth file (the architect lens's `sources.py`/`reentry.py` suggestion is recorded, not applied) |
| Incremental review | In `review-design`, not the engine | CodeRabbit, Devin and Bugbot do it in the reviewer; no store or workflow change |
| Forcing a full pass | The words "full review" in the person's note | Works through the existing note; no engine, Desk or store change |
| `review-code` | Gets the files; stays a full gate | The merge bar reads its block; a carried-forward form is a change of its own (follow-up) |

### Code examples

```python
# plugins/factory/sfactory/flow.py  (replaces `reentry`; placed after `context`)
REENTRY_FILES = ("feedback.md", "previous.md", "changes.md")  # what an agent step that runs again is given
REASONS_SHOWN = 5  # what sent a step back since its last attempt, at most this many lines
FILES_SHOWN = 20  # repo paths previous.md and changes.md list by name
REENTRY_GIT_TIMEOUT = 30  # seconds for changes.md's git reads: flow_begin has 2 minutes, a hung git must not use them


def reentry_files(run: runlog.Run, entry: dict[str, Any], attempt: int) -> list[Path]:
    """The files a step that ended before in this run is given (`REENTRY_FILES`, in the `reentry/` folder of the
    inputs folder of `attempt`: a folder of their own, so no template or source input of the same name overwrites one);
    [] the first time. Pure, so flow_next names them before the step begins; `_write_reentry` writes them."""
    if not any(r.ended and r.step == entry["id"] for r in run.steps):
        return []
    folder = inputs_folder(run.id, entry["id"], attempt) / "reentry"
    return [folder / name for name in REENTRY_FILES]


def _reasons(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> list[str]:
    """What sent the step back since its last attempt, one line each: a person who asked for changes (with their words),
    a step that failed or was rejected (with its note). [] the first time, or when nothing did."""
    rows = [r for r in run.steps if r.ended]
    mine = [i for i, r in enumerate(rows) if r.step == entry["id"]]
    if not mine:
        return []
    names = {e["id"]: e["name"] for e in plan(project, run.process)}
    notes = {o["seq"]: str(o.get("note") or "").strip() for o in runlog.outputs(run.id)}
    why = []
    for r in rows[mine[-1]:]:
        name, said = names.get(r.step, r.step), notes.get(r.seq, "")
        if r.result == "changes" and said:
            why.append(f"- {name}: the person asked for changes, in these words: {said}")
        elif r.result == "changes":
            why.append(f"- {name}: the person asked for changes. Read what they asked for in the task's and the pull "
                       "request's comments (`factory task show`, `gh pr view --comments`) and in the design's Open "
                       "Questions, then do that.")
        elif r.result in ("failed", "rejected"):
            why.append(f"- {name} {r.result}" + (f": {said[:700]}" if said else "") + ".")
    return why[:REASONS_SHOWN]


def sent_back(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> bool:
    """The step runs again because something sent it back: what the catch-up merge before it (#362) is for."""
    return bool(_reasons(project, run, entry))


def feedback(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> str:
    """The paragraph a step that runs again is told first, in its prompt and in feedback.md: why it runs again, what
    the factory did before it, and the check every step that runs again owes. A stage whose work is done on paper
    (every item ticked) would otherwise report done and send the run round again. "" the first time. Pure: reads the
    run log only."""
    mine = [r for r in run.steps if r.ended and r.step == entry["id"]]
    if not mine:
        return ""
    why = _reasons(project, run, entry)
    cut = (["- Your last attempt was interrupted (the machine slept): carry on from what it left."]
           if mine[-1].result == "interrupted" else [])
    merged = ("\nThe factory merges origin/" + project.cfg.default_branch + " into the branch before this step. "
              "Resolve any conflict it leaves (`git status`) and do not merge or commit it yourself: the factory commits."
              if why and run.executor == "engine" else "")
    lines = cut + why or ["- Nothing sent it back: the run came round to it again."]
    return "This step runs again. What sent it back:\n" + "\n".join(lines) + merged + (
        "\nThe work may be done on paper (a ticked checklist): check it against this, and run the project's gate "
        "(`factory verify`), before you report it done.")


def _previous_text(run: runlog.Run, last: runlog.StepRow, record: dict[str, Any]) -> str:
    """previous.md: the step's last attempt as the run log has it."""
    kept = ", ".join(k["name"] for k in record.get("kept") or []) or "none"
    files = [f["path"] for f in record.get("files") or []]
    changed = ", ".join(files[:FILES_SHOWN]) + (" …" if len(files) > FILES_SHOWN else "") if files else "nothing"
    commit = f" (commit {record['commit_sha'][:10]})" if record.get("commit_sha") else ""
    return "\n".join([
        "# Your last attempt", "",
        f"- Attempt {last.attempt} ended {last.result}.",
        f"- Its kept files, in {outputs.folder(run.id, last.step, last.attempt)}: {kept}.",
        f"- It changed in the repo{commit}: {changed}.",
        f"- It said: {record.get('summary') or 'nothing'}",
    ]) + "\n"


def _changes_text(project: sdlc.Project, root: Path, base: str, now: str) -> str:
    """changes.md: each path that differs between the work as the step's last attempt left it (`base`) and the work
    as this attempt began (`now`, the tree `_open_outputs` recorded), with the command that shows one path's patch:
    the agent reads a diff only where it needs one. Git gets `REENTRY_GIT_TIMEOUT` per read: a hung git is "could not
    be told", never a step that fails."""
    title = "# What changed since your last attempt\n\n"
    files = None
    if base and now:
        try:
            files = outputs.changes(root, base, now, outputs.sort_rules(project.cfg), timeout=REENTRY_GIT_TIMEOUT)
        except (OSError, subprocess.SubprocessError):  # a pruned base, no repo, a hung git: unknown, never a failure
            files = None
    if files is None:
        return title + "It could not be told: read the work as it is.\n"
    if not files:
        return title + "Nothing in the work changed.\n"
    lines = [f"{len(files)} path(s) changed. The patch of one: `git diff {base} -- <path>` (a path added since and "
             "not committed shows no patch there: read the file itself).", ""]
    lines += [f"- {f['path']}: {f['change']}" + (f" (+{f['added']} -{f['removed']})" if f["added"] is not None else "")
              for f in files[:FILES_SHOWN]]
    if len(files) > FILES_SHOWN:
        lines.append(f"- … and {len(files) - FILES_SHOWN} more: `git diff --stat {base}` lists them all.")
    return title + "\n".join(lines) + "\n"


def _write_reentry(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any], row: runlog.StepRow) -> None:
    """Write the files `reentry_files` names that are missing: once per attempt, so a begin tried again changes
    nothing and one cut off before it wrote them writes the rest. Called after `_open_outputs`, which recorded the tree
    this attempt begins from (after the catch-up merge), so changes.md holds what the merge brought in and never the
    attempt's own work. Each file is written whole (a temporary file, then a rename). A file that cannot be written
    (`OSError`, a folder it may not look in among them) is left unwritten: the step begins as usual."""
    try:
        missing = [p for p in reentry_files(run, entry, row.attempt) if not p.exists()]
        if not missing:
            return
        last = [r for r in run.steps if r.ended and r.step == entry["id"]][-1]
        records = {o["seq"]: o for o in runlog.outputs(run.id)}
        record = records.get(last.seq, {})
        texts: dict[str, Callable[[], str]] = {
            "feedback.md": lambda: feedback(project, run, entry) + "\n",
            "previous.md": lambda: _previous_text(run, last, record),
            "changes.md": lambda: _changes_text(project, Path(run.root),
                                                record.get("head") or record.get("after") or "",
                                                records.get(row.seq, {}).get("base") or ""),
        }
        missing[0].parent.mkdir(parents=True, exist_ok=True)
        for path in missing:
            part = path.with_name(path.name + ".part")
            part.write_text(texts[path.name]())
            part.replace(path)
    except OSError:  # a full disk, a folder it cannot make or look in: the files are not written, the step begins
        pass
```

`Callable` and `subprocess` are already imported in `flow.py`; no import is added.

```python
# plugins/factory/sfactory/flow.py  (context: the `reentry` call replaced; the rest unchanged)
def context(project: sdlc.Project, entry: dict[str, Any], run: runlog.Run, attempt: int) -> str:
    """What an agent is told besides its skill and task, the same in a session and the engine: its inputs, why it
    runs again and the files that say what it left and what changed since, where to keep files, and the ones it must
    make."""
    out = outputs.folder(run.id, entry["id"], attempt)
    lines = []
    if entry.get("inputs"):
        values = input_values(project, run, entry, attempt)
        lines.append("Your inputs:")
        for name, item in entry["inputs"].items():
            what = _ABOUT[sdlc.input_kind(item)](item)
            lines.append(f"- {name}: {values[name]}{what}")
    if again := feedback(project, run, entry):
        lines.append(again)
        lines.append(f"Read also, in {reentry_files(run, entry, attempt)[0].parent}: previous.md (your last attempt "
                     "and what it left) and changes.md (what changed in the work since, with the command that shows the "
                     "patch); feedback.md holds this paragraph. A file missing there could not be written.")
    lines.append(f"Save any file worth keeping (for a later step, or for the person who decides) in {out}; repo "
                 "changes stay in the repo, where the factory commits them after this step.")
    if entry.get("makes"):
        lines.append("This step must save there: " + ", ".join(entry["makes"]) + ".")
    return "\n".join(lines)
```

```python
# plugins/factory/sfactory/flow.py  (_begin: the catch-up condition and the two writes)
def _begin(project: sdlc.Project, run_id: str, step: str, model: str, own_session: bool) -> dict[str, Any]:
    run = _reload(run_id)
    entry = _expect(project, run, step, ("agent",))
    if (open_row := run.open_step) is not None:
        _write_reentry(project, run, entry, open_row)  # a begin cut off before it wrote them
        return {"step": step, "ok": True, "already": True, "hooks": [], "attempt": open_row.attempt,
                "out": str(outputs.folder(run.id, step, open_row.attempt)),
                "context": context(project, entry, run, open_row.attempt)}
    used = entry["model"] if entry["runs"] == "subagent" or own_session else model
    behind = ""
    if run.executor == "engine" and sent_back(project, run, entry):  # sent back: it works on the branch as it is now
        try:
            outputs.catch_up(Path(run.root), project.cfg.default_branch)
        except OSError as e:
            behind = str(e)
    row = runlog.begin(run_id, step, used)
    _open_outputs(run, row)  # after the merge: what it brought in is not this step's change
    _write_reentry(project, run, entry, row)  # from the tree _open_outputs recorded, after the merge
    given, problem = prepare_inputs(project, run, entry, row.attempt)
    problem = behind or problem
    ok, results = (False, []) if problem else _actions(run, row.seq, row.attempt, step, "before", entry["before"],
                                                       given)
    found: dict[str, Any] = {}
    if not ok:
        problem = problem or _why(results)
        _, found = _close_outputs(project, run, row, entry, False, problem)
        runlog.end(run_id, "failed")
    return {"step": step, "ok": ok, "model": used, "attempt": row.attempt, "hooks": results,
            "out": str(outputs.folder(run.id, step, row.attempt)), "context": context(project, entry, run, row.attempt),
            **({"outputs": found} if found else {}), **({"problem": problem} if problem else {})}
```

`answer`'s docstring says the note is kept "for the one that runs again (`feedback`)" instead of "(`reentry`)".
`reentry` is deleted, its body now `feedback`'s; nothing else calls it (grep: `flow.py` only; the engine reaches the
text only through `context`, and the Desk and engine strings "the step that runs again reads your words" stay true).

The `review-design` additions, used as written. After section 2 ("Choose the lenses"):

```markdown
## 2b. When this step runs again: review what changed

Your prompt has the paragraph "This step runs again" and names the folder that holds `feedback.md` (that paragraph),
`previous.md` and `changes.md`: read all three first. When `changes.md` names fewer paths than its count line says,
list them all with the `git diff --stat` command it gives.
Review in full (sections 3 to 5 as written) when any of these holds, and say which:

- `previous.md` lists no `review-findings.md` among its kept files, or says the last attempt did not end ok: there is
  nothing whole to carry forward;
- the person's words in `feedback.md` contain "full review" (in any case) or, when they gave no words, what they wrote
  where the paragraph points (the task's and the pull request's comments) does: they asked for a full pass;
- `changes.md` says the change could not be told;
- `changes.md` shows the design file with more changed lines (added plus removed) than half of its lines now.

Otherwise review incrementally, as a reviewer of a new push does:

1. Read the earlier `review-findings.md` (in the folder `previous.md` names) and the design's patch: the `git diff`
   command `changes.md` gives, for the design folder. That command compares with the work as it is now, so once you
   apply findings it includes your own edits so far.
2. Choose the lenses with `factory lenses --design FILE --json`, as in section 2. Run a lens again when it was not in
   the earlier findings, when it had a finding that was not applied, or when the patch or the person's words touch
   what it judges (its skill's description says what that is); when unsure, run it. Run it again too when the ground
   it judged against moved: `changes.md` lists a path outside the design folder that the design names, a `CLAUDE.md`,
   or a file of the project's rules or SDLC folder (a catch-up merge can bring these in). When the person gave no
   words, read what they asked where the paragraph points (the task's and the pull request's comments) and judge from
   that. Carry every other lens forward: its earlier findings stand as they are.
3. Before the first lens, say which lenses run and which are carried forward, each with why.
4. Run each chosen lens as in section 3, adding to its prompt:

   > This is a re-review. Since the last review the design changed as `<the git diff command>` shows, and the person
   > said: <their words, or "nothing">. Your earlier findings: <the lens's findings from review-findings.md>. For each
   > earlier finding say whether the design still resolves it. Then review what changed and what the person asked;
   > report a finding on an untouched part only when the change breaks it.

5. Do the coherence pass (section 4) in full. Sync `REVIEW.md` and the mockup (section 5) only when the design changed
   in this round, by the design step or by findings you applied.

When `changes.md` says nothing in the work changed and `feedback.md` holds neither the person's words nor a pointer to
their comments (the run simply came round to this step), no lens runs: every lens is carried forward, and a finding
that was not applied is carried forward as it is, not run again. Do the coherence pass and say so.

## Keep the findings

In a flow (your prompt names a folder for files worth keeping), save `review-findings.md` there on every run, full or
incremental, so the next round can carry it forward. Attempt N is the number your prompt's folder name ends with.
Write it last, after `REVIEW.md` is synced, so a review cut off midway leaves none and the next one is full. A lens
carried forward keeps its findings copied under its heading, so the latest file always holds every lens.

    # Review findings

    Attempt <N>: <full | incremental>, because <the reason>. Design at <short head>.

    ## <lens>: ran at attempt <N> | carried forward from attempt <M, where it last ran>

    - [<severity>] <place>: <finding>. Applied | Not applied: <why>.

    (or: No findings.)

Outside a flow there is no next round: write no findings file.
```

And in `review-design`: the "Review only" paragraph adds "and, in a flow, `review-findings.md` in the folder your
prompt names for kept files"; section 6 ("Finish") reports the mode first: "Full or incremental, and why; the lenses
run and carried forward."

`design-task` changes one sentence. It used to read "This step runs again" alone as "returned with changes" and
reset a reviewed design to drafting; the paragraph now also reaches a step that came round with nothing sending it
back, or whose last attempt was interrupted. Step 5 now resets only when the paragraph says "the person asked for
changes" or that a step "failed" or was "rejected", and says that "Nothing sent it back" or "interrupted" alone is no
such return. `implement-feature` (quotes "This step runs again. What sent it back: ...", then checks and runs the gate)
and `draft-task` ("the prompt says what the person asked you to change") reset nothing, so they are not changed; all
three stay true because the paragraph stays in the prompt word for word (B2 holds them to it).

`docs/factory-sdlc.md`, after "the step that runs again is told those words", points at the owners instead of
restating them (one owner per fact): "Every agent step that runs again also gets the re-entry files
(`flow.REENTRY_FILES`, named in its prompt: that paragraph, its last attempt, and what changed in the work since;
`flow.reentry_files` owns them). The design review (`factory:review-design`) uses them to re-check
only what changed and carry the other lenses forward; the words "full review" in the note ask it for a full pass."

## Constraints & Verification

- Names: `feedback.md`, `previous.md`, `changes.md` (`flow.REENTRY_FILES`), `review-findings.md`; functions
  `reentry_files`, `_write_reentry`, `feedback`, `_reasons`, `sent_back`, `_previous_text`, `_changes_text`; the folder
  `reentry/`. `reentry` is deleted, with no alias; its paragraph is `feedback`'s, word for word.
- Generic: `flow.py` names no step, skill, lens or project path; every agent step of every flow gets the files.
  `tests/test_no_consumer_names.py` stays green.
- Errors: git cannot tell what changed (no base, a pruned base, no repo, a git that errors or takes more than 30 s):
  `changes.md` says so and the step runs as usual, never fails for it. A file that cannot be written (`OSError`): it
  is left unwritten and the step begins as usual. No outputs record for the last attempt: `previous.md` says "none" and "nothing". A begin
  cut off mid-write: the `.part` file is never read, and the next begin writes the file whole.
- Not to do: no engine, Temporal workflow, Desk, API or CLI change; no change to `runlog.py` or `stores.py` (the run
  store stays v5); no pasted patch in a prompt or file; no `rerun` key or `kept` result (that is #366).
- `review-code` is not changed here; it gets the three files like every agent step.
- Gate: `factory verify` (`factory verify --list` shows what it runs).

## Testing Approach

Through the real layers, nothing faked (`testing.real-subject`), no paid call (`testing.no-live-calls`): in the session
executor the test does what the conversation does for an agent step (writes the files, then `flow.end`); on the engine
executor it calls `flow.begin` and `flow.end` as the `flow_begin` and `flow_end` activities do, with a real worktree, a
real origin and the real catch-up merge. Two tests patch one thing each, recorded in the build: the hang case of
A4 sets `flow.REENTRY_GIT_TIMEOUT` to 1 s with a real hanging `git` on PATH, and the unreadable-folder case of A3
patches `Path.exists` for `reentry/` paths, because Python 3.15 does not raise there on a real mode-000 folder. The
A4 "no record" case deletes the attempt's outputs row with SQL in the test, since `runlog.py` has no delete and may not
change. The one thing no test proves is what a model does with the files; the
measure covers that.

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| A1 | The first attempt gets none | `tests/test_reentry.py` | integration (temp run log and git repo, session executor) | `began["context"]` has no "This step runs again" and the inputs folder has no `reentry/` folder |
| A2 | Sent back with words | `tests/test_reentry.py` | integration | Test flow design → review (an agent that edits the design) → approve (`changes` → design): after `answer(..., "changes", note="Name the table orders")`, design attempt 2's context holds "This step runs again. What sent it back:" with the words verbatim and names the folder `inputs_folder(run, "design", 2) / "reentry"`; the paragraph equals, exactly, the text the test builds from its own inputs (step name, note, executor: today's `reentry` wording, a declared contract), and `feedback.md` there is that paragraph; the review's edit adds exactly one line, and `changes.md` says `(+1 -0)` for the design file; `previous.md` names attempt 1, its output folder, the path it changed and its commit; `changes.md` names the design file with the review's line counts, and running its `git diff` command in the repo prints the line the review added |
| A3 | Written once per attempt | `tests/test_reentry.py` | integration | `begin` again on the open attempt leaves the three files byte for byte; with `changes.md` deleted, `begin` again writes it and leaves the other two as they were; with a stale `changes.md.part` (garbage) left and `changes.md` missing, `begin` again writes `changes.md` whole, without the garbage; no `.part` file is left; with the agent's work in the tree and `changes.md` deleted, `begin` again writes the same `changes.md` (the recorded tree, not the work now); with a file where the `reentry/` folder goes, `begin` is ok and its `before` action runs; with a `reentry/` folder the step may not look in (`PermissionError` from `exists`), `begin` is ok, its `before` action runs, the prompt says a missing file could not be written and no re-entry file is written |
| A4 | Nothing changed, unknown, or no record | `tests/test_reentry.py` | integration | A round where nothing touched the tree: `changes.md` says "Nothing in the work changed."; with the last attempt's `head` and `after` blanked (`runlog.output_end`), or `head` set to an id git does not have, it says "could not be told" and the step begins ok; with no outputs record for the last attempt, `previous.md` says "none" and "nothing"; with 21 paths changed by the last attempt, `previous.md` lists 20 and "…"; with `head` empty, `changes.md`'s command uses the `after` snapshot and prints the patch; with 21 paths changed since, `changes.md` keeps the count line "21 path(s)", lists 20, then "…", and says an uncommitted new path shows no patch; a git whose `diff` hangs past the timeout gives "could not be told" and the step begins ok, and so does one whose `diff --numstat` (the second read) alone hangs |
| A5 | A failed step's note; an interrupted attempt | `tests/test_reentry.py` | integration | The `FEATURE` flow of `tests/test_flow.py`: verify fails, build attempt 2's paragraph equals the text the test builds (the failed step, its note, the "done on paper" line), and so does `feedback.md`. A step ended `interrupted`: its next attempt's paragraph says the last attempt was interrupted, and an engine run does not merge main before it (`sent_back` is false) |
| A6 | Engine: the prompt `flow_next` builds, then the catch-up merge | `tests/test_reentry.py` | integration (engine executor, worktree and origin of `tests/test_catch_up.py`) | Main moves a file while the run waits; the test builds the prompt as `flow_next` does (`flow.advance`, then `flow.context` with its `attempt`) before `flow.begin`, and the folder that prompt names is the one where `begin` wrote the three files; design attempt 2's `changes.md` lists the file main moved (written after the merge); the paragraph equals the expected text with the merge note; a session-executor run's has none |
| A7 | Came round with nothing sending it back | `tests/test_reentry.py` | integration | A test flow whose human step's `approved` exit (`exits`) goes back to the agent step: its next attempt's paragraph has "Nothing sent it back: the run came round to it again.", `sent_back` is false, and on the engine main is not merged before it. If the flow schema refuses such a flow, the line is unreachable: delete it from `feedback` and this case with it |
| B1 | The design review through a changes answer | `tests/test_reentry.py` | integration (session executor, the shipped `factory:review-design` block) | Test flow design → review (`factory:review-design`) → approve: review attempt 1 keeps `review-findings.md`; after `changes` with "please do a full review", review attempt 2's context names its `reentry/` folder, which holds the three files; its `previous.md` names `review-findings.md` and attempt 1's folder; its `feedback.md` holds "full review" verbatim; its `changes.md` names the design file design attempt 2 edited; the shipped skill names those files and "full review". It proves the wiring and the skill's text, not what a model chooses (item 10 measures that) |
| B2 | The skills and the prompt agree | `tests/test_reentry.py` | unit | `review-design` names `feedback.md`, `previous.md`, `changes.md`, `review-findings.md`, "full review", "carried forward from attempt", "did not end ok" and "Write it last" (the safe defaults), and the review fixes: "full review" also where the paragraph points when no words were given, no lens only when the run simply came round (findings not applied carried forward as they are), `REVIEW.md` synced when the design step or applied findings changed the design, and the patch command including the review's own edits; the phrase each re-entry reader quotes ("This step runs again. What sent it back:" in `implement-feature`, "This step runs again" in `design-task`) is in the context A2 built; `design-task` quotes "the person asked for changes", "failed", "rejected" (reset) and "Nothing sent it back", "interrupted" (no reset), and the paragraph of a sent-back step has a reset phrase while a came-round or interrupted one has none |
| B3 | Skillcheck | `tests/test_reentry.py` | unit | `skillcheck.cli.check_root(ROOT, scope="project")` returns no finding in `review-design/SKILL.md` |

Existing tests that must stay green unchanged: `tests/test_catch_up.py` (the catch-up condition through `sent_back`),
`tests/test_flow.py`, `tests/test_inputs.py`, `tests/test_outputs.py`, `engine/tests/test_flow_engine.py`.

Fixtures to reuse: `make_project`, `Base`, `FEATURE`, `SHOP` and `git` of `tests/test_flow.py`; the `SentBack` setup of
`tests/test_catch_up.py` (worktree, origin, engine executor); `tests/isolation.py`.

## Implementation Checklist

**Phase A: the re-entry files**

1. [x] Measure before: run `factory sdlc show feature-delivery --spend --since 60d --json`, take from `runs` the two most recent
   runs with an `approve` answer `changes`, and write down per round the tokens and cost of `design`, `review` and
   `report`, for the pull request's description ("Spend before"), with the run ids.

   Spend before (`factory sdlc show feature-delivery --spend --since 60d --json`, field `runs`; read 2026-12-18).
   Only one design loop with a `changes` answer exists, not two (none other in 365 days): run
   `feature-delivery-20261217-124347-e7d0` (#346, engine), four rounds, three `changes` answers. Tokens are the usage
   store's totals; cost in USD at API prices.

   | Step | Round 1 | Round 2 | Round 3 | Round 4 | Total |
   |---|---|---|---|---|---|
   | design | 8.02M · $3.93 | 3.85M · $1.93 | 3.19M · $1.70 | 3.22M · $1.44 | 18.27M · $8.99 |
   | review | 7.68M · $5.01 | 9.09M · $6.31 | 9.60M · $5.86 | 18.69M · $10.00 | 45.07M · $27.18 |
   | report | 0.55M · $0.46 | 0.68M · $0.48 | 0.34M · $0.35 | 1.03M · $0.45 | 2.61M · $1.75 |

   The review is 72% ($27.18 of $37.92) of what design, review and report cost, and does not shrink after round 1.
2. [x] Create `tests/test_reentry.py` with A1-A7 and see each fail for its stated cause.
3. [x] Add `REENTRY_FILES`, `reentry_files`, `_reasons`, `sent_back`, `feedback`, `_previous_text`, `_changes_text` and
   `_write_reentry` to `plugins/factory/sfactory/flow.py`; in `context` put `feedback`'s paragraph where `reentry`'s
   was and name the files; write them in `_begin` (both paths) and make its catch-up condition `sent_back`; delete
   `reentry`; update `answer`'s docstring.
4. [x] Pass A1-A7 in `tests/test_reentry.py`, the end-to-end tests of the files, and the existing flow tests.

**Phase B: the review re-checks incrementally**

5. [x] Add B1-B3 to `tests/test_reentry.py` and see B2 and B3's new assertions fail (B3, and B2's quoted-phrase
   test, guard text that was already true, so they passed first: they catch a bad later edit).
6. [x] Add "When this step runs again: review what changed" and "Keep the findings" to
   `plugins/factory/skills/review-design/SKILL.md`, and the two one-line changes ("Review only", "Finish").
7. [x] Pass B1-B3 in `tests/test_reentry.py` and `factory skillcheck . --strict`.

**Phase C: docs and the measure**

8. [x] Document the re-entry files and "full review" in `docs/factory-sdlc.md`.
9. [x] Run the project's gate (`factory verify`) and fix what it reports.
10. After the merge, once two design loops with a `changes` answer have run on it, add their per-step spend (same
    command, same fields) and each review's mode line from `review-findings.md` to the pull request as "Spend after";
    check each mode line against the rule (a note with "full review", no earlier findings or a rewrite must say
    "full"), and say on #366 any mismatch and whether any round could have kept a whole step.

## Acceptance Criteria

- [x] `plugins/factory/sfactory/flow.py`: every agent step that ended before in the run gets `feedback.md`,
  `previous.md` and `changes.md` in the `reentry/` folder of its inputs folder, named in its prompt; the first attempt
  gets none (A1, A2).
- [x] The prompt keeps today's paragraph word for word, and `feedback.md` is the same text: the person's note
  verbatim, a failed step's note, an interrupted last attempt, the engine's merge note and the "done on paper" check;
  `flow.reentry` no longer exists (A2, A5, A6; `grep -n "def reentry" plugins/factory/sfactory/flow.py` finds
  nothing).
- [x] `changes.md` lists paths with the `git diff` command and no patch text, includes what the catch-up merge brought
  in, and says "could not be told" instead of failing (A2, A4, A6).
- [x] The files are written once per attempt, a begin tried again changes nothing, and the prompt `flow_next` builds
  names the folder `begin` writes (A3, A6).
- [x] A step that comes round with nothing sending it back is told so, and main is not merged before it (A5, A7).
- [x] `plugins/factory/skills/review-design/SKILL.md` says to keep `review-findings.md` and to re-check incrementally,
  with a full pass on "full review", no earlier findings, an unknown change or a rewrite: B1 proves the run hands it
  the files and the words, B2 the skill's text; whether the model follows the rule is checked by item 10, which
  compares each round's mode line with the rule.
- [x] `implement-feature` and `draft-task` are unchanged and the phrases they quote are in the prompt; `design-task`
  resets a reviewed design only when the paragraph names a reason, not when the run came round or was interrupted;
  skillcheck passes (B2, B3).
- [x] No file under `engine/`, and neither `runlog.py` nor `stores.py`, is changed (`git diff --stat $(git merge-base HEAD origin/main) -- engine plugins/factory/sfactory/runlog.py
  plugins/factory/sfactory/stores.py` is empty: against the fork point, since main moves on while the branch waits).
- [ ] The pull request quotes "Spend before" (item 1), and "Spend after" is added once two loops have run on it (item 10).

## Open Questions

- [ ] The rewrite threshold (more than half of the design file's lines changed means a full review). Recommended: half,
  as Devin reviews the whole PR when a change is large; tune it from the measured rounds.
- [ ] One phrase for a full pass, "full review", matched in any case. Recommended: only that phrase, CodeRabbit's, so
  the skill never guesses at a person's intent; the docs name it. A Desk hint beside "What to change" would need a Desk
  change and waits for #366.
- [ ] "Spend after" can only be measured once the change is on the default branch (runs follow the merged flows and
  skills). Recommended: record it on the merged pull request and on #366 (item 10), not block the merge on it.
- [ ] `review-code` incremental in the merge loop's gate. Recommended: a follow-up task, after the design loop's measure,
  because the gate's block is what the merge bar reads and a carried-forward lens needs its own form there.
- [x] Does anything need the engine? Decided: no. The engine already builds the prompt through `flow.context` in
  `flow_next` and begins the step through `flow.begin` in `flow_begin`; the files are named in the first and written in
  the second.
- [x] Split the work? Decided: no, four files in three phases, each with its own end-to-end test.
