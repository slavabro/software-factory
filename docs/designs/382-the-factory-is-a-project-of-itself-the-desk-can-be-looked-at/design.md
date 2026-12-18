# #382: The factory is a project of itself: the Desk can be looked at, every setting its flows need is set, and a gap is found before a run is spent

**Design:** reviewed

## Description

A flow failed on the factory's own repo because `factory look --check` (made a hard failure by #374) found no `[look] serve` in this repo's `.factory.toml`, after the Design step had spent 4.5 minutes of model time. Three gaps sit under it: the Desk cannot be served for a look (it listens on `engine.toml`'s port, reads this machine's real runs, tasks and costs, and wants a sign-in token), nothing holds the factory's own `.factory.toml` to what its shipped flows need, and a project with a UI and no way to serve it is found only after the agent has run.

This design adds a generic Desk look mode (`python -m engine.desk.look`: fixtures it owns, a throwaway state folder, no sign-in, GET only, refused without `FACTORY_LOOK=1` or off loopback), a route table for the Desk's pages (`Desk.ROUTES`, `Desk.CONFIRMS`) joined by key with a registry that gives every page a fixture, so a test fails when one has none, a contract test that loads this repo as a project and checks every shipped flow's `needed_settings`, a `factory look --ready` check wired into the Health check (full: starts the app) and into the Design step's `before` (static: no start), and sets `[look]` for real in this repo. This design declares no `## Looks` block: it is the task that makes looks possible here.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/engine/isolation.py` | Create | `isolation(root)`: the environment of an engine state folder of its own (standard library only), the one owner the engine's tests and the look mode both use |
| 2 | `engine/tests/__init__.py` | Modify | Takes its environment from `engine.isolation.isolation(STATE)`; the variables it sets are the same as today |
| 3 | `engine/engine/desk/server.py` | Modify | `Desk.page`'s `if` chain becomes a table `Desk.ROUTES` (path → method) and `Desk.confirm`'s becomes `Desk.CONFIRMS` (action → method); each branch's body moves unchanged into its method. `Desk.handle` and the token path are untouched |
| 4 | `engine/engine/desk/look.py` | Create | The look-mode entry: guards (`FACTORY_LOOK=1`, `$PORT`, loopback), the throwaway state folder and its environment (the shared `isolation` plus `HOME`, `CLAUDE_CONFIG_DIR`, `XDG_*`), SIGTERM handling, then serves. Imports only the standard library and `engine.isolation` at module level |
| 5 | `engine/engine/desk/fixtures.py` | Create | `PAGES` (every key of `Desk.ROUTES` with the URL(s) that show it), `NOT_PAGES`, `CONFIRMS` (every action of `Desk.CONFIRMS` with its sample URL), and `seed(root, host, port)` that makes the fixture world (a full repo and an empty one, runs ok and failed, tasks, fleet, spend, CI passing and unreadable), every time relative to the look's start |
| 6 | `engine/engine/desk/lookdesk.py` | Create | `LookDesk(Desk)`: no sign-in, GET only, no API, reads from fixtures (`live`, `on_engine`, GitHub) |
| 7 | `engine/tests/test_desk_look.py` | Create | Guards, isolation, no sign-in, no writes, every route and confirm action has a fixture and renders, no real data reachable, this repo's real `[look] serve` serves the Desk |
| 8 | `plugins/factory/sfactory/look/ready.py` | Create | `problems(cfg, start)`: does a project with a UI have a way to serve it, and does it start |
| 9 | `plugins/factory/sfactory/look/cli.py` | Modify | `factory look --ready [--start]` |
| 10 | `plugins/factory/sdlc/blocks/check-look.toml` | Create | The Health check's block: `factory look --ready --start` |
| 11 | `plugins/factory/sdlc/flows/doctor.json` | Modify | A `look` check step before `report` |
| 12 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | The Design step's `before` gains "the app can be looked at" (`factory look --ready`) |
| 13 | `.factory.toml` | Modify | Real `[look]` (serve, ready, widths, schemes); `chrome` in `[machine.dev] requires` |
| 14 | `tests/test_factory_project.py` | Create | Loads this repo as a project: every shipped flow's `needed_settings` are set, and `[look]` is set |
| 15 | `tests/test_look_ready.py` | Create | `ready.problems` cases and the `--ready` CLI |
| 16 | `tests/test_doctor.py` | Modify | The shipped doctor flow has the `look` check and reports its failure by name |
| 17 | `tests/test_sdlc.py` | Modify | The shipped `feature-delivery` Design step has the `factory look --ready` `before` hook |
| 18 | `docs/factory-toml.md` | Modify | `[look]`: how a project with a UI sets it up; the factory's own repo does; the Desk's look mode as the worked example |
| 19 | `docs/factory-sdlc.md` | Modify | The Health check list gains the look check; the Design step's `before` check |
| 20 | `engine/README.md` | Modify | The module table names `engine/isolation.py`, and the `engine/desk/` row names `look.py`, `lookdesk.py`, `fixtures.py` and the `Desk.ROUTES` table |
| 21 | `docs/designs/382-the-factory-is-a-project-of-itself-the-desk-can-be-looked-at/evidence/` | Create | The kept real look: two pages, desk and phone width, light and dark (images and `looks.md`) |

## Technical Design

### Shape

```
.factory.toml [look] serve = "python -m engine.desk.look"      (run in the checkout, in its own venv: `-e engine`)
        │  factory:look / factory look --ready --start   sets $PORT, FACTORY_LOOK=1
        ▼
engine.desk.look.main()  ── guard ──► isolation(root) | look_only(root)   (env set BEFORE engine imports)
        │                              fixtures.seed(root, host, port) → two repos (full, empty), runs, tasks, fleet, spend
        ▼
LookDesk(Desk)  handle(): host check → GET only → no /api/v1 → Desk.page → Desk.ROUTES[path]
        reads: live() = fixture snapshot, on_engine() = EngineDown, github = FixtureGitHub; everything else
               is the real `ops`/`runlog`/`backlog` code reading the throwaway state
```

The look mode runs the Desk's own page code over a world it owns, so a page that changes is looked at as it is: no second renderer. What is faked is only what lives outside the state folder: Temporal, `gh`, and the sign-in.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where fixtures come from | The real read code over a seeded throwaway state folder; only Temporal, `gh` and the token are replaced | The pages stay the production pages. A page that gets a new read gets it for free from the state it already reads |
| Isolation | The environment variables `engine/tests/__init__.py` already sets (`FACTORY_ENGINE_STATE`, `FACTORY_HOME`, `FACTORY_ENGINE_CONFIG_DIR`, `FACTORY_ENGINE_CONFIG`, `FACTORY_ENGINE_HOME`, `FACTORY_USER_CONFIG`; `FACTORY_CODE`, `FACTORY_RUNS_DB`, `FACTORY_TASKS_DB` unset), made by one function `isolation(root)` in a new engine-level module `engine/engine/isolation.py` (standard library only, so it is importable before any engine module reads the environment) | One owner of "a state folder of its own": `engine/tests/__init__.py` and `look.py` both import it, so the two cannot drift; it sits at the engine's level, not in a Desk entry, because the engine's tests are not the Desk's |
| What only the look mode adds | `look.main` adds, on top of `isolation(root)`: `HOME`, `CLAUDE_CONFIG_DIR` (the agent transcripts `sfactory/usage.py` reads for the costs page, which ignore `HOME`), `XDG_CONFIG_HOME`, `XDG_CACHE_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME`, all into the throwaway root | Not in the shared `isolation`: the engine's tests find their provisioned Temporal test-server binaries and records under the real `~` (`runtime/factory_runtime/testing/binaries.py`, `servers.py`), so moving their `HOME` would break them |
| Temporal fails closed | `seed` writes `server_host = "127.0.0.1"` and `server_port = 9` (the discard port: refused) into the throwaway `engine.toml`, besides `LookDesk` overriding `live` and `on_engine` | The overrides keep Temporal out today; a later read that reaches `_client` directly then gets a refused connection, never this machine's real engine |
| Stopping | `main` turns SIGTERM into a clean shutdown (`server.shutdown()` from a handler thread), so the `finally` removes the throwaway root | `factory look` and the Health check stop the app with `runner.stop_group` (SIGTERM); without the handler every look would leave a `factory-desk-look-*` folder behind |
| Sign-in | None, only in `LookDesk`; `Desk.handle` is untouched | The token path stays one code path in production. The look mode cannot be reached by accident: it is a different entry that refuses to start without `FACTORY_LOOK=1` and off loopback |
| Writes | `LookDesk` answers 405 to anything but GET, and 404 to `/api/v1` | Forms render (so the page is looked at whole) but nothing can change state, even the throwaway one |
| One place for a page's fixture | `fixtures.PAGES`: route key → the sample URL(s) that show it; `fixtures.NOT_PAGES`: route keys that are no page, with why; `fixtures.CONFIRMS`: confirm action → its sample URL | Adding a page means one line here; the test below fails until it is there |
| How a missing fixture is found | `Desk.page` dispatches through a table, `Desk.ROUTES: dict[str, str]` (path → the name of the `Desk` method that serves it; `/ci`, `/ci/project`, `/ci/pipeline` → `ci_page`; `/backlog`, `/backlog/settings`, `/backlog/new` → `backlog_page`), and `Desk.confirm` through `Desk.CONFIRMS` (action → method). The test requires `set(PAGES) \| set(NOT_PAGES) == set(Desk.ROUTES)` and `set(fixtures.CONFIRMS) == set(Desk.CONFIRMS)`, naming each key in one and not the other; then GETs every sample URL on a `LookDesk` | Rule 1: no stopgap. Reading the `ast` of an `if` chain misses `path == pages.INBOX` (not a string literal), `startswith("/backlog")` (three pages) and `/confirm`'s actions. The table is the real shape: it is about 200 lines of `server.py` moved, each branch's body unchanged, and the join by key is exact |
| Real data cannot be reached | The throwaway state folder is the only state the process can name; `HOME`, `CLAUDE_CONFIG_DIR` and `XDG_*` are pointed into it too; the test points the subprocess's starting environment at a temporary "host" folder holding canaries and proves no page shows one | A claim ("reads nothing of this machine") is a test, not a promise |
| Is UI detected for the Health check | `practices.applicability` says the `frontend` practice applies (its own markers: the one owner of "this project has a UI") | No second detector. A UI the markers cannot see (this repo's server-rendered Desk) sets `[look] serve` itself, which the check then proves starts |
| Design-step check before the agent | Yes: a static `factory look --ready` as a `before` hook of the Design step; the full start stays in the Health check | A start costs seconds and a port; the static check is free and catches the case that cost this task's author a run. The Health check proves the rest |
| `needs` on the `factory:look` block | Not added | A project with no UI still ships feature-delivery; `needs` would block attaching it. The UI case is the readiness check's, the factory's own is `tests/test_factory_project.py`'s |

### Code Examples

```python
# engine/engine/desk/look.py
"""`python -m engine.desk.look`: serve the Factory Desk for a look (a headless browser, `factory look`), from fixtures it owns.

    FACTORY_LOOK=1 PORT=8765 python -m engine.desk.look

Never real data: the process runs on a throwaway state folder it makes and removes, the engine's Temporal and GitHub are
fixtures, there is no sign-in, and it only answers GET. It refuses to start unless `FACTORY_LOOK=1`, `$PORT` is a port
and the address is loopback. Only the standard library and `engine.isolation` (itself standard library only) are
imported here: the environment must be set before any other `engine` module reads it."""

from __future__ import annotations

import ipaddress
import os
import shutil
import signal
import sys
import tempfile
import threading
from pathlib import Path

from engine.isolation import UNSET, isolation

HOST = "127.0.0.1"


class Refused(Exception):
    """Why the look mode will not start, in words."""


def look_only(root: Path) -> dict[str, str]:
    """What only the look mode moves, on top of `isolation`: the home folder and every place a read can find this
    machine's data without it (the agent transcripts the costs page reads honour CLAUDE_CONFIG_DIR, not HOME)."""
    home = root / "home"
    return {"HOME": str(home), "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_STATE_HOME": str(home / ".local" / "state"), "XDG_DATA_HOME": str(home / ".local" / "share")}


def guard(env: dict[str, str], host: str = HOST) -> int:
    """The port to serve on, or Refused naming what is missing. Order: the switch, the port, the address."""
    if env.get("FACTORY_LOOK") != "1":
        raise Refused("FACTORY_LOOK=1 is not set: this serves fixtures for a look, never for use (the `[look] serve` command sets it)")
    raw = env.get("PORT", "")
    if not raw:
        raise Refused("$PORT is not set: give the port to serve on (the `[look] serve` command sets it)")
    if not raw.isdigit() or not 0 < int(raw) < 65536:
        raise Refused(f"$PORT is {raw!r}, not a port: give a whole number from 1 to 65535")
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == "localhost"
    if not loopback:
        raise Refused(f"{host} is not a loopback address: the look mode is served on this machine only")
    return int(raw)


def main(env: dict[str, str] | None = None, host: str = HOST) -> int:
    env = dict(os.environ if env is None else env)
    try:
        port = guard(env, host)
    except Refused as e:
        print(f"factory desk look: not serving: {e}", file=sys.stderr)
        return 2
    root = Path(tempfile.mkdtemp(prefix="factory-desk-look-"))
    try:
        for name in UNSET:
            os.environ.pop(name, None)
        os.environ.update(isolation(root) | look_only(root))
        (root / "home").mkdir()
        from engine.desk import fixtures, lookdesk  # after the environment: these import engine.factory

        fixtures.seed(root, host, port)
        desk = lookdesk.LookDesk()
        try:
            server = lookdesk.make_server(desk, port, host)
        except OSError as e:
            print(f"factory desk look: can't listen on {host}:{port}: {e.strerror}", file=sys.stderr)
            return 1
        # `factory look` stops the app with SIGTERM (runner.stop_group): shut down cleanly so the folder is removed
        signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
        print(f"factory desk look: serving fixtures on {host}:{port}", file=sys.stderr)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            desk.close()
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
```

```python
# engine/engine/isolation.py
"""An engine state folder of its own: the run log, the tasks projection, worktrees, outputs, engine.toml, the builds and
the user's factory.toml, never the ones the installed engine and the user read. Standard library only: it is applied
before any other engine module reads the environment (engine/tests/__init__.py, engine/desk/look.py)."""

from __future__ import annotations

from pathlib import Path

UNSET = ("FACTORY_CODE", "FACTORY_RUNS_DB", "FACTORY_TASKS_DB")  # pins and overrides that name the user's files


def isolation(root: Path) -> dict[str, str]:
    """The variables to set; also remove every name in UNSET. The layout is the one engine/tests/__init__.py uses today."""
    return {
        "FACTORY_ENGINE_STATE": str(root),
        "FACTORY_HOME": str(root / "cache"),
        "FACTORY_ENGINE_CONFIG_DIR": str(root / "config"),
        "FACTORY_ENGINE_CONFIG": str(root / "config" / "engine.toml"),
        "FACTORY_ENGINE_HOME": str(root / "share"),
        "FACTORY_USER_CONFIG": str(root / "config" / "factory.toml"),
    }
```

```python
# engine/engine/desk/server.py: the dispatch (the shape; every branch body moves unchanged into its method)
class Desk:
    # path -> the method that serves it; fixtures.PAGES and fixtures.NOT_PAGES join this by key (test_desk_look)
    ROUTES: dict[str, str] = {
        "/desk.js": "script", "/desk.css": "style", "/": "overview", pages.INBOX: "inbox_page",
        "/projects": "projects_page", "/flows": "flows_page", "/flows/one": "flows_page", "/report": "report_page",
        "/decide": "decide_page", "/templates": "templates_page", "/template": "templates_page", "/setup": "setup_page",
        "/add-step": "add_step_page", "/skill": "skill_page", "/run": "run_page", "/flow": "flow_page",
        "/production": "production_page", "/production/project": "production_page", "/fleet": "fleet_page",
        "/costs": "costs_page", "/ci": "ci_page", "/ci/project": "ci_page", "/ci/pipeline": "ci_page",
        "/backlog": "backlog_page", "/backlog/settings": "backlog_page", "/backlog/new": "backlog_page",
        "/runs": "runs_page", "/engine": "engine_page", "/deploy": "deploy_page", "/confirm": "confirm",
        "/log": "log_page", "/kept": "kept", "/changed": "changed",
    }
    # the confirm page's action -> the method that draws it; fixtures.CONFIRMS joins this by key
    CONFIRMS: dict[str, str] = {"spend-on": "confirm_spend_on", "flow-run": "confirm_flow_run", ...}  # every action

    def page(self, path: str, args: dict[str, str], settings: EngineSettings, form: str) -> Response:
        name = self.ROUTES.get(path)
        if name is None:
            return Response(404, pages.message_page(settings, "Not found", "The desk has no such page."))
        return getattr(self, name)(path, args, settings, form)
```

(Each route method takes `(path, args, settings, form)`, the signature `ci_page` and `backlog_page` already have; the method names above are the build's to choose where one already exists (`log`, `kept`, `changed`, `confirm`, `inbox` keep theirs, wrapped where their signature differs). A path the chain answered with `startswith("/backlog")` other than the three keys answered 404 inside `backlog_page` already; it now answers 404 from the table, the same.)

```python
# engine/engine/desk/lookdesk.py
"""The Desk as `engine.desk.look` serves it: the same pages, over fixtures, with nothing to sign in to and nothing to change."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from engine import ops
from engine.desk import pages, repos
from engine.desk.server import (API_ROOT, Desk, EngineDown, Request, Response, make_server, refused, served_hosts)
from engine.readings import Reading
from engine.settings import EngineSettings

__all__ = ["LookDesk", "make_server"]

FORM = "look"  # the form token every page carries: its forms are drawn, and a POST is refused below


class FixtureGitHub(repos.GitHub):
    """Each fixture repo's GitHub state, by the repo's folder name (fixtures.GITHUB): CI passing, failing or unreadable,
    and its open factory PRs; `gh` is never run."""

    def repo(self, root: Path) -> repos.RepoGitHub:
        from engine.desk import fixtures

        return fixtures.github(root)

    def repos(self, roots: list[Path]) -> dict[str, repos.RepoGitHub]:
        return {str(r): self.repo(r) for r in roots}


class LookDesk(Desk):
    def __init__(self) -> None:
        super().__init__(github=None, background=False)
        self.github = FixtureGitHub(self.readings, background=False)

    def live(self, settings: EngineSettings) -> pages.Live:
        """What Temporal would say: one repo (the fixture's), its flows, no engine builds."""
        from engine.desk import fixtures

        return pages.Live(fixtures.snapshot(settings))

    def on_engine(self, settings, op, timeout=0, what="change"):  # type: ignore[no-untyped-def, override]
        raise EngineDown("the look mode has no Temporal server")

    def handle(self, req: Request) -> Response:
        settings = self.load_settings()
        if served_hosts(settings, req.port).get(req.host or "") is None:
            return refused(403, "Factory Desk (look): this host name is not served here.\n")
        if req.method != "GET":
            return Response(405, "", "text/plain; charset=utf-8", {"Allow": "GET"})
        parts = urlsplit(req.target)
        if parts.path == API_ROOT or parts.path.startswith(API_ROOT + "/"):
            return refused(404, "Factory Desk (look): there is no API here.\n")
        args = {k: v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        return self.page(parts.path, args, settings, FORM)
```

```python
# engine/engine/desk/fixtures.py
"""What the Desk's look mode shows: every page with the URL that shows it, and the world those pages read.

A page is added to `Desk.ROUTES` (a confirm page to `Desk.CONFIRMS`) together with a line here:
`engine/tests/test_desk_look.py` fails until it is. The world is made on the throwaway state folder, with the real
writers (`runlog`, the tasks store)."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from engine import ops, settings as settings_mod
from engine.factory import runlog  # sfactory through engine.factory, as every Desk module reaches it

PROJECT = "local/shop"  # the fixture repo with everything: runs (one failed), tasks (one with a long title), a PR
EMPTY = "local/empty"  # a second fixture repo with nothing in it: every page's empty state
NOW = time.time()      # every seeded time is relative to the moment the look starts, so ages read the same each look

# confirm action -> the URL that shows its page; joined with Desk.CONFIRMS by key
CONFIRMS: dict[str, str] = {
    "spend-on": "/confirm?action=spend-on",
    "flow-run": f"/confirm?action=flow-run&project={PROJECT}&process=qa",
    # ... one line for every action of Desk.CONFIRMS (flow-stop, flow-resume, remove-repo, template-override,
    # sdlc-init, draft-publish, flow-change, ci-settings, ci-use, act and the rest), with the ids seed makes
}

# key of Desk.ROUTES -> the URL(s) (path and query) that show it with the world below; each is looked at and tested.
PAGES: dict[str, tuple[str, ...]] = {
    "/": ("/",),
    "/inbox": ("/inbox",),
    "/projects": ("/projects",),
    "/flows": ("/flows",),
    "/flows/one": ("/flows/one?id=qa&home=",),
    # a page with an empty or unreadable state has a second URL for it (EMPTY's CI is unreadable: it reads as missing)
    "/run": (f"/run?project={PROJECT}&process=qa&id=run-fixture-1",),
    "/production": ("/production",),
    "/production/project": (f"/production/project?project={PROJECT}",),
    "/flow": (f"/flow?project={PROJECT}&process=qa", f"/flow?project={EMPTY}&process=qa"),
    "/fleet": ("/fleet",),
    "/costs": ("/costs",),
    "/ci": ("/ci",),
    "/ci/project": (f"/ci/project?project={PROJECT}", f"/ci/project?project={EMPTY}"),
    "/runs": ("/runs",),
    "/engine": ("/engine",),
    "/backlog": ("/backlog", f"/backlog?project={PROJECT}", f"/backlog?project={EMPTY}"),
    "/backlog/settings": (f"/backlog/settings?project={PROJECT}",),
    "/backlog/new": (f"/backlog/new?project={PROJECT}",),
    "/templates": (f"/templates?project={PROJECT}",),
    "/setup": (f"/setup?project={PROJECT}",),
    "/ci/pipeline": (f"/ci/pipeline?project={PROJECT}&id=gate",),
    "/report": (f"/report?project={PROJECT}&subject=1",),
    "/decide": ("/decide?run=run-fixture-2&step=approve",),
    "/template": (f"/template?project={PROJECT}&name=design",),
    "/add-step": (f"/add-step?project={PROJECT}&process=qa&stage=build",),
    "/skill": (f"/skill?project={PROJECT}&process=qa&step=check",),
    "/deploy": ("/deploy?id=deploy-fixture-1",),
    "/confirm": tuple(CONFIRMS.values()),  # every confirm page, one per action
}

# keys of Desk.ROUTES that are not a page to look at, and why
NOT_PAGES: dict[str, str] = {
    "/desk.js": "the pages' script",
    "/desk.css": "the pages' styles",
    "/log": "a run's agent log, served as text",
    "/kept": "a file a step kept, served as it is (sandboxed)",
    "/changed": "a file a run changed, served as it is (sandboxed)",
}


def snapshot(settings: settings_mod.EngineSettings) -> ops.EngineSnapshot:
    """The engine as the pages draw it: the fixture repo read as `schedules.read_committed` reads any repo, no builds."""
    return ops.fixture_snapshot(settings)


def seed(root: Path, host: str, port: int) -> None:
    """Make the world under `root`: the two fixture repos (origin, `.factory.toml`, a `qa` flow), engine.toml naming them
    and the port, and the runs and tasks the pages above show. Every time is NOW minus an offset."""
    repo = root / "shop"
    origin = root / "shop-origin.git"
    for args, cwd in ((["init", "-q", "--bare", "-b", "main", str(origin)], root), (["init", "-q", "-b", "main", str(repo)], root)):
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)
    (repo / ".factory").mkdir(parents=True, exist_ok=True)
    (repo / ".factory.toml").write_text('[verify]\ncommands = ["true"]\n')
    (root / "config").mkdir(parents=True, exist_ok=True)
    # server_port 9 (discard) refuses: a read that reaches Temporal past LookDesk's overrides fails closed
    (root / "config" / "engine.toml").write_text(f'repos = ["{repo}"]\nlisten = "{host}:{port}"\nunattended = false\n'
                                                 'machine = "look"\nserver_host = "127.0.0.1"\nserver_port = 9\n')
    run = runlog.start(PROJECT, str(repo), "qa", who="look", executor="engine")
    runlog.finish(run.id, "ok")
```

(`fixtures.seed` above is the skeleton of the happy case; the world covers the states the pages draw, because every later look of the Desk uses it: `PROJECT` with a passing CI, a finished and a failed run and a task with a long title; `EMPTY` with no runs or tasks and an unreadable CI. `fixtures.github(root)` gives each repo's `repos.RepoGitHub` (for `PROJECT`, `Reading(CI("passing", ...))` and one PR dated `NOW` minus two days; for `EMPTY`, a `Reading` with no value, which pages draw as missing, never as passing). The build agent extends it, run by run, until `test_every_fixture_url_renders` is green: the per-page seeding (tasks through the tasks store's writer, two machines through `registry`, a spend reading through the usage cache the costs page reads, an open run waiting at an `approve` step for the inbox and `/decide`, a report for `/report`, a CI pipeline for `/ci/pipeline`, a deploy under `state/deploys/` for `/deploy`, and what each confirm action previews) follows the pages' own reads and is the body of that work. The ids in `PAGES` and `CONFIRMS` (`run-fixture-1`, `run-fixture-2`, `deploy-fixture-1`) are replaced by the ids `seed` makes. `ops.fixture_snapshot` is not a new ops function: `snapshot` builds `ops.EngineSnapshot(settings, repos, schedules=(), builds=(), current_build=None, department_names=...)` in `fixtures.py` itself, with `repos` from the same reader `ops.snapshot` uses, so the import is `from engine import schedules` there; the example's call name is to be replaced when written.)

```python
# plugins/factory/sfactory/look/ready.py
"""Can a project with a UI be looked at? The check behind `factory look --ready` (the Health check, the Design step's `before`)."""

from __future__ import annotations

import tempfile
from pathlib import Path

from .. import config as config_mod
from .. import practices
from . import run

UI_PRACTICE = "frontend"  # the one owner of "this project has a UI": practices.applicability


def has_ui(cfg: config_mod.Config) -> bool:
    return any(p.name == UI_PRACTICE and ok for p, ok, _ in practices.applicability(cfg, practices.shipped()))


def problems(cfg: config_mod.Config, start: bool = False) -> list[str]:
    """What stops this project's app being looked at, each with the setting to add. [] when there is no UI and no `serve`,
    or when it can be served; `start` also starts it and waits for `ready`."""
    if not cfg.look.serve:
        if has_ui(cfg):
            return ["this project has a UI but `.factory.toml` has no `[look] serve`. Add under [look]: "
                    "serve = \"<command that serves the app on $PORT>\" and ready = \"/\" (docs/factory-toml.md#look)"]
        return []
    if not start:
        return []
    with tempfile.TemporaryDirectory() as folder:
        try:
            with run.serving(cfg, Path(folder) / "serve.log"):
                return []
        except run.NotLooked as e:
            return [f"`[look] serve` does not serve the app: {e}"]
```

```python
# plugins/factory/sfactory/look/cli.py   (the change: the argument, and the branch before the design is read)
    ap.add_argument("--ready", action="store_true", help="check the project can be looked at: a project with a UI has "
                                                         "[look] serve (with --start, the app starts and answers `ready`)")
    ap.add_argument("--start", action="store_true", help="with --ready: start the app and wait for it to answer")
    a = ap.parse_args(argv)
    if a.ready:
        found = ready.problems(cfg, a.start)
        for problem in found:
            print(f"factory look: {problem}", file=sys.stderr)
        if not found:
            print("factory look: no UI to look at" if not cfg.look.serve else "factory look: ready" if a.start
                  else "factory look: `[look] serve` is set (not started)")
        return 1 if found else 0
```

(with `from . import ready, run, spec` replacing the existing `from . import run, spec`; the `--browser` branch and the rest follow unchanged.)

```toml
# plugins/factory/sdlc/blocks/check-look.toml
kind = "script"
name = "Check the app can be looked at"
does = "Checks that a project with a UI says how its app is served for a look (`[look] serve`) and that the command starts it and gets an answer at `ready`, naming the setting to add. A project with no UI and no `serve` passes."
run = ["factory look --ready --start"]
runs_in = ["session", "engine"]
reads = ["look.serve", "look.ready", "look.start_seconds"]
```

```json
// plugins/factory/sdlc/flows/doctor.json: after the "flows" step
    {"id": "look", "block": "factory:check-look", "description": "The app can be served for a look", "on_fail": "continue"},
```

```json
// plugins/factory/sdlc/flows/feature-delivery.json: the Design step's "before"
      "before": [
        {
          "name": "the task is on the board",
          "run": "factory task design-path \"$FACTORY_SUBJECT\" > /dev/null"
        },
        {
          "name": "the app can be looked at",
          "run": "factory look --ready"
        }
      ],
```

```toml
# .factory.toml: after [worktree]; and `requires` in [machine.dev] becomes ["python3", "temporal", "chrome"]
[look]                     # docs/factory-toml.md#look: the Desk, from fixtures, on a state folder of its own (engine/engine/desk/look.py)
serve = "python -m engine.desk.look"
ready = "/"
start_seconds = 60
widths = [1280, 390]
schemes = ["light", "dark"]
```

```python
# tests/test_factory_project.py
"""The factory is a project of itself: this repo, loaded as any project is, has every setting each flow it ships needs
(a new block that needs one fails here until `.factory.toml` sets it), and says how its app is looked at."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import config, sdlc  # noqa: E402


class FactoryIsAProject(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = config.load(ROOT)
        cls.project = sdlc.load(cls.cfg)

    def test_every_shipped_flow_has_what_it_needs(self):
        missing = {}
        for flow_id in sorted(self.project.factory_flows):
            for need in sdlc.needed_settings(self.project, flow_id):
                got = config.fact(self.cfg, need)
                if got is None or not got[0]:
                    missing.setdefault(flow_id, []).append(f"{need} ({got[1] if got else 'no such setting'})")
        self.assertEqual({}, missing, "set these in the factory's own .factory.toml")

    def test_the_desk_says_how_it_is_looked_at(self):
        # that the command really serves the Desk is engine/tests/test_desk_look.py (it has the engine's venv)
        look = self.cfg.look
        self.assertTrue(look.serve and look.ready and look.widths and look.schemes, "set [look] in .factory.toml")


if __name__ == "__main__":
    unittest.main()
```

(`sdlc.Project.factory_flows` and `config.load` are the names the existing `tests/test_sdlc.py` uses; if `config.load`'s signature differs, copy how that file loads a repo.)

### Docs

`docs/factory-toml.md#look` gains a paragraph, "A project with a UI", after the example: say that the `serve` command runs with `$PORT` and `FACTORY_LOOK=1` set, so the app can serve fixtures and never real data (a state folder of its own, no sign-in, nothing writable, refused off loopback), that `factory look --ready` and the Health check tell a project that has a UI and no `serve`, and that this repo's `[look]` serves its Desk with `python -m engine.desk.look`. `docs/factory-sdlc.md` names the new check in the Health check list and the Design step's `before`. `engine/README.md` names `engine/isolation.py`, and its `engine/desk/` row names the three new modules and that a page is a `Desk.ROUTES` entry with a line in `fixtures.PAGES`.

## Constraints & Verification

- **Names:** `look.py`, `lookdesk.py`, `fixtures.py` in `engine/engine/desk/`; `ready.py` in `plugins/factory/sfactory/look/`; block id `factory:check-look`; flow step id `look`.
- **Import order:** `engine/desk/look.py` imports only the standard library and `engine.isolation` at module level; `fixtures` and `lookdesk` are imported inside `main` after `os.environ.update(isolation(root))`. A test starts the real entry in a subprocess and proves the state folder is the throwaway one.
- **Refusals and their exit codes:** no `FACTORY_LOOK=1` → exit 2, nothing started; `$PORT` unset, not a number or out of range → exit 2; a non-loopback host → exit 2 (the host is a parameter of `main` only so the test can prove this; the entry always uses `127.0.0.1`); port in use → exit 1, the throwaway folder removed.
- **Tests write only to temporary folders:** no test puts a canary in, or reads from, the developer's real `~`, run log or state folder; the box allows neither.
- **`LookDesk`:** GET only (405 otherwise), `/api/v1` is 404, the Host check stays, no cookie or token is read or made, `install.desk_token()` is never called, `warm` and `report_self` are never started (they would write the fleet registry and spawn threads).
- **`Desk.page` as a table:** `Desk.ROUTES` and `Desk.CONFIRMS` are the only dispatch; each moved branch keeps its body, status codes and words, and the engine's existing Desk tests pass unchanged.
- **Isolation:** `engine.isolation.isolation` gives exactly the variables `engine/tests/__init__.py` sets today; `HOME`, `CLAUDE_CONFIG_DIR` and `XDG_*` are moved only by `look.main`. The throwaway `engine.toml` names a Temporal address that refuses. SIGTERM shuts the server down and the throwaway root is removed.
- **Do not:** change `Desk.handle` or the token path; add a switch to the production Desk; add a dependency; read `~` or the real `engine.toml`; put a fixture in a page module; name a project's domain in `look/ready.py` (UI is the `frontend` practice's markers, not a path or file name).
- **`ready.problems`:** no `serve` and no UI → `[]`; no `serve` and a UI → one problem naming `[look] serve` and `ready`; `serve` and not `start` → `[]`; `serve` that exits or never answers → one problem with the app's own words (from `NotLooked`).
- **No red-vs-green alone:** this adds no output that depends on colour.
- **Gate:** `factory verify` (it runs the repo's `[verify] commands`: root tests, skillcheck, the OS check, runtime and engine suites); `factory verify --list` shows them. CI and `claude plugin validate` are as in CLAUDE.md.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | Refused without `FACTORY_LOOK=1` | `engine/tests/test_desk_look.py` | unit | `guard` raises, `main` exits 2 and starts nothing |
| 2 | Refused on a bad `$PORT` and a non-loopback host | `engine/tests/test_desk_look.py` | unit | unset (says "not set"), `abc`, `0`, `70000`; `0.0.0.0` and `192.168.1.5` refused; `::1` and `localhost` accepted |
| 3 | A port in use | `engine/tests/test_desk_look.py` | integration | The test binds a port, then `main` with that `$PORT` and its own `TMPDIR` returns 1 with "can't listen", and that `TMPDIR` holds no `factory-desk-look-*` folder |
| 4 | No data of the host is reachable, and nothing is left behind | `engine/tests/test_desk_look.py` | integration | The test makes a temporary "host" folder and puts canaries in it: a run log and a tasks database with a canary run and task, a `.claude/projects` transcript, an `engine.toml` naming a canary repo. It starts `python -m engine.desk.look` as a subprocess with `HOME`, `FACTORY_ENGINE_STATE`, `FACTORY_RUNS_DB`, `FACTORY_TASKS_DB`, `FACTORY_CODE` and `CLAUDE_CONFIG_DIR` pointing into that folder, `TMPDIR` at a second temporary folder the test owns, `FACTORY_LOOK=1` and a free `$PORT` (a bound-then-closed socket; on exit 1, retry once with a new port). It waits for "serving fixtures" on stderr (deadline 30 s), GETs every URL in `PAGES` and `CONFIRMS` and asserts no canary marker appears, then sends SIGTERM, waits for the exit (timeout 10 s) and asserts its `TMPDIR` is empty. Nothing outside temporary folders is written |
| 5 | No sign-in, GET only | `engine/tests/test_desk_look.py` | integration | `/` answers 200 with no cookie or token; a POST (even with an Origin) is 405; `/api/v1/health` is 404; a foreign Host is 403 |
| 6 | Every route and confirm action has a fixture, and none is stale | `engine/tests/test_desk_look.py` | unit | `set(PAGES) \| set(NOT_PAGES) == set(Desk.ROUTES)` and `set(fixtures.CONFIRMS) == set(Desk.CONFIRMS)`; the failure names each key missing from one side and each stale key on the other |
| 7 | Every fixture URL renders | `engine/tests/test_desk_look.py` | integration | GET each URL in `PAGES` and `CONFIRMS` on a `LookDesk` over the seeded world: 200, no "Traceback". On `/ci/project?project=local/empty` and the `EMPTY` `/flow` URL the page's missing marker is shown and the passing word is not; on `PROJECT`'s CI page the passing state is shown |
| 8 | The real server serves it | `engine/tests/test_desk_look.py` | integration | `make_server(LookDesk(), port)`, `http.client` GET `/` and `/desk.css` |
| 9 | This repo's real `[look] serve` serves the Desk | `engine/tests/test_desk_look.py` | integration | Loads this repo's config (`sfactory.config`) and runs `look.ready.problems(cfg, start=True)` with the real `[look] serve` in the engine suite's venv: `[]`. With `look.serve` cleared on that config, `look.run.serving` raises `NotLooked`: the failure the task reports, reproduced through the path that failed |
| 10 | The shipped flows' needs are met here | `tests/test_factory_project.py` | integration | Loads this repo and the shipped flows: a block that gains a `needs` this repo does not set fails with the flow and setting named |
| 11 | The factory says how it is looked at | `tests/test_factory_project.py` | unit | `[look]` has `serve`, `ready`, `widths` and `schemes` set (that it serves is test 9, which has the engine's venv) |
| 12 | Readiness cases | `tests/test_look_ready.py` | unit | The four cases of `ready.problems` (UI detected through a `package.json` with `react`); a `serve` that exits; a `serve` that never answers, driven by `run.serving`'s injected `clock` so it does not wait, whose problem names `ready` and `start_seconds`; the CLI's exit codes and words (`--ready` alone says `serve` is set, not started; `--ready --start` says ready) |
| 13 | The Health check reports it | `tests/test_doctor.py` | integration | A project with a UI and no `serve`: `doctor.run` fails with the `look` check named and the setting to add; a project without a UI is unchanged |
| 14 | The Design step checks first | `tests/test_sdlc.py` | unit | `feature-delivery`'s design step has the `before` hook, and `factory sdlc check` passes the shipped flows |

Fixtures to reuse: `engine/tests/repo_fixture.make_repo` and `engine/tests/__init__.STATE` (the engine's state isolation, now from `engine.isolation`), the temp-repo helpers of `tests/test_doctor.py` and `tests/test_look_run.py` (`SERVE`, a stand-in server command), and `look.port.MemoryDriver`.

## Implementation Checklist

1. Create `engine/engine/isolation.py` with `UNSET` and `isolation`.
2. Modify `engine/tests/__init__.py` to take its environment from `engine.isolation` (one owner of "a state folder of its own"), setting the same variables as today, and run the engine suite.
3. Modify `engine/engine/desk/server.py`: move `Desk.page`'s branches into methods behind `Desk.ROUTES` and `Desk.confirm`'s behind `Desk.CONFIRMS`, bodies unchanged, and run the engine suite.
4. Create `engine/engine/desk/look.py` with `look_only`, `guard`, `main` (with the SIGTERM handler) as above.
5. Create `engine/engine/desk/fixtures.py`: `CONFIRMS`, `PAGES`, `NOT_PAGES`, `snapshot`, `seed`, extended page by page until every URL renders.
6. Create `engine/engine/desk/lookdesk.py` with `FixtureGitHub` and `LookDesk`.
7. Create `engine/tests/test_desk_look.py` (tests 1 to 8) and make them pass, extending `fixtures.seed` for each page that fails.
8. Create `plugins/factory/sfactory/look/ready.py`.
9. Modify `plugins/factory/sfactory/look/cli.py` with `--ready` and `--start`.
10. Create `plugins/factory/sdlc/blocks/check-look.toml`.
11. Modify `plugins/factory/sdlc/flows/doctor.json` with the `look` step.
12. Modify `plugins/factory/sdlc/flows/feature-delivery.json` with the Design step's `before` hook.
13. Modify `.factory.toml` with `[look]` and `chrome` in `[machine.dev] requires`.
14. Create `tests/test_look_ready.py` and modify `tests/test_doctor.py` and `tests/test_sdlc.py`.
15. Create `tests/test_factory_project.py`, and add test 9 (this repo's real `[look] serve`) to `engine/tests/test_desk_look.py`.
16. Modify `docs/factory-toml.md`, `docs/factory-sdlc.md` and `engine/README.md`.
17. Create `docs/designs/382-.../evidence/`: write a throwaway design file with two `[[look]]` tables (`/` and `/costs`, widths 1280 and 390, both schemes) in the outputs folder, run `factory look FILE --out evidence` outside the agent's box, and keep the images and `looks.md`.
18. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `.factory.toml` has `[look] serve = "python -m engine.desk.look"`, `ready`, `widths` and `schemes` (test 11), and that real command starts the Desk and answers `ready`, while without it `factory look` fails as the reported run did (test 9).
- [ ] `python -m engine.desk.look` exits 2 without `FACTORY_LOOK=1`, with a bad `$PORT`, or on a non-loopback host, and starts nothing; on a port in use it exits 1 and leaves no folder (`engine/tests/test_desk_look.py` tests 1 to 3).
- [ ] In look mode no run, task, cost, transcript, token, repo or machine of the host is reachable: the process runs on a throwaway state folder, `HOME`, `CLAUDE_CONFIG_DIR` and `XDG_*` of its own, with a Temporal address that refuses, and the folder is removed when it is stopped with SIGTERM (test 4).
- [ ] `LookDesk` needs no sign-in, answers only GET and has no API (test 5); `Desk.handle` is unchanged.
- [ ] `Desk.page` and `Desk.confirm` dispatch through `Desk.ROUTES` and `Desk.CONFIRMS`, and the engine's existing Desk tests pass unchanged; `fixtures.PAGES`/`NOT_PAGES` cover every route and `fixtures.CONFIRMS` every confirm action, and a test fails naming the key when one is missing or stale (test 6); each fixture URL renders, and an unreadable CI shows as missing, never passing (test 7).
- [ ] `tests/test_factory_project.py` fails, naming flow and setting, when a shipped flow's block needs a setting this repo does not set.
- [ ] `factory look --ready` and the Health check's `look` step report a project that has a UI and no `[look] serve`, with the setting to add (`tests/test_look_ready.py`, `tests/test_doctor.py`); the Design step runs `factory look --ready` before the agent.
- [ ] `docs/designs/382-…/evidence/` holds the images and `looks.md` of two Desk pages at 1280 and 390 px, light and dark, taken by `factory look` on the real headless browser.
- [ ] `docs/factory-toml.md` says how a project with a UI sets `[look]` up and that this repo does; `docs/factory-sdlc.md` and `engine/README.md` name the new check and modules.
- [ ] `factory verify` passes.

## Open Questions

- [ ] The real look (checklist 17) needs a browser and runs outside the agent's box, and this design declares no `## Looks`, so the build step cannot take it. Recommended: the build agent writes the evidence only if the box allows it; otherwise the principal runs `factory look` once on the written file (the command is in the build's report), and the first later design that declares looks of the Desk proves the flow path. Because this task is the one that makes looks possible here.
- [ ] How a project with a UI the `frontend` practice cannot see (server-rendered pages, like the Desk) is found. Recommended: leave it to its own `[look] serve` (set deliberately, then proved by `--start`) and not add a `[look] ui = true` flag until a second such project exists, because one flag nobody asked for is a setting to maintain.
- [ ] `needs` on the `factory:look` block was rejected so that a project without a UI can attach `feature-delivery`. Recommended: keep it so; the factory's own coverage is `tests/test_factory_project.py` and every other project's is the readiness check.
- [ ] The table-driven dispatch of `Desk.page` (`Desk.ROUTES`, `Desk.CONFIRMS`) widens this task by about 200 moved lines of `server.py`. Recommended: do it here, not as a separate task, because the `ast` reading of the `if` chain it replaces was a stopgap (rule 1) that missed `pages.INBOX`, the `/backlog` prefix and the confirm actions (architect review).
- [ ] Should the look mode also be offered as `factory engine desk --look` for a person? Recommended: no, `python -m engine.desk.look` with the two variables is the one documented entry, because a second spelling is a second owner.
