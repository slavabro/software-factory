# #311: Move the Tasks settings page onto the generic settings-change action

**Design:** awaiting review

## What is wrong

A face changes state itself, against CLAUDE.md rule 9: the Tasks settings page opens its pull request by calling
`publish_change` directly (`engine/engine/backlog.py:330`).

The task assumes a generic `settings.change` action exists. **It does not.** The reporting design (#308) only deferred
it, to the task "Change a report template from the Desk or the API" (#317), which has not started. So this task builds
the action (engineering rules §2: the generic base before its first use).

## Where

Every direct caller of `publish_change` outside `sfactory/flow.py`:

| Caller | Change it makes |
|---|---|
| `engine/engine/backlog.py` `settings_save` | `tasks.toml` |
| `engine/engine/production.py` `policy_save` | delivery policy in `.factory.toml` |
| `engine/engine/ops.py` `override_template` | a copy of a document template |
| `plugins/factory/sfactory/sdlc.py` `template override --pr` | the same, from the CLI |
| `plugins/factory/sfactory/ci/control.py` `settings_publish` (from `ops.ci_settings_save`) | `[ci]` and the router workflow |

The task's outcome says "no face calls `publish_change` directly", so all of them move, not only tasks.

## The smallest fix

```
face: preview and check (as now) → engine/settings_change.py → actions.act("settings.change")
  → flow settings-change (one script step) → factory step settings-change
  → sfactory/settingskinds.py: the kind's change(tree) → flow.publish_change → PR
```

### One registry of kinds

```python
# plugins/factory/sfactory/settingskinds.py
Change = Callable[[Path], tuple[list[str], str, str]]  # (tree) -> (paths it may touch, title, body)


@dataclass(frozen=True)
class Kind:
    key: str     # "tasks", "ci", "deploy-policy", "template"
    prefix: str  # the branch prefix used today: "factory/tasks-settings", ...
    change: Callable[[Config, str, dict[str, str]], Change]  # (cfg, name, fields)


def publish(cfg: Config, kind: str, name: str, fields: dict[str, str], key: str) -> dict[str, str]: ...
```

- A kind takes **fields, never file content or a path**. It decides which files it touches, and `_open_pr` already
  refuses any other. So `factory engine act settings.change` cannot write an arbitrary file.
- `name` is used only by `template`, and must be one of the factory's template names.
- A kind reads the file from the tree off origin's default branch and applies the fields to that, not to a copy the
  face read earlier.
- An unknown kind, an unknown name, a bad field or "nothing to change" fails the step with the reason in words.
- Each `change` body is today's closure, moved. Commit titles and PR bodies stay as they are.

### The action, flow and block

- `catalog.toml`: `[actions."settings.change"]`, on `project`, flow `settings-change`; inputs `kind` (text, required),
  `name` (text), `values` (long: the fields as a JSON object).
- `sdlc/flows/settings-change.json`: `runs_in` engine and session, `"parallel": true` (a tasks change must not block
  a CI change), a manual trigger, one step `publish`.
- `sdlc/blocks/settings-change.toml`: a script, `checkout = false`, `run = ["factory step settings-change"]`.
- The step puts the PR into `$FACTORY_RESULT` as a link.
- **Safe to run twice** (workflows.idempotent-activities): the branch is `<prefix>-<run id>`, not a timestamp. An
  open PR for that branch is returned as it is. A branch already pushed with no PR gets only the PR.

### The service

```python
# engine/engine/settings_change.py
async def change(client: Client, settings: EngineSettings, project_id: str, kind: str, name: str,
                 fields: dict[str, str], who: str, person: bool) -> dict[str, str]:
    """Start settings.change, wait for it, and return {"url", "workflow"} from the step's link."""
```

- A failed run raises `ops.OpError` with the run's summary.
- A run still going after `LIGHT_RUN_WAIT` returns `url = ""`. The page then says the change was started, with no PR
  link.
- `settings_save`, `policy_save`, `override_template` and `ci_settings_save` keep their previews, checks and
  `log_action` rows. Only their publishing moves to `change`. They become async, and `api.py` calls them through
  `ctx.on_engine`.
- `template override --pr` runs `factory engine act settings.change`, as `tasks/cli.py` `_act` does for tasks.

### Tasks form logic moves down

The step runs `sfactory`, which cannot import `engine`. `render_settings`, `settings_from_form`, `_rows` and
`_toml_str` move from `engine/engine/backlog.py` to a new `plugins/factory/sfactory/tasks/form.py`. It takes
`(now, path, form)` and raises `SettingsError`. `backlog.py` turns that into `OpError`. The old names are deleted and
their tests move.

## Files

| # | File | Action |
|---|---|---|
| 1 | `plugins/factory/sfactory/tasks/form.py` | Create |
| 2 | `plugins/factory/sfactory/settingskinds.py` | Create |
| 3 | `plugins/factory/sfactory/flow.py` | Modify: `publish_change` takes `key` |
| 4 | `plugins/factory/sfactory/ci/control.py` | Modify: `settings_publish` becomes the `ci` kind's `change` |
| 5 | `plugins/factory/sfactory/cli.py` | Modify: `step settings-change` |
| 6 | `plugins/factory/sfactory/sdlc.py` | Modify: `template override --pr` |
| 7 | `plugins/factory/sdlc/catalog.toml` | Modify |
| 8 | `plugins/factory/sdlc/flows/settings-change.json` | Create |
| 9 | `plugins/factory/sdlc/blocks/settings-change.toml` | Create |
| 10 | `engine/engine/settings_change.py` | Create |
| 11 | `engine/engine/backlog.py`, `ops.py`, `production.py` | Modify |
| 12 | `engine/engine/api.py`, `engine/engine/desk/server.py`, `desk/backlog_pages.py` | Modify: call through the engine; a banner with no PR link |
| 13 | `tests/test_settings_kinds.py` | Create |
| 14 | `engine/tests/test_backlog_engine.py`, `test_production.py`, `test_ci_desk.py`, `test_actions.py` | Modify |
| 15 | `docs/factory-sdlc.md`, `docs/designs/backlog.md`, `docs/BACKLOG.md` | Modify where they describe these saves or the deferred flow |

## Build order

1. Write `tests/test_settings_kinds.py`, including the failing "no direct caller" test.
2. Move the form logic to `tasks/form.py` (1) and its tests.
3. Add `key` to `publish_change` (3), then the registry and the four kinds (2, 4).
4. Add the step, block, flow and action (5, 7, 8, 9).
5. Add the service (10) and move every caller onto it (6, 11, 12).
6. Update the engine tests and docs (14, 15).
7. Run `factory verify` and fix what it reports.

## How it is proved

| Claim | Test (tier) |
|---|---|
| No face publishes by itself | `tests/test_settings_kinds.py` (unit): only `flow.py` (defines it) and `settingskinds.py` name `publish_change` in `sfactory` and `engine`. It fails today. |
| Every kind keeps one contract | Same file, run over `KINDS`: touches only the paths it returns; refuses bad fields and no-op changes; has a title and body |
| Tasks output is unchanged | The existing form tests, moved, with the same expected values |
| A retry opens no second PR | Same file (integration, local bare remote and a fake `gh`): publish twice with one key |
| A save is a flow run | `engine/tests/test_actions.py` (integration): `settings.change` with kind `tasks` leaves a run in the run log with the PR link; a bad kind ends it `failed` with the reason |
| The pages still work | The existing Desk and API tests for the four saves, with the fake at `publish_change` |

Acceptance criteria:

- [x] Saving on the Tasks page (Desk or API) starts a `settings-change` run, and the PR changes only `tasks.toml`.
- [x] The CI settings, delivery policy and template override saves do the same, each touching only its own files.
- [x] No code outside `flow.py` and `settingskinds.py` calls `publish_change`.
- [x] `factory verify` passes.

## Open Questions

- [ ] #317 was meant to build the generic action, and it has not started. Build it here, or wait? Recommended: build it
  here, because this task cannot be done without it. #317 then only adds its template editing on top. Tell #317's
  owner, or make #317 the blocker if you would rather wait.
- [ ] Move all the callers, or tasks only? Recommended: all, because the task's outcome says no face calls
  `publish_change`, and each move is a closure that already exists. The size is then M, not S. Tasks only would leave
  the "no direct caller" test with a list of exceptions.
- [ ] `factory sdlc template override --pr` will need a running engine. Acceptable? Recommended: yes (rule 9); the
  command without `--pr` still writes the file locally.
- [ ] Flow edits and `add_flow` also open PRs from a face, through `_open_pr` (`sfactory/flow.py`), not
  `publish_change`. Include them? Recommended: no, file a follow-up task, because they are flow definitions, not
  settings, with their own preview and writer.
- [ ] (build) `LIGHT_RUN_WAIT` lived in `engine/desk/server.py`; the service needs it, and a service must not import
  the Desk. Recommended (done): move it to `engine/actions.py`, the owner of actions and light runs; the Desk reads
  it from there.
- [ ] (build) A few files outside the design's list had to change for what it asks: `engine/engine/factory.py`
  (exports `tasks_form` and `settingskinds`, the repo's pattern), `engine/engine/desk/ci_pages.py` and `desk/pages.py`
  (the "started, no PR link yet" banner for the CI and template saves, as the design asks of every page) and
  `tests/test_backlog.py` (it pins the catalog's actions and flows). Recommended: keep them.
- [ ] (build) To open only the PR for a branch already pushed (a retry), the commit now carries the PR's body under
  its title. This applies to every PR `_open_pr` makes (flow edits, `sdlc init` too). Recommended: keep it; the body
  in the commit is also the record of what the change was.
- [ ] (build) `production.py` imports `settings_change` inside `policy_save`, as `ops.py` does: at module level it
  made a cycle (ops → activities → production → settings_change → actions → ops). Recommended: keep it.
- [ ] (repair) The flow-editing follow-up is filed as #361. Until it lands, `tests/test_settings_kinds.py` names the
  callers of `flow.publish` and `flow.publish_init` as the only exceptions to "no face opens a PR itself".
- [ ] (repair) `git merge origin/main` cannot run inside the build's sandbox, which refuses to write `.factory.toml`.
  The one conflict, in `engine/engine/factory.py`, resolves to main's `os.environ[install.CODE_VAR] = str(PLUGIN)` line
  followed by this branch's `__all__` (with `settingskinds` and `tasks_form`). Recommended: the factory's commit step
  (outside the sandbox) runs the merge with that resolution; it also clears open-pr's `unknown key ci.suites`.
