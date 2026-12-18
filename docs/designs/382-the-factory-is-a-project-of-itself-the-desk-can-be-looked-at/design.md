# #382: The factory is a project of itself: the Desk can be looked at, every setting its flows need is set, and a gap is found before a run is spent

**Design:** awaiting review

## Description

A flow failed on the factory's own repo because `factory look --check` (made a hard failure by #374) found no `[look] serve` in this repo's `.factory.toml`, after the Design step had spent 4.5 minutes of model time. Three gaps sit under it: the Desk cannot be served for a look (it listens on `engine.toml`'s port, reads this machine's real runs, tasks and costs, and wants a sign-in token), nothing holds the factory's own `.factory.toml` to what its shipped flows need, and a project with a UI and no way to serve it is found only after the agent has run.

This design adds a generic Desk look mode (`python -m engine.desk.look`: fixtures it owns, a throwaway state folder, no sign-in, GET only, refused without `FACTORY_LOOK=1` or off loopback), a registry that gives every Desk page a fixture and a test that fails when one has none, a contract test that loads this repo as a project and checks every shipped flow's `needed_settings`, a `factory look --ready` check wired into the Health check (full: starts the app) and into the Design step's `before` (static: no start), and sets `[look]` for real in this repo. This design declares no `## Looks` block: it is the task that makes looks possible here.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/engine/desk/look.py` | Create | The look-mode entry: guards (`FACTORY_LOOK=1`, `$PORT`, loopback), the throwaway state folder and its environment, then serves. Imports only the standard library at module level |
| 2 | `engine/engine/desk/lookdesk.py` | Create | `LookDesk(Desk)`: no sign-in, GET only, no API, reads from fixtures (`live`, `on_engine`, GitHub) |
| 3 | `engine/engine/desk/fixtures.py` | Create | `PAGES` (every Desk page with the URL that shows it), `NOT_PAGES`, and `seed(state)` that makes the fixture world (a repo, runs, tasks, fleet, spend) |
| 4 | `engine/tests/test_desk_look.py` | Create | Guards, isolation, no sign-in, no writes, every page has a fixture and renders, no real data reachable |
| 5 | `plugins/factory/sfactory/look/ready.py` | Create | `problems(cfg, start)`: does a project with a UI have a way to serve it, and does it start |
| 6 | `plugins/factory/sfactory/look/cli.py` | Modify | `factory look --ready [--start]` |
| 7 | `plugins/factory/sdlc/blocks/check-look.toml` | Create | The Health check's block: `factory look --ready --start` |
| 8 | `plugins/factory/sdlc/flows/doctor.json` | Modify | A `look` check step before `report` |
| 9 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | The Design step's `before` gains "the app can be looked at" (`factory look --ready`) |
| 10 | `.factory.toml` | Modify | Real `[look]` (serve, ready, widths, schemes); `chrome` in `[machine.dev] requires` |
| 11 | `tests/test_factory_project.py` | Create | Loads this repo as a project: every shipped flow's `needed_settings` are set, and `[look]` serves |
| 12 | `tests/test_look_ready.py` | Create | `ready.problems` cases and the `--ready` CLI |
| 13 | `tests/test_doctor.py` | Modify | The shipped doctor flow has the `look` check and reports its failure by name |
| 14 | `docs/factory-toml.md` | Modify | `[look]`: how a project with a UI sets it up; the factory's own repo does; the Desk's look mode as the worked example |
| 15 | `docs/factory-sdlc.md` | Modify | The Health check list gains the look check; the Design step's `before` check |
| 16 | `engine/README.md` | Modify | The module table row for `engine/desk/` names `look.py`, `lookdesk.py`, `fixtures.py` |
| 17 | `docs/designs/382-the-factory-is-a-project-of-itself-the-desk-can-be-looked-at/evidence/` | Create | The kept real look: two pages, desk and phone width, light and dark (images and `looks.md`) |

## Technical Design

### Shape

```
.factory.toml [look] serve = "python -m engine.desk.look"      (run in the checkout, in its own venv: `-e engine`)
        │  factory:look / factory look --ready --start   sets $PORT, FACTORY_LOOK=1
        ▼
engine.desk.look.main()  ── guard ──► isolate (throwaway state, env set BEFORE engine imports)
        │                              fixtures.seed(state)  → repo, runs, tasks, fleet, spend
        ▼
LookDesk(Desk)  handle(): host check → GET only → no /api/v1 → Desk.page(path, args, settings, FORM)
        reads: live() = fixture snapshot, on_engine() = EngineDown, github = FixtureGitHub; everything else
               is the real `ops`/`runlog`/`backlog` code reading the throwaway state
```

The look mode runs the Desk's own page code over a world it owns, so a page that changes is looked at as it is: no second renderer. What is faked is only what lives outside the state folder: Temporal, `gh`, and the sign-in.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where fixtures come from | The real read code over a seeded throwaway state folder; only Temporal, `gh` and the token are replaced | The pages stay the production pages. A page that gets a new read gets it for free from the state it already reads |
| Isolation | The environment variables `engine/tests/__init__.py` already sets (`FACTORY_ENGINE_STATE`, `FACTORY_HOME`, `FACTORY_ENGINE_CONFIG_DIR`, `FACTORY_ENGINE_CONFIG`, `FACTORY_ENGINE_HOME`, `FACTORY_USER_CONFIG`, `FACTORY_RUNS_DB`, `FACTORY_TASKS_DB`), set by one function `isolation(root)` in `look.py` | One owner of "a state folder of its own": `engine/tests/__init__.py` calls it too, so the two cannot drift |
| Sign-in | None, only in `LookDesk`; `Desk.handle` is untouched | The token path stays one code path in production. The look mode cannot be reached by accident: it is a different entry that refuses to start without `FACTORY_LOOK=1` and off loopback |
| Writes | `LookDesk` answers 405 to anything but GET, and 404 to `/api/v1` | Forms render (so the page is looked at whole) but nothing can change state, even the throwaway one |
| One place for a page's fixture | `fixtures.PAGES`: path → the sample URL(s) that show it; `fixtures.NOT_PAGES`: paths that are no page, with why | Adding a page means one line here; the test below fails until it is there |
| How a missing fixture is found | A test reads `Desk.page`, `backlog_page` and `ci_page` with `ast`, collects every string `path` is compared with (`==`, `in`, `startswith`), and requires each to be in `PAGES` or `NOT_PAGES`; then GETs every sample URL on a `LookDesk` | The dispatch is an `if` chain; the test reads it rather than force a rewrite of 1,200 lines (a table-driven dispatch is a separate task) |
| Real data cannot be reached | The throwaway state folder is the only state the process can name; `HOME` is pointed at it too; the test seeds a canary in the real-looking default locations and proves no page shows it | A claim ("reads nothing of this machine") is a test, not a promise |
| Is UI detected for the Health check | `practices.applicability` says the `frontend` practice applies (its own markers: the one owner of "this project has a UI") | No second detector. A UI the markers cannot see (this repo's server-rendered Desk) sets `[look] serve` itself, which the check then proves starts |
| Design-step check before the agent | Yes: a static `factory look --ready` as a `before` hook of the Design step; the full start stays in the Health check | A start costs seconds and a port; the static check is free and catches the case that cost this task's author a run. The Health check proves the rest |
| `needs` on the `factory:look` block | Not added | A project with no UI still ships feature-delivery; `needs` would block attaching it. The UI case is the readiness check's, the factory's own is the contract test's |

### Code Examples

```python
# engine/engine/desk/look.py
"""`python -m engine.desk.look`: serve the Factory Desk for a look (a headless browser, `factory look`), from fixtures it owns.

    FACTORY_LOOK=1 PORT=8765 python -m engine.desk.look

Never real data: the process runs on a throwaway state folder it makes and removes, the engine's Temporal and GitHub are
fixtures, there is no sign-in, and it only answers GET. It refuses to start unless `FACTORY_LOOK=1`, `$PORT` is a port
and the address is loopback. Only the standard library is imported here: the environment must be set before any
`engine` module reads it (`isolation`)."""

from __future__ import annotations

import ipaddress
import os
import shutil
import sys
import tempfile
from pathlib import Path

HOST = "127.0.0.1"
ISOLATED = ("FACTORY_ENGINE_STATE", "FACTORY_HOME", "FACTORY_ENGINE_CONFIG_DIR", "FACTORY_ENGINE_CONFIG",
            "FACTORY_ENGINE_HOME", "FACTORY_USER_CONFIG")
UNSET = ("FACTORY_CODE", "FACTORY_RUNS_DB", "FACTORY_TASKS_DB")


class Refused(Exception):
    """Why the look mode will not start, in words."""


def isolation(root: Path) -> dict[str, str]:
    """The environment of a state folder of its own under `root`: the run log, the tasks, worktrees, outputs, engine.toml,
    the builds and the user's factory.toml all live there (the one owner: the engine's tests use it too)."""
    return {
        "FACTORY_ENGINE_STATE": str(root / "state"),
        "FACTORY_HOME": str(root / "state" / "cache"),
        "FACTORY_ENGINE_CONFIG_DIR": str(root / "config"),
        "FACTORY_ENGINE_CONFIG": str(root / "config" / "engine.toml"),
        "FACTORY_ENGINE_HOME": str(root / "share"),
        "FACTORY_USER_CONFIG": str(root / "config" / "factory.toml"),
        "HOME": str(root / "home"),
    }


def guard(env: dict[str, str], host: str = HOST) -> int:
    """The port to serve on, or Refused naming what is missing. Order: the switch, the port, the address."""
    if env.get("FACTORY_LOOK") != "1":
        raise Refused("FACTORY_LOOK=1 is not set: this serves fixtures for a look, never for use (the `[look] serve` command sets it)")
    raw = env.get("PORT", "")
    if not raw.isdigit() or not 0 < int(raw) < 65536:
        raise Refused(f"$PORT is {raw!r}: give the port to serve on (a whole number from 1 to 65535)")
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
        os.environ.update(isolation(root))
        (root / "home").mkdir()
        from engine.desk import fixtures, lookdesk  # after the environment: these import engine.factory

        fixtures.seed(root, host, port)
        desk = lookdesk.LookDesk()
        try:
            server = lookdesk.make_server(desk, port, host)
        except OSError as e:
            print(f"factory desk look: can't listen on {host}:{port}: {e.strerror}", file=sys.stderr)
            return 1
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
    """Every repo's CI passes and it has one open factory PR; `gh` is never run."""

    def repo(self, root: Path) -> repos.RepoGitHub:
        ci = repos.CI("passing", "0a1b2c3", "https://example.invalid/runs/1")
        pr = repos.PR(7, "Add a sample change", "https://example.invalid/pull/7", "factory/sample", False,
                      "2026-01-05T09:00:00+00:00")
        return repos.RepoGitHub(Reading(ci, 1.0), Reading((pr,), 1.0))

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

A page is added to `Desk.page` (or `backlog_page`, `ci_page`) together with a line in PAGES: `tests/test_desk_look.py`
fails until it is. The world is made on the throwaway state folder, with the real writers (`runlog`, the tasks store)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from engine import ops, settings as settings_mod
from sfactory import runlog

PROJECT = "local/shop"  # the fixture repo's id: its origin is a local path, the checkout's folder names it

# path -> the URL(s) (path and query) that show it with the world below; each is looked at and tested.
PAGES: dict[str, tuple[str, ...]] = {
    "/": ("/",),
    "/inbox": ("/inbox",),
    "/projects": ("/projects",),
    "/flows": ("/flows",),
    "/flows/one": ("/flows/one?id=qa&home=",),
    "/flow": (f"/flow?project={PROJECT}&process=qa",),
    "/run": (f"/run?project={PROJECT}&process=qa&id=run-fixture-1",),
    "/production": ("/production",),
    "/production/project": (f"/production/project?project={PROJECT}",),
    "/fleet": ("/fleet",),
    "/costs": ("/costs",),
    "/ci": ("/ci",),
    "/ci/project": (f"/ci/project?project={PROJECT}",),
    "/runs": ("/runs",),
    "/engine": ("/engine",),
    "/backlog": ("/backlog", f"/backlog?project={PROJECT}"),
    "/backlog/settings": (f"/backlog/settings?project={PROJECT}",),
    "/backlog/new": (f"/backlog/new?project={PROJECT}",),
    "/templates": (f"/templates?project={PROJECT}",),
    "/setup": (f"/setup?project={PROJECT}",),
    "/confirm": ("/confirm?action=spend-on",),
}

# paths `Desk.page` compares that are not a page of their own, and why
NOT_PAGES: dict[str, str] = {
    "/desk.js": "the pages' script",
    "/desk.css": "the pages' styles",
}


def snapshot(settings: settings_mod.EngineSettings) -> ops.EngineSnapshot:
    """The engine as the pages draw it: the fixture repo read as `schedules.read_committed` reads any repo, no builds."""
    return ops.fixture_snapshot(settings)


def seed(root: Path, host: str, port: int) -> None:
    """Make the world under `root`: the fixture repo (origin, `.factory.toml`, a `qa` flow), engine.toml naming it and the
    port, and the runs and tasks the pages above show."""
    repo = root / "shop"
    origin = root / "shop-origin.git"
    for args, cwd in ((["init", "-q", "--bare", "-b", "main", str(origin)], root), (["init", "-q", "-b", "main", str(repo)], root)):
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)
    (repo / ".factory").mkdir(parents=True, exist_ok=True)
    (repo / ".factory.toml").write_text('[verify]\ncommands = ["true"]\n')
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "engine.toml").write_text(f'repos = ["{repo}"]\nlisten = "{host}:{port}"\nunattended = false\nmachine = "look"\n')
    run = runlog.start(PROJECT, str(repo), "qa", who="look", executor="engine")
    runlog.finish(run.id, "ok")
```

(`fixtures.seed` above is the complete skeleton; the build agent extends it, run by run, until `test_every_fixture_url_renders` is green: the per-page seeding (tasks through the tasks store's writer, two machines through `registry`, a spend reading through the usage cache the costs page reads, an open run waiting in the inbox, a deploy under `state/deploys/`) follows the pages' own reads and is the body of that work. The ids in `PAGES` (`run-fixture-1`) are replaced by the id `seed` returns. `ops.fixture_snapshot` is not a new ops function: `snapshot` builds `ops.EngineSnapshot(settings, repos, schedules=(), builds=(), current_build=None, department_names=...)` in `fixtures.py` itself, with `repos` from the same reader `ops.snapshot` uses, so the import is `from engine import schedules` there; the example's call name is to be replaced when written.)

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
            return ["this project has a UI (the `frontend` practice applies) and `.factory.toml` has no `[look] serve`: add "
                    "`serve = \"<command that serves the app on $PORT>\"` and `ready = \"/\"` (docs/factory-toml.md#look); "
                    "the app gets FACTORY_LOOK=1 so it can serve fixtures, never real data"]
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
            print("factory look: ready" if cfg.look.serve else "factory look: no UI to look at")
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

    def test_the_desk_can_be_looked_at(self):
        look = self.cfg.look
        self.assertTrue(look.serve, "[look] serve")
        self.assertIn("engine.desk.look", look.serve)
        self.assertEqual("/", look.ready)
        self.assertTrue(look.widths and look.schemes)


if __name__ == "__main__":
    unittest.main()
```

(`sdlc.Project.factory_flows` and `config.load` are the names the existing `tests/test_sdlc.py` uses; if `config.load`'s signature differs, copy how that file loads a repo.)

### Docs

`docs/factory-toml.md#look` gains a paragraph, "A project with a UI", after the example: say how the app serves fixtures under `FACTORY_LOOK=1` (a state folder of its own, no sign-in, nothing writable, refused off loopback), that `factory look --ready` and the Health check tell a project that has a UI and no `serve`, and that this repo's `[look]` serves its Desk with `python -m engine.desk.look`. `docs/factory-sdlc.md` names the new check in the Health check list and the Design step's `before`. `engine/README.md`'s `engine/desk/` row names the three new modules.

## Constraints & Verification

- **Names:** `look.py`, `lookdesk.py`, `fixtures.py` in `engine/engine/desk/`; `ready.py` in `plugins/factory/sfactory/look/`; block id `factory:check-look`; flow step id `look`.
- **Import order:** `engine/desk/look.py` imports only the standard library at module level; `fixtures` and `lookdesk` are imported inside `main` after `os.environ.update(isolation(root))`. A test starts the real entry in a subprocess and proves the state folder is the throwaway one.
- **Refusals and their exit codes:** no `FACTORY_LOOK=1` → exit 2, nothing started; `$PORT` unset, not a number or out of range → exit 2; a non-loopback host → exit 2 (the host is a parameter of `main` only so the test can prove this; the entry always uses `127.0.0.1`); port in use → exit 1.
- **`LookDesk`:** GET only (405 otherwise), `/api/v1` is 404, the Host check stays, no cookie or token is read or made, `install.desk_token()` is never called, `warm` and `report_self` are never started (they would write the fleet registry and spawn threads).
- **Do not:** change `Desk.handle` or the token path; add a switch to the production Desk; add a dependency; read `~` or the real `engine.toml`; put a fixture in a page module; name a project's domain in `look/ready.py` (UI is the `frontend` practice's markers, not a path or file name).
- **`ready.problems`:** no `serve` and no UI → `[]`; no `serve` and a UI → one problem naming `[look] serve` and `ready`; `serve` and not `start` → `[]`; `serve` that exits or never answers → one problem with the app's own words (from `NotLooked`).
- **No red-vs-green alone:** this adds no output that depends on colour.
- **Gate:** `factory verify` (it runs the repo's `[verify] commands`: root tests, skillcheck, the OS check, runtime and engine suites); `factory verify --list` shows them. CI and `claude plugin validate` are as in CLAUDE.md.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | Refused without `FACTORY_LOOK=1` | `engine/tests/test_desk_look.py` | unit | `guard` raises, `main` exits 2 and starts nothing |
| 2 | Refused on a bad `$PORT` and a non-loopback host | `engine/tests/test_desk_look.py` | unit | unset, `abc`, `0`, `70000`; `0.0.0.0` and `192.168.1.5` refused; `::1` and `localhost` accepted |
| 3 | The state folder is the throwaway one | `engine/tests/test_desk_look.py` | integration | A subprocess started by the entry with a canary file where `~/.local/state/software-factory` would be and a canary run in `runlog` under the real default path: no page shows either; the folder is gone after exit |
| 4 | No sign-in, GET only | `engine/tests/test_desk_look.py` | integration | `/` answers 200 with no cookie or token; a POST (even with an Origin) is 405; `/api/v1/health` is 404; a foreign Host is 403 |
| 5 | Every page has a fixture | `engine/tests/test_desk_look.py` | contract | `ast` over `Desk.page`, `backlog_page`, `ci_page`: every compared path is in `PAGES` or `NOT_PAGES`; a path added to the chain without a line fails with its name |
| 6 | Every fixture URL renders | `engine/tests/test_desk_look.py` | integration | GET each URL in `PAGES` on a `LookDesk` over the seeded world: 200, no "Traceback", no "Couldn't read" notice |
| 7 | `PAGES` has no stale path | `engine/tests/test_desk_look.py` | contract | Every key of `PAGES` is a path the chain compares |
| 8 | The real server serves it | `engine/tests/test_desk_look.py` | integration | `make_server(LookDesk(), port)`, `http.client` GET `/` and `/desk.css` |
| 9 | The shipped flows' needs are met here | `tests/test_factory_project.py` | contract | Above; a block that gains a `needs` this repo does not set fails with the flow and setting named |
| 10 | The factory says how it is looked at | `tests/test_factory_project.py` | contract | Above |
| 11 | Readiness cases | `tests/test_look_ready.py` | unit | The four cases of `ready.problems` (UI detected through a `package.json` with `react`), the start failing with a command that exits, and the CLI's exit codes and words |
| 12 | The Health check reports it | `tests/test_doctor.py` | integration | A project with a UI and no `serve`: `doctor.run` fails with the `look` check named and the setting to add; a project without a UI is unchanged |
| 13 | The Design step checks first | `tests/test_sdlc.py` | unit | `feature-delivery`'s design step has the `before` hook, and `factory sdlc check` passes the shipped flows |

Fixtures to reuse: `engine/tests/repo_fixture.make_repo` and `engine/tests/__init__.STATE` (the engine's state isolation, now `look.isolation`), the temp-repo helpers of `tests/test_doctor.py` and `tests/test_look_run.py` (`SERVE`, a stand-in server command), and `look.port.MemoryDriver`.

## Implementation Checklist

1. Create `engine/engine/desk/look.py` with `isolation`, `guard`, `main` as above.
2. Modify `engine/tests/__init__.py` to take its environment from `look.isolation` (one owner of "a state folder of its own"), keeping its extra settings.
3. Create `engine/engine/desk/fixtures.py`: `PAGES`, `NOT_PAGES`, `snapshot`, `seed`, extended page by page until every URL renders.
4. Create `engine/engine/desk/lookdesk.py` with `FixtureGitHub` and `LookDesk`.
5. Create `engine/tests/test_desk_look.py` (tests 1 to 8) and make them pass, extending `fixtures.seed` for each page that fails.
6. Create `plugins/factory/sfactory/look/ready.py`.
7. Modify `plugins/factory/sfactory/look/cli.py` with `--ready` and `--start`.
8. Create `plugins/factory/sdlc/blocks/check-look.toml`.
9. Modify `plugins/factory/sdlc/flows/doctor.json` with the `look` step.
10. Modify `plugins/factory/sdlc/flows/feature-delivery.json` with the Design step's `before` hook.
11. Modify `.factory.toml` with `[look]` and `chrome` in `[machine.dev] requires`.
12. Create `tests/test_look_ready.py` and modify `tests/test_doctor.py` and `tests/test_sdlc.py`.
13. Create `tests/test_factory_project.py`.
14. Modify `docs/factory-toml.md`, `docs/factory-sdlc.md` and `engine/README.md`.
15. Create `docs/designs/382-.../evidence/`: write a throwaway design file with two `[[look]]` tables (`/` and `/costs`, widths 1280 and 390, both schemes) in the outputs folder, run `factory look FILE --out evidence` outside the agent's box, and keep the images and `looks.md`.
16. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `.factory.toml` has `[look] serve = "python -m engine.desk.look"`, `ready`, `widths` and `schemes`, and `factory look --check` passes on a design that declares looks of the Desk's pages (`tests/test_factory_project.py`, `factory look --ready --start` on this repo).
- [ ] `python -m engine.desk.look` exits 2 without `FACTORY_LOOK=1`, with a bad `$PORT`, or on a non-loopback host, and starts nothing (`engine/tests/test_desk_look.py` tests 1 and 2).
- [ ] In look mode no run, task, cost, token, repo or machine of the host is reachable: the process runs on a throwaway state folder and `HOME` of its own, removed on exit (test 3).
- [ ] `LookDesk` needs no sign-in, answers only GET and has no API (test 4); `Desk.handle` is unchanged.
- [ ] `engine/engine/desk/fixtures.py` `PAGES` has every page `Desk.page`, `backlog_page` and `ci_page` serve, and a test fails naming the path when one has none (tests 5 and 7); each fixture URL renders (test 6).
- [ ] `tests/test_factory_project.py` fails, naming flow and setting, when a shipped flow's block needs a setting this repo does not set.
- [ ] `factory look --ready` and the Health check's `look` step report a project that has a UI and no `[look] serve`, with the setting to add (`tests/test_look_ready.py`, `tests/test_doctor.py`); the Design step runs `factory look --ready` before the agent.
- [ ] `docs/designs/382-…/evidence/` holds the images and `looks.md` of two Desk pages at 1280 and 390 px, light and dark, taken by `factory look` on the real headless browser.
- [ ] `docs/factory-toml.md` says how a project with a UI sets `[look]` up and that this repo does; `docs/factory-sdlc.md` and `engine/README.md` name the new check and modules.
- [ ] `factory verify` passes.

## Open Questions

- [ ] The real look (checklist 15) needs a browser and runs outside the agent's box, and this design declares no `## Looks`, so the build step cannot take it. Recommended: the build agent writes the evidence only if the box allows it; otherwise the principal runs `factory look` once on the written file (the command is in the build's report), and the first later design that declares looks of the Desk proves the flow path. Because this task is the one that makes looks possible here.
- [ ] How a project with a UI the `frontend` practice cannot see (server-rendered pages, like the Desk) is found. Recommended: leave it to its own `[look] serve` (set deliberately, then proved by `--start`) and not add a `[look] ui = true` flag until a second such project exists, because one flag nobody asked for is a setting to maintain.
- [ ] `needs` on the `factory:look` block was rejected so that a project without a UI can attach `feature-delivery`. Recommended: keep it so; the factory's own coverage is `tests/test_factory_project.py` and every other project's is the readiness check.
- [ ] Whether the table-driven dispatch of `Desk.page` (so the fixture test reads a table, not the `ast` of an `if` chain) is wanted. Recommended: a separate task; the `ast` test is enough to make a missing fixture fail today.
- [ ] Should the look mode also be offered as `factory engine desk --look` for a person? Recommended: no, `python -m engine.desk.look` with the two variables is the one documented entry, because a second spelling is a second owner.
