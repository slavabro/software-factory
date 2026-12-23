# #519: Upgrade and efficiency runs can't file their tasks from the agent sandbox

**Design:** approved

## Description

The upgrade and efficiency skills tell their agent to run `factory task new` (and `factory task exists`). The agent's
sandbox cannot open the task store, so the call fails with `sqlite3.OperationalError` and the tasks the run meant to
file are lost. #518 fixed this for the review gate: the agent keeps `left.md`, and a script step outside the sandbox
files it with `create_once`. This does the same for these two flows: the agent keeps `tasks.md`, and a new script step
`file-tasks` (the block `factory:task-file`) files each task once. If filing fails the step fails and says where the file is kept.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/tasks/steps.py` | Modify | `file_tasks` step: parse the kept `tasks.md`, file each task once; register `file-tasks` in `STEPS`; module docstring line |
| 2 | `plugins/factory/sdlc/blocks/task-file.toml` | Create | The script block running `factory task step file-tasks` |
| 3 | `plugins/factory/sdlc/processes/upgrade.json` | Modify | `upgrade` makes `tasks.md`; a `file-tasks` step right after it |
| 4 | `plugins/factory/sdlc/processes/efficiency.json` | Modify | `efficiency` makes `tasks.md`; a `file-tasks` step after it |
| 5 | `plugins/factory/skills/upgrade/SKILL.md` | Modify | Risky and opportunity rows: keep in `tasks.md`; drop `factory task exists` |
| 6 | `plugins/factory/skills/upgrade/references/playbook.md` | Modify | "Tasks and PRs": the `tasks.md` format replaces `factory task new` |
| 7 | `plugins/factory/skills/efficiency/SKILL.md` | Modify | Section 5 "File": keep tasks in `tasks.md` instead of `factory task new` / `exists` |
| 8 | `docs/factory-sdlc.md` | Modify | One sentence beside the gate's: agent steps keep tasks, `file-tasks` files them |
| 9 | `tests/test_backlog.py` | Modify | Step tests and a shape test over every flow whose agent step names a task file |

## Scope

```toml
files = [
  "plugins/factory/sfactory/tasks/steps.py",
  "plugins/factory/sdlc/blocks/task-file.toml",
  "plugins/factory/sdlc/processes/upgrade.json",
  "plugins/factory/sdlc/processes/efficiency.json",
  "plugins/factory/skills/upgrade/SKILL.md",
  "plugins/factory/skills/upgrade/references/playbook.md",
  "plugins/factory/skills/efficiency/SKILL.md",
  "docs/factory-sdlc.md",
  "tests/test_backlog.py",
]
```

## Technical Design

Root cause: an agent step's box cannot write the task store, and two skills still file from inside it. The class is
"an agent step that wants a task made". #518 settled the route (keep a file, a script step files it); this adds the
generic step for many tasks, and nothing is special to upgrade or efficiency.

Data flow: agent step keeps `tasks.md` -> `file-tasks` (script, outside the box; input `tasks` = that file) ->
`create_once` per section -> tracker + projection; the step's result lists the tasks it made.

`tasks.md` format (the one owner is the `file_tasks` docstring; skills point at it): one `## <title>` heading per task,
the body under it, an optional first body line `Priority: <value>`. With nothing to file the file holds the line
`Nothing to file.` (a kept file is never empty, as for `left.md`).

Flow order: in `upgrade`, `file-tasks` goes straight after `upgrade` and before `moved`, because `moved` ends the run
when nothing changed, and a run with only risky tasks changes no code. In `efficiency` it is the second step.

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Step | One new `file-tasks` step beside `file_left` | `file_left` files one task and names it in a PR; here there are many and no PR. Same `create_once`, no new mechanism |
| Once | Marker `filed:<run id>:<slug of title>` | `create_once` finds a task by marker, so a retry files nothing twice |
| Across runs | Skip a section whose title matches an open task's (case-insensitive) | Replaces the agent's `factory task exists`, which opens the same store and fails in the box too |
| Failure | `StepError("... could not be filed (<why>); it is kept in <path>")` | Same words as `file_left`; the run stops there |
| Priority | Optional `Priority:` line, passed to the draft as written | Efficiency filed at priority 2; the tracker validates the value |
| Prior art | #518 `file_left`; GitHub Actions job outputs: the sandboxed part emits, a trusted part acts | Same split |

```python
# plugins/factory/sfactory/tasks/steps.py  (new function, after file_left; re-export in STEPS)
def file_tasks(env: Mapping[str, str], cwd: Path) -> str:
    """The tasks an agent step kept in its `tasks.md` (the step's input `tasks`), each filed once. The agent's box cannot
    write the task store, so it keeps them and this step, outside the box, files them. The file holds one `## <title>`
    section per task (the body under it; a first body line `Priority: <value>` sets the priority), or the line `Nothing
    to file.`. A task whose title an open task already has is skipped, and a run again files nothing twice (the marker).
    Filing that fails fails the step, which says where the file is kept."""
    run, _, _, tracker = context(env, cwd)
    path = env.get("FACTORY_IN_TASKS", "")
    found = Path(path).read_text() if path and Path(path).is_file() else ""
    sections = [s for s in re.split(r"^## +", found, flags=re.M)[1:] if s.strip()]
    if not sections:
        return "nothing to file"
    open_titles = {t.title.strip().lower() for t in tracker.tasks() if t.status not in ("done", "dropped")}
    made: list[Task] = []
    try:
        for section in sections:
            title, _, body = section.partition("\n")
            title, body = title.strip(), body.strip()
            priority = ""
            if m := re.match(r"Priority:\s*(\S+)\s*\n?", body, flags=re.I):
                priority, body = m.group(1), body[m.end():].strip()
            slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
            draft = Draft(title=title, body=body, priority=priority, marker=f"filed:{run.id}:{slug}")
            if title.lower() in open_titles and not any(t.marker == draft.marker for t in tracker.tasks()):
                continue  # an earlier run filed it, and it is still open
            made.append(create_once(run, tracker, draft, env))
    except TrackerError as e:
        raise StepError(f"the tasks could not be filed ({e}); they are kept in {path}") from None
    return "; ".join(f"{t.key} {t.title}" for t in made) or "nothing new to file"
```

`STEPS` gains `"file-tasks": file_tasks`. `record` writes the step's one result file, so called per task the last write
wins and only the last `task.created` event would be delivered. The build therefore makes the events of every task and
writes one result (`record` takes a list of tasks, or `file_tasks` writes the result itself with all events); test 1
asserts one `task.created` event per task.

```toml
# plugins/factory/sdlc/blocks/task-file.toml
kind = "script"
name = "File the tasks"
does = "Files the tasks an agent step kept in its tasks.md, outside the agent's box that cannot write the task store; each once, a task already open under its title is skipped. A filing that fails fails the step and names the file."
run = ["factory task step file-tasks"]
runs_in = ["session", "engine"]
checkout = false
```

```json
// plugins/factory/sdlc/processes/upgrade.json: the `upgrade` step's makes, and a step after it
{"id": "upgrade", "block": "factory:upgrade", "stage": "Upgrade", "makes": ["pr.md", "tasks.md"]},
{"id": "file-tasks", "block": "factory:task-file", "description": "File the tasks the upgrade kept: risky moves and opportunities",
 "inputs": {"tasks": {"from": "upgrade", "file": "tasks.md"}}}
```

```json
// plugins/factory/sdlc/processes/efficiency.json: steps
{"id": "efficiency", "block": "factory:efficiency", "stage": "Review", "makes": ["tasks.md"]},
{"id": "file-tasks", "block": "factory:task-file", "description": "File the tasks the review kept",
 "inputs": {"tasks": {"from": "efficiency", "file": "tasks.md"}}}
```

Skill text (same sentence in the three places, pointing at the format): "Do not run `factory task new` or `factory task
exists`: your box cannot write the task store. Keep each task as a `## <title>` section in `tasks.md` in the folder for
kept files (or the line `Nothing to file.`); the flow's `file-tasks` step files them, skipping any already open under that title."
Efficiency section 5 drops the "files in the repo: commit them" sentence (the tracker owns where tasks live).

## Principles

- principles.reuse: `create_once`, `record`, `Draft`, the `makes`/`inputs` file hand-off and a script block, all from #518; weighed a per-task call to `file_left` (it files one task and names a PR) and a flag on `factory task new` (the box still cannot open the store).
- principles.a-flow: Filing is a flow step run outside the box; the agent only writes a file.
- principles.generic: Any flow's agent step can `makes` a `tasks.md` and add the block; names no project or tracker (goes through `Tracker`).
- principles.root-cause: The class is "agent step files from its box"; the skills stop doing it and a test pins every flow that keeps a task file.
- principles.simple: One function, one block, two flow edits; no new setting or store.
- principles.prior-art: #518's gate route and CI job outputs; taken the split, left no new file format beyond headings.
- principles.scales: One section or fifty: a loop; a new flow adds a step, not code.
- principles.a-setting: No tunable value; priority is given by the agent, validated by the tracker.
- principles.one-owner: The format is owned by `file_tasks`' docstring; skills point at it. Titles are owned by the tracker (the duplicate check reads it).
- principles.one-pattern: No page.
- principles.decision-first: No page or report.

## Constraints & Verification

- Names: step `file-tasks`, function `file_tasks`, block `task-file`, kept file `tasks.md`, input `tasks`.
- Errors: tracker failure or unreadable store -> `StepError` naming the file (run stops); missing or empty file -> "nothing to file" (not an error: the skill always writes the file, and a flow with no kept file has nothing to file); a section with a blank title -> the tracker's own "a task needs a title" fails the step.
- Do not call `factory task new` or `exists` in any skill run by an agent step; do not add a mechanism to the engine or the sandbox.
- Do not close or move tasks here.

## Testing Approach

| # | Test | File | Kind | Description |
|---|------|------|------|-------------|
| 1 | each section is filed once, a rerun files nothing twice, priority applied | `tests/test_backlog.py` (Steps) | unit | Two sections, run the step twice, the tracker holds two tasks |
| 2 | a title already open is skipped | same | unit | An open task with the same title, nothing new made |
| 3 | `Nothing to file.` files nothing | same | unit | The tracker is unchanged |
| 4 | a tracker failure fails the step naming the file | same | unit | `mock.patch.object(memory.MemoryTracker, "create", side_effect=TrackerError)`, regex `kept in .*tasks.md` |
| 5 | each shipped flow whose agent step makes `tasks.md` files it | same | shape | Over `sdlc.load` plans: the `file-tasks` step follows, inputs `tasks` from that step's `tasks.md`; at least `upgrade` and `efficiency` |

Reuse the `Steps` fixtures (`self.tracker`, `runlog.start`, `gate_left`-style helper to write the kept file and set
`FACTORY_IN_TASKS`).

## Implementation Checklist

1. Add `file_tasks` and its `STEPS` entry and docstring line to `plugins/factory/sfactory/tasks/steps.py`.
2. Create `plugins/factory/sdlc/blocks/task-file.toml`.
3. Edit `plugins/factory/sdlc/processes/upgrade.json`.
4. Edit `plugins/factory/sdlc/processes/efficiency.json`.
5. Edit `plugins/factory/skills/upgrade/SKILL.md`.
6. Edit `plugins/factory/skills/upgrade/references/playbook.md`.
7. Edit `plugins/factory/skills/efficiency/SKILL.md`.
8. Edit `docs/factory-sdlc.md`.
9. Add the tests to `tests/test_backlog.py`.
10. Run `python3 -m unittest tests.test_backlog tests.test_skillcheck` and `PYTHONPATH=plugins/factory python3 -m sfactory sdlc check`, and fix what they report.

## Acceptance Criteria

- [x] `steps.STEPS["file-tasks"]` files each `## ` section of the kept `tasks.md` once (test 1).
- [x] Both `upgrade` and `efficiency` flows have a `file-tasks` step fed from their agent step's `tasks.md` (test 5).
- [x] A filing failure fails the step and names the file (test 4).
- [x] No skill run by an agent step tells the agent to run `factory task new` or `factory task exists`.

## Open Questions

- [x] `record` overwrites the result file per task. Decided: one result with every event (see Technical Design).
- [ ] Should a task kept by upgrade be allowed a `Kind:` line too? Recommended: no, until a case needs it; the tracker's default kind applies.
- [ ] (build) This repo's own `.factory/processes/upgrade.json` shadows the shipped starter, and has no `file-tasks`
  step (nor an `open-pr`: `factory sdlc check` already warns about it). The build may not edit `.factory/`. Recommended:
  re-copy the starter into it in a follow-up (`factory sdlc new upgrade --from upgrade`), so this repo's own upgrade runs
  file their tasks too; until then they keep `tasks.md` with nobody to file it.
- [x] (build) The shipped `sdlc/processes/*.json` are starters (`sdlc.starters`), not loaded flows, so test 5 reads the
  starters' steps and also checks every flow this repo runs. Decided: both.
- [x] (build) The tracker's priorities are `P0`..`P3`, so the efficiency skill asks for `Priority: P2` (it filed at
  priority 2 before). Decided.
- [x] (build) `file_tasks` opens the tracker only when the file has a section, so a flow with nothing kept needs no
  tracker. Decided.
