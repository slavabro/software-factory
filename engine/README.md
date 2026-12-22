# factory-engine

The factory's own always-on program: projects' flows as Temporal workflows on the factory's own Temporal server, by
hand, on schedules and on events.
Design: [docs/designs/engine.md](../docs/designs/engine.md). Uses `runtime/` (factory-runtime) and the factory's
standard-library runner (`plugins/factory/sfactory`), so it runs from the factory checkout:

```sh
factory engine install --repo ~/Dev/my-app     # Docker project, this build's worker, schedules
factory engine status                                # schedules, recent flow runs, whether the desk is up
factory engine desk --open                           # sign this browser in to the Factory Desk
factory engine flow run --repo ~/Dev/my-app --process upgrade
factory engine resume --repo ~/Dev/my-app --flow upgrade   # after its first run by hand: its schedule runs
factory engine spend off                             # the spend switch: no new agent session starts
factory engine repo add ~/Dev/OtherRepo              # needs a .factory.toml on its default branch; reconciles
factory engine upgrade                               # deploy a new build; retire drained ones (one at a time)
```

Each build is a frozen copy of the committed code under `~/.local/share/software-factory/engine/builds/<build>` with
its own virtualenv and worker service (`sfactory/engine.py`). The Factory Desk is one more service,
`com.software-factory.engine.desk`, always on the current build (log `~/.local/state/software-factory/desk.log`):
`install` and `upgrade` (re)start it, `start` and `stop` include it. Whatever the engine or the desk starts runs that
build's code: they set `FACTORY_CODE`, which `plugins/factory/launch`, the one way factory code starts from a shell,
obeys. For development, a virtualenv with
`pip install -r engine/requirements.lock -e runtime -e engine` runs the tests.

| Module | Holds |
|--------|-------|
| `engine/models.py` | every workflow, activity and message input and output |
| `engine/workflows/flow.py` | `FlowWorkflow`: one run of a flow, a thin loop over the run log's state machine (sfactory/flow.py) |
| `engine/workflows/events.py` | `EventPoll`: GitHub's events, read every two minutes while some flow listens for one |
| `engine/activities/` | the flow steps (`flows.py`), and prepare, agent session, report and clean (`repo.py`, `agent.py`) |
| `engine/handover.py` | starts the actions a flow step hands over (`hands_over`), once each, through `actions.py` |
| `engine/process.py` | process groups, pidfile with start time, the worktree lock, keep-awake, sleep detection |
| `engine/awake.py` | the worker holds the machine awake while any work (not upkeep) executes |
| `engine/support/` | [support](../docs/factory-sdlc.md#support) composed from `factory_runtime.support`: the signal kinds and operations (`catalog.py`), adapters, sweep, the flows' script steps and `factory engine support`; `workflows/support.py` takes each signal in |
| `engine/steps.py` | prepare in a child process, so a cancel can stop the repo's setup |
| `engine/infra/` | the Docker Compose project: Temporal server, Postgres, UI, one-shot setup |
| `engine/schedules.py` | Temporal Schedules reconciled from each repo's flows (`schedule:` triggers) |
| `engine/worker.py` | the worker (task queue `factory`, Worker Versioning, Build ID from the code) |
| `engine/ops.py` | the reads (`snapshot`) and actions the CLI and the desk share; changes go to `state/actions.jsonl`; the desk's deploy (`start_deploy`, logs in `state/deploys/`) |
| `engine/cli.py` | `flow run\|answer\|untrust`, `inbox`, `emit`, `pause`, `resume`, `reconcile`, `status`, `spend`, `support`, `repo`, `build-id`, `set-current`, `drained`: parsing and output only |
| `engine/desk/` | the Factory Desk ([design](../docs/designs/desk.md)), `python -m engine.desk`: `server.py` (Host, token, Origin and form-token checks, CSP, the Temporal loop, the changes), `pages.py` (HTML in the shared status words, forms and confirm pages), `flows_pages.py` (the Flows page and one flow given to projects), `design_page.py` (`/design`: each design-system component with sample data), `preview.py` (`/design` alone with no engine, for `[look] serve`), `assets.py` (the stylesheet and script both serve), `repos.py` (factory pin, CI and factory PRs, `gh` cached) |
| `engine/settings.py` | `~/.config/software-factory/engine.toml` |

Tests (`cd engine && python -m unittest discover -s tests -t .`): flows, schedules and versioning on a real local
server, activities against a real git repo and real processes (downloaded
by the SDK on first use). Type check: `cd engine && python -m mypy engine`.
