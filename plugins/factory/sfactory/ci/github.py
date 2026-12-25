"""GitHub Actions as a CI provider, through the `gh` CLI (its login; no token of the factory's own).

Routing lives in repository variables, because GitHub reads a job's `runs-on` before any runner exists (with no
Actions minutes left, no hosted job could run to make the decision):

    FACTORY_CI_TARGET   the target new runs go to (its name; for people and the Desk)
    FACTORY_CI_LIGHT    JSON runs-on of short, single-threaded jobs on that target
    FACTORY_CI_HEAVY    JSON runs-on of test tiers and multi-threaded jobs on that target
    FACTORY_CI_ORDER    a live order of targets ("pool,hosted"); absent = the project's .factory.toml

The router workflow (`router_files`, written by `factory ci init`) is the first job of every workflow: it reads the
variables once per run, so every job of a run lands on the same target, and a fork's pull request never reaches a
pool. Every other job takes `runs-on: ${{ fromJSON(needs.<router>.outputs.light|heavy) }}`.

A hosted target is down while GitHub's status page reports an Actions outage, or GitHub refused a run of this repo on
billing in the last hour; a pool is down while none of its runners is online.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .. import atonce, runner
from .. import gh as gh_mod
from .model import Health, Job, Kind, Pipeline, Runner, State, Target
from .providers import Provider, ProviderError
from .settings import CiSettings

VAR_TARGET, VAR_LIGHT, VAR_HEAVY, VAR_ORDER = "FACTORY_CI_TARGET", "FACTORY_CI_LIGHT", "FACTORY_CI_HEAVY", "FACTORY_CI_ORDER"
ROUTER_PATH = ".github/workflows/factory-ci-router.yml"
SUITE_PATH = ".github/workflows/factory-ci-suite.yml"
ROUTER_JOB = "Pick runner"  # the router's job name: the check name deployers and gates already know
WORKFLOWS = ".github/workflows/"
STATUS_URL = "https://www.githubstatus.com/api/v2/components.json"
STATUS_FRESH = 60.0  # seconds GitHub's status is kept
DOWN = {"partial_outage", "major_outage"}
REFUSED_WITHIN = 3600.0  # a billing refusal this recent marks hosted down
# GitHub's annotation on a job it would not start: "…recent account payments have failed or your spending limit
# needs to be increased…" — money, not code.
BILLING = re.compile(r"spending limit|billing|payments? (have )?failed", re.IGNORECASE)
RUNS_ON = re.compile(r"^\s*runs-on:\s*(\S.*)$")

Run = Callable[..., subprocess.CompletedProcess[str]]
_status_cache: dict[str, tuple[float, str]] = {}
# A finished pipeline's jobs never change: kept across reads (by checkout, run and attempt) while the newest list read
# (`pipelines`) still shows the run.
_finished: dict[tuple[str, str, int], tuple[Job, ...]] = {}
_finished_lock = threading.Lock()


def iso(stamp: object) -> float | None:
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# source: GitHub REST API, "List workflow runs for a repository": the `status` values of a run that has not completed
UNFINISHED = ("queued", "waiting", "pending", "requested", "action_required", "in_progress")


def state_of(status: object, conclusion: object) -> State:
    if status in UNFINISHED and status != "in_progress":
        return State.QUEUED
    if status == "in_progress":
        return State.RUNNING
    return {"success": State.PASSED, "neutral": State.PASSED, "skipped": State.SKIPPED,
            "cancelled": State.CANCELLED}.get(str(conclusion), State.FAILED)


def runs_on_json(target: Target, weight: str) -> str:
    return json.dumps(target.runs_on(weight), separators=(",", ":"))


def actions_status(fetch: Callable[[str], bytes] | None = None, now: float | None = None) -> str:
    """GitHub's own word for Actions (operational, degraded_performance, partial_outage, major_outage), or "" when the
    status page could not be read. Kept a minute."""
    now = time.time() if now is None else now
    kept = _status_cache.get(STATUS_URL)
    if kept and now - kept[0] < STATUS_FRESH:
        return kept[1]
    try:
        raw = (fetch or _fetch)(STATUS_URL)
        components = json.loads(raw).get("components", [])
        word = next((str(c.get("status", "")) for c in components if c.get("name") == "Actions"), "")
    except Exception:  # noqa: BLE001 — the status page is one signal; unread, it says nothing
        word = ""
    _status_cache[STATUS_URL] = (now, word)
    return word


def _fetch(url: str) -> bytes:
    """With curl, which uses the system's certificates (a python.org Python on macOS ships none of its own)."""
    out = subprocess.run(["curl", "-fsS", "--max-filesize", "1000000", url], capture_output=True,
                         timeout=runner.liveness_bound(), stdin=subprocess.DEVNULL)  # unanswered that long: gone
    if out.returncode:
        raise OSError(out.stderr.decode(errors="replace").strip()[:200] or f"curl exit {out.returncode}")
    return out.stdout


def _pipeline(r: dict[str, Any]) -> Pipeline:
    """A workflow run as GitHub's REST API gives it, as the model's pipeline."""
    return Pipeline(
        id=str(r["id"]), workflow=str(r.get("name") or ""), state=state_of(r.get("status"), r.get("conclusion")),
        branch=str(r.get("head_branch") or ""), commit=str(r.get("head_sha") or ""),
        event=str(r.get("event") or ""), title=str(r.get("display_title") or ""),
        created=iso(r.get("run_started_at") or r.get("created_at")), updated=iso(r.get("updated_at")),
        url=str(r.get("html_url") or ""), attempt=int(r.get("run_attempt") or 1))


class GitHubActions(Provider):
    name = "github-actions"

    def __init__(self, root: Path, settings: CiSettings, run: Run = subprocess.run,
                 status: Callable[[], str] = actions_status, sleep: Callable[[float], None] = time.sleep) -> None:
        super().__init__(root, settings)
        self._run, self._status, self._sleep = run, status, sleep
        self._pipelines: dict[float, list[Pipeline]] = {}
        self._jobs: dict[tuple[str, int, float | None], tuple[Job, ...]] = {}

    # ---- gh ----------------------------------------------------------------------------------------------------

    def gh(self, *args: str, method: str = "GET", fields: dict[str, str] | None = None) -> Any:
        """`gh api` in the checkout (sfactory/gh.py), its refusal as a ProviderError."""
        try:
            return gh_mod.api(self.root, *args, method=method, fields=fields, run_=self._run)
        except gh_mod.GhError as e:
            raise ProviderError(str(e)) from None

    def every(self, path: str, key: str) -> list[Any]:
        """Every item of a REST list (sfactory/gh.py `api_all`), its refusal as a ProviderError."""
        try:
            return gh_mod.api_all(self.root, path, key, run_=self._run)
        except gh_mod.GhError as e:
            raise ProviderError(str(e)) from None

    # ---- reads -------------------------------------------------------------------------------------------------

    def pipelines(self, since: float) -> list[Pipeline]:
        if since in self._pipelines:
            return self._pipelines[since]
        going = [p for by in atonce.run(lambda status: self._where(f"status={status}"), UNFINISHED,
                                         atonce.machine().remote) for p in by]  # each status asked, side by side
        start = min([since, *(p.created for p in going if p.created is not None)])
        found = {p.id: p for p in [*going, *self.pipelines_where(since=start)]}  # a run's newest word wins
        out = sorted(found.values(), key=lambda p: p.created or 0.0, reverse=True)
        self._pipelines[since] = out
        shown = {p.id for p in out}
        with _finished_lock:  # what the list shows is what is worth keeping: a run gone from it is not read again
            for key in [k for k in _finished if k[0] == str(self.root) and k[1] not in shown]:
                del _finished[key]
        return out

    def pipeline(self, pipeline_id: str) -> Pipeline | None:
        try:
            return _pipeline(self.gh(f"repos/{{owner}}/{{repo}}/actions/runs/{quote(pipeline_id, safe='')}") or {})
        except ProviderError as e:
            if gh_mod.missing(gh_mod.GhError(str(e))):
                return None
            raise

    def pipelines_where(self, commit: str = "", branch: str = "", since: float | None = None, failed: bool = False,
                        enough: Callable[[list[Pipeline]], bool] | None = None) -> list[Pipeline]:
        query = [("head_sha", commit), ("branch", branch), ("status", "failure" if failed else "")]
        if since is not None:
            query.append(("created", ">=" + datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        return self._where("&".join(f"{k}={quote(v, safe='')}" for k, v in query if v), enough)

    def _where(self, asked: str, enough: Callable[[list[Pipeline]], bool] | None = None) -> list[Pipeline]:
        """The runs a query (`asked`) lists, a page at a time, newest first; with `enough`, to the page it says is
        enough."""
        out: list[Pipeline] = []
        try:
            for page in gh_mod.pages(self.root, f"repos/{{owner}}/{{repo}}/actions/runs?{asked}", "workflow_runs",
                                     run_=self._run):
                out += [_pipeline(r) for r in page]
                if enough is not None and enough(out):
                    break
        except gh_mod.GhError as e:
            raise ProviderError(str(e)) from None
        return out

    def jobs(self, pipeline: Pipeline) -> tuple[Job, ...]:
        key = (pipeline.id, pipeline.attempt, pipeline.updated)
        if key in self._jobs:
            return self._jobs[key]
        done = (str(self.root), pipeline.id, pipeline.attempt)
        with _finished_lock:
            kept = _finished.get(done) if pipeline.state.finished else None
        if kept is not None:
            return kept
        jobs = tuple(self._job(j) for j in self.every(f"repos/{{owner}}/{{repo}}/actions/runs/{pipeline.id}/jobs"
                                                      "?filter=latest", "jobs"))
        self._jobs[key] = jobs
        if pipeline.state.finished and all(j.state.finished for j in jobs):
            with _finished_lock:
                _finished[done] = jobs
        return jobs

    def failed_log(self, pipeline_id: str) -> str:
        try:
            done = gh_mod.call(self.root, "run", "view", pipeline_id, "--log-failed", runner=self._run)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ProviderError(f"gh run view failed: {e}") from None
        if done.returncode:
            said = (done.stderr or done.stdout or "").strip()
            raise ProviderError(f"gh run view failed: {said[-200:]}")
        return done.stdout or ""

    def _job(self, j: dict[str, Any]) -> Job:
        state = state_of(j.get("status"), j.get("conclusion"))
        refused = ""
        if state is State.FAILED and not j.get("runner_id") and not j.get("steps"):  # never started: ask why
            try:
                notes = self.gh(f"repos/{{owner}}/{{repo}}/check-runs/{j['id']}/annotations") or []
            except ProviderError:
                notes = []
            refused = next((str(n.get("message", ""))[:300] for n in notes if BILLING.search(str(n.get("message")))), "")
        started = iso(j.get("started_at")) if state is not State.QUEUED else None
        return Job(id=str(j["id"]), name=str(j.get("name") or ""), state=state, created=iso(j.get("created_at")),
                   started=started, finished=iso(j.get("completed_at")) if state.finished else None,
                   labels=tuple(str(x) for x in j.get("labels") or ()), runner=str(j.get("runner_name") or ""),
                   url=str(j.get("html_url") or ""), refused=refused)

    def configured(self) -> bool:
        return any(w.get("state") == "active" for w in self.every("repos/{owner}/{repo}/actions/workflows", "workflows"))

    def runners(self) -> list[Runner]:
        return [Runner(name=str(r.get("name") or ""), online=r.get("status") == "online", busy=bool(r.get("busy")),
                       labels=tuple(str(lb.get("name")) for lb in r.get("labels") or ()))
                for r in self.every("repos/{owner}/{repo}/actions/runners", "runners")]

    def health(self, target: Target, runners: list[Runner], now: float) -> Health:
        if target.kind is Kind.POOL:
            mine = [r for r in runners if target.label in r.labels]
            online = [r for r in mine if r.online]
            busy = sum(r.busy for r in online)
            if online:
                return Health(target.name, True, f"{len(online)} runner{'s' if len(online) != 1 else ''} online, "
                                                 f"{busy} busy", len(online), busy)
            why = (f"none of its {len(mine)} runners is online" if mine
                   else f"no runner with the label {target.label} is registered")
            return Health(target.name, False, why)
        word = self._status()
        if word in DOWN:
            return Health(target.name, False, f"GitHub reports Actions: {word.replace('_', ' ')}")
        recent = [p for p in self.pipelines_where(since=now - REFUSED_WITHIN, failed=True)
                  if p.state is State.FAILED and p.created and now - p.created < REFUSED_WITHIN]
        refused = self._refused_on(recent, target)
        if refused:
            return Health(target.name, False, f"GitHub refused {len(refused)} run{'s' if len(refused) > 1 else ''} on "
                                              "billing in the last hour (Actions minutes or the spending limit)", refused=True)
        say = "GitHub reports Actions: operational" if word == "operational" else (
            f"GitHub reports Actions: {word.replace('_', ' ')}" if word else "GitHub's status page could not be read")
        return Health(target.name, True, say)

    def _refused_on(self, pipelines: list[Pipeline], target: Target) -> list[Pipeline]:
        out = []
        for p in pipelines:
            jobs = self.jobs(p)
            if any(j.refused and (not j.labels or set(j.labels) & set(target.light + target.heavy)) for j in jobs):
                out.append(p)
        return out

    def routes_to(self, live: dict[str, str], target: Target) -> bool:
        return (live.get("target") == target.name and live.get("light") == runs_on_json(target, "light")
                and live.get("heavy") == runs_on_json(target, "heavy"))

    def live(self) -> dict[str, str]:
        found = {str(v.get("name")): str(v.get("value", ""))
                 for v in self.every("repos/{owner}/{repo}/actions/variables", "variables")}
        return {"order": found.get(VAR_ORDER, ""), "target": found.get(VAR_TARGET, ""),
                "light": found.get(VAR_LIGHT, ""), "heavy": found.get(VAR_HEAVY, "")}

    # ---- changes -----------------------------------------------------------------------------------------------

    def _set(self, name: str, value: str) -> None:
        try:
            self.gh(f"repos/{{owner}}/{{repo}}/actions/variables/{name}", method="PATCH",
                    fields={"name": name, "value": value})
        except ProviderError as e:
            if "404" not in str(e) and "Not Found" not in str(e):
                raise
            self.gh("repos/{owner}/{repo}/actions/variables", method="POST", fields={"name": name, "value": value})

    def route(self, target: Target) -> None:
        now = self.live()
        light, heavy = runs_on_json(target, "light"), runs_on_json(target, "heavy")
        # the labels first, the name last: a reader that sees the new name sees its labels
        for name, key, value in ((VAR_LIGHT, "light", light), (VAR_HEAVY, "heavy", heavy), (VAR_TARGET, "target", target.name)):
            if now.get(key) != value:
                self._set(name, value)

    def set_order(self, order: tuple[str, ...] | None) -> None:
        if order is None:
            try:
                self.gh(f"repos/{{owner}}/{{repo}}/actions/variables/{VAR_ORDER}", method="DELETE")
            except ProviderError as e:
                if "404" not in str(e) and "Not Found" not in str(e):
                    raise
            return
        self._set(VAR_ORDER, ",".join(order))

    def rerun(self, pipeline: Pipeline) -> None:
        base = f"repos/{{owner}}/{{repo}}/actions/runs/{pipeline.id}"
        status = (self.gh(base) or {}).get("status")
        if status != "completed":
            self.gh(f"{base}/cancel", method="POST")
            # a run GitHub keeps saying is stopping, past the liveness bound, is taken as stuck
            bound = runner.liveness_bound()
            deadline = time.monotonic() + bound
            while (self.gh(base) or {}).get("status") != "completed":
                if time.monotonic() > deadline:
                    raise ProviderError(f"run {pipeline.id} did not stop within {bound:g} s of its cancel "
                                        "(heartbeat_timeout_seconds, the liveness bound)")
                self._sleep(3)
        self.gh(f"{base}/rerun", method="POST")

    def plumbing(self) -> tuple[str, ...]:
        return (ROUTER_JOB, f"* / {ROUTER_JOB}")  # called as a reusable workflow, GitHub prefixes the caller's job

    # ---- the project's files -----------------------------------------------------------------------------------

    def router_files(self) -> dict[str, str]:
        return {ROUTER_PATH: render_router(self.settings)}

    def router_problems(self, files: dict[str, str]) -> list[str]:
        return router_problems(self.settings, files)

    def suite_files(self) -> dict[str, str]:
        return {SUITE_PATH: render_suite()} if self.settings.suites else {}

    def suite_problems(self, files: dict[str, str]) -> list[str]:
        return suite_problems(self.settings, files)

    def branch_problems(self, files: dict[str, str], branch: str) -> list[str]:
        return branch_problems(files, branch)

    def concurrency_problems(self, files: dict[str, str]) -> list[str]:
        return concurrency_problems(files)

    def ci_files(self, ref: str | None) -> dict[str, str]:
        if ref is None:
            folder = self.root / WORKFLOWS
            return ({f"{WORKFLOWS}{p.name}": p.read_text() for p in sorted(folder.iterdir())
                     if p.suffix in (".yml", ".yaml")} if folder.is_dir() else {})
        listed = subprocess.run(["git", "ls-tree", "--name-only", f"{ref}:{WORKFLOWS}"], cwd=self.root,
                                capture_output=True, text=True)
        out = {}
        for name in listed.stdout.split() if listed.returncode == 0 else ():
            if name.endswith((".yml", ".yaml")):
                shown = subprocess.run(["git", "show", f"{ref}:{WORKFLOWS}{name}"], cwd=self.root,
                                       capture_output=True, text=True)
                if shown.returncode == 0:
                    out[WORKFLOWS + name] = shown.stdout
        return out


def _fallbacks(settings: CiSettings) -> tuple[Target, Target]:
    """(where a run goes before the controller first set the variables, where a fork's pull request goes): the
    project's first target, and its first hosted target (GitHub's default labels when it has none: a fork never
    runs on the project's machines)."""
    from .settings import hosted

    first = settings.targets[settings.order[0]]
    fork = next((t for t in settings.targets.values() if t.kind is Kind.HOSTED), hosted())
    return first, fork


def render_router(settings: CiSettings) -> str:
    first, fork = _fallbacks(settings)
    light, heavy = runs_on_json(first, "light"), runs_on_json(first, "heavy")
    fork_light, fork_heavy = runs_on_json(fork, "light"), runs_on_json(fork, "heavy")
    is_fork = "github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name != github.repository"
    return f"""\
# Generated by `factory ci init` from .factory.toml [ci]; `factory ci check` fails when it differs. Do not edit.
#
# Where this run's jobs go: the target the factory's CI control chose (repository variables FACTORY_CI_*, set from
# the Solo Desk or `factory ci use`), read once so every job of the run lands on the same target. Before the
# control first set them: {first.name}. A fork's pull request always runs on {fork.name}, never on a pool.
# Every other job: runs-on: ${{{{ fromJSON(needs.<this job>.outputs.light) }}}} (or .heavy for multi-threaded jobs).
name: Factory CI router

on:
  workflow_call:
    outputs:
      light:
        description: JSON runs-on for short, single-threaded jobs
        value: ${{{{ jobs.pick.outputs.light }}}}
      heavy:
        description: JSON runs-on for test tiers and multi-threaded jobs
        value: ${{{{ jobs.pick.outputs.heavy }}}}
      target:
        description: the target's name
        value: ${{{{ jobs.pick.outputs.target }}}}

permissions: {{}}

jobs:
  pick:
    name: {ROUTER_JOB}
    runs-on: ${{{{ fromJSON(({is_fork}) && '{fork_light}' || vars.{VAR_LIGHT} || '{light}') }}}}
    timeout-minutes: 5
    outputs:
      light: ${{{{ steps.pick.outputs.light }}}}
      heavy: ${{{{ steps.pick.outputs.heavy }}}}
      target: ${{{{ steps.pick.outputs.target }}}}
    steps:
      - id: pick
        env:
          FORK: ${{{{ {is_fork} }}}}
          LIGHT: ${{{{ vars.{VAR_LIGHT} || '{light}' }}}}
          HEAVY: ${{{{ vars.{VAR_HEAVY} || '{heavy}' }}}}
          TARGET: ${{{{ vars.{VAR_TARGET} || '{first.name}' }}}}
        run: |
          if [ "$FORK" = true ]; then
            LIGHT='{fork_light}' HEAVY='{fork_heavy}' TARGET='{fork.name} (a fork never runs on a pool)'
          fi
          {{ echo "light=$LIGHT"; echo "heavy=$HEAVY"; echo "target=$TARGET"; }} >> "$GITHUB_OUTPUT"
          echo "Runs on: $TARGET" | tee -a "$GITHUB_STEP_SUMMARY"
"""


ACTIONS = {
    "checkout": "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1",
    "python": "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0",
    "cache": "actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9 # v6.1.0",
    "upload": "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2",
    "download": "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2",
}


def _start(narrow: bool) -> str:
    """The first steps of each job of the suite workflow: the checkout (only the factory's own files for the jobs that run
    nothing of the project: `plan` and `verify`), then Python from a cache keyed on the project's `.python-version`. GitHub's
    hosted images do not carry the interpreter the factory requires, so without the cache every job downloads it first
    (measured: 19 to 56 s each, for jobs whose own work is 5 s)."""
    a = ACTIONS
    sparse = """
        with:
          sparse-checkout: |
            .factory.toml
            ${{ inputs.factory }}
            ${{ inputs.python-version-file }}
          sparse-checkout-cone-mode: false""" if narrow else ""
    return f"""\
      - uses: {a['checkout']}{sparse}
      - id: pyver
        run: echo "version=$(tr -d '[:space:]' < "${{{{ inputs.python-version-file }}}}")" >> "$GITHUB_OUTPUT"
      - uses: {a['cache']}
        with:
          path: ${{{{ runner.tool_cache }}}}/Python/${{{{ steps.pyver.outputs.version }}}}.*
          key: toolcache-python-${{{{ runner.os }}}}-${{{{ runner.arch }}}}-${{{{ steps.pyver.outputs.version }}}}
      - uses: {a['python']}
        with:
          python-version-file: ${{{{ inputs.python-version-file }}}}
"""


def render_suite() -> str:
    """The reusable workflow that runs one `[ci.suites]` suite in shards (docs/designs/test-sharding.md): the same for every
    suite and project, so it names none. The suite's own facts (its setup, folder, budget) are read from `.factory.toml` by
    `factory ci shard`, never copied here."""
    a = ACTIONS
    return f"""\
# Generated by `factory ci init` from .factory.toml [ci.suites]; `factory ci check` fails when it differs. Do not edit.
#
# A test suite split across parallel jobs by measured time (docs/designs/test-sharding.md): `plan` (how many shards, from
# the last default-branch run's timings; none yet: the suite's ceiling), the shards, and `verify`, which proves they
# together ran every unit exactly once and keeps this run's timings for the next. Call it from a job named as the check:
#
#   engine:
#     name: Engine
#     needs: runner
#     uses: ./.github/workflows/factory-ci-suite.yml
#     with:
#       suite: engine
#       runner: ${{{{ needs.runner.outputs.heavy }}}}
#       light: ${{{{ needs.runner.outputs.light }}}}
name: Factory CI suite

on:
  workflow_call:
    inputs:
      suite:
        description: the suite's name in .factory.toml [ci.suites]
        required: true
        type: string
      runner:
        description: JSON runs-on for the shards (the router's heavy output)
        required: true
        type: string
      light:
        description: JSON runs-on for plan and verify (the router's light output)
        required: true
        type: string
      factory:
        description: where the factory's plugin is in the checkout
        required: false
        type: string
        default: plugins/factory
      python-version-file:
        required: false
        type: string
        default: .python-version

permissions:
  contents: read
  actions: read

jobs:
  plan:
    name: plan
    runs-on: ${{{{ fromJSON(inputs.light) }}}}
    outputs:
      count: ${{{{ steps.plan.outputs.count }}}}
      matrix: ${{{{ steps.plan.outputs.matrix }}}}
      timings: ${{{{ steps.plan.outputs.timings }}}}
    steps:
{_start(True)}      - id: plan
        env:
          GH_TOKEN: ${{{{ github.token }}}}
          SUITE: ${{{{ inputs.suite }}}}
          FACTORY: ${{{{ inputs.factory }}}}
          BRANCH: ${{{{ github.event.repository.default_branch }}}}
          CALLER: ${{{{ github.workflow_ref }}}}
        run: |
          set -euo pipefail
          # The last successful default-branch run's merged timings (none: a first run, or expired: a cold start).
          file="${{CALLER#*/.github/workflows/}}"; file="${{file%%@*}}"
          run=$(gh run list --workflow "$file" --branch "$BRANCH" --status success --limit 1 --json databaseId --jq '.[0].databaseId // empty' || true)
          mkdir -p prior
          if [ -n "$run" ]; then gh run download "$run" -n "timings-$SUITE" -D prior || true; fi
          args=(); [ -f prior/merged.json ] && args=(--timings prior/merged.json)
          export PYTHONPATH="$FACTORY"
          {{
            echo "count=$(python3 -m sfactory ci shard count "$SUITE" ${{args[@]+"${{args[@]}}"}})"
            echo "matrix=$(python3 -m sfactory ci shard count "$SUITE" ${{args[@]+"${{args[@]}}"}} --matrix)"
            echo "timings=$([ -f prior/merged.json ] && python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))))' prior/merged.json || echo '{{}}')"
          }} >> "$GITHUB_OUTPUT"

  shard:
    name: shard
    needs: plan
    runs-on: ${{{{ fromJSON(inputs.runner) }}}}
    strategy:
      fail-fast: false
      matrix: ${{{{ fromJSON(needs.plan.outputs.matrix) }}}}
    steps:
{_start(False)}      - name: Set up
        env:
          SUITE: ${{{{ inputs.suite }}}}
          FACTORY: ${{{{ inputs.factory }}}}
        run: |
          set -euo pipefail
          export PYTHONPATH="$FACTORY"
          python3 -m sfactory ci shard setup "$SUITE" | while IFS= read -r cmd; do echo "+ $cmd"; bash -ec "$cmd" || exit 1; done
      - name: Run shard ${{{{ matrix.shard }}}} of ${{{{ needs.plan.outputs.count }}}}
        env:
          SUITE: ${{{{ inputs.suite }}}}
          FACTORY: ${{{{ inputs.factory }}}}
          TIMINGS: ${{{{ needs.plan.outputs.timings }}}}
        run: |
          set -euo pipefail
          export PYTHONPATH="$FACTORY"
          printf '%s' "$TIMINGS" > "$RUNNER_TEMP/timings.json"
          python3 -m sfactory ci shard run "$SUITE" ${{{{ matrix.shard }}}} ${{{{ needs.plan.outputs.count }}}} --timings "$RUNNER_TEMP/timings.json" --out shard-out
      - uses: {a['upload']}
        if: ${{{{ !cancelled() }}}}
        with:
          name: shard-${{{{ inputs.suite }}}}-${{{{ matrix.shard }}}}
          path: shard-out
          if-no-files-found: ignore

  verify:
    name: verify
    needs: [plan, shard]
    if: ${{{{ !cancelled() }}}}
    runs-on: ${{{{ fromJSON(inputs.light) }}}}
    steps:
{_start(True)}      - uses: {a['download']}
        continue-on-error: true  # no shard left a file: the next step says so, which is better than this step's words
        with:
          pattern: shard-${{{{ inputs.suite }}}}-*
          path: shard-in
          merge-multiple: true
      - name: Every unit ran exactly once
        env:
          SUITE: ${{{{ inputs.suite }}}}
          FACTORY: ${{{{ inputs.factory }}}}
        run: |
          set -euo pipefail
          export PYTHONPATH="$FACTORY"
          mkdir -p shard-in merged
          python3 -m sfactory ci shard verify "$SUITE" shard-in --merge merged/merged.json
      - uses: {a['upload']}
        with:
          name: timings-${{{{ inputs.suite }}}}
          path: merged/merged.json
"""


def suite_problems(settings: CiSettings, files: dict[str, str]) -> list[str]:
    """Why a declared suite would not run in shards: the reusable workflow missing or edited, or a suite no job calls."""
    if not settings.suites:
        return []
    problems = []
    have = files.get(SUITE_PATH)
    if have is None:
        problems.append(f"{SUITE_PATH} is missing (factory ci init writes it)")
    elif have != render_suite():
        problems.append(f"{SUITE_PATH} differs from what it should be (factory ci init rewrites it)")
    callers = "\n".join(text for path, text in files.items() if path != SUITE_PATH)
    for name in settings.suites:
        if not re.search(r"uses:\s*\./" + re.escape(SUITE_PATH) + r"[\s\S]*?suite:\s*" + re.escape(name) + r"\b", callers):
            problems.append(f"no job calls {SUITE_PATH} with suite: {name} (the suite is declared in [ci.suites.{name}])")
    return problems


def push_branches(text: str) -> list[str] | None:
    """The branch filters of a workflow's `on: push:` trigger: None when it has no push trigger, [] when a push to any
    branch starts it. Read by indentation, as GitHub's own short and long forms write it."""
    lines = [line for line in (re.sub(r"(^|\s)#.*$", "", raw).rstrip() for raw in text.splitlines()) if line.strip()]
    on = next((i for i, line in enumerate(lines) if re.match(r"^(on|\"on\"|'on'):", line)), None)
    if on is None:
        return None
    short = lines[on].split(":", 1)[1].strip()
    if short:  # on: push  |  on: [push, pull_request]
        return [] if "push" in re.findall(r"[\w-]+", short) else None
    block = []
    for line in lines[on + 1:]:
        if not line.startswith((" ", "\t")):
            break
        block.append(line)
    push = next((i for i, line in enumerate(block) if line.strip().split(":", 1)[0] == "push"), None)
    if push is None:
        return None
    depth = len(block[push]) - len(block[push].lstrip())
    inner = []
    for line in block[push + 1:]:
        if len(line) - len(line.lstrip()) <= depth:
            break
        inner.append(line)
    found = next((i for i, line in enumerate(inner) if line.strip().startswith("branches:")), None)
    if found is None:
        return []
    listed = inner[found].split(":", 1)[1].strip()
    if listed:
        return [b.strip().strip("'\"") for b in listed.strip("[]").split(",") if b.strip()]
    return [line.strip()[1:].strip().strip("'\"") for line in inner[found + 1:] if line.strip().startswith("-")]


# What every workflow a pull request starts carries, at its top level: a new push to a pull request cancels that pull
# request's runs still going (they judge a head nobody reads any more). A push is a group per branch that never
# cancels: a run that started finishes, and of the pushes waiting behind it only the newest runs (GitHub replaces a
# waiting run with a newer one), because the newest commit's run tests everything before it. Nothing reads a verdict
# on every commit of the default branch: a release ships the newest that passed (deploy/releases.py) and the lane
# reads the newest base commit CI has a verdict on (merge/github.py `base_ci`); a commit whose run was replaced has
# none. Each lane candidate is a branch of its own (lane/<n>), so each is tested. A reusable workflow (the router, a
# suite) sets none: its caller's group covers it.
CONCURRENCY = """concurrency:
  group: ${{ github.workflow }}-${{ github.event_name == 'pull_request' && format('pr-{0}', github.event.pull_request.number) || github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
"""


def on_events(text: str) -> set[str]:
    """The events a workflow's `on:` names, in GitHub's short (`on: [push, pull_request]`) or long form."""
    lines = [line for line in (re.sub(r"(^|\s)#.*$", "", raw).rstrip() for raw in text.splitlines()) if line.strip()]
    on = next((i for i, line in enumerate(lines) if re.match(r"^(on|\"on\"|'on'):", line)), None)
    if on is None:
        return set()
    short = lines[on].split(":", 1)[1].strip()
    if short:
        return set(re.findall(r"[\w-]+", short))
    block = []
    for line in lines[on + 1:]:
        if not line.startswith((" ", "\t")):
            break
        block.append(line)
    depth = min((len(line) - len(line.lstrip()) for line in block), default=0)
    return {line.strip().split(":", 1)[0] for line in block if len(line) - len(line.lstrip()) == depth}


def concurrency_problems(files: dict[str, str]) -> list[str]:
    """A workflow a pull request starts without the factory's concurrency (CONCURRENCY, word for word), an older one
    included: a push to a pull request would leave its older runs going, or every push to a branch would queue a run
    of its own, and CI would test heads nobody reads."""
    return [f"{path} runs on pull requests without the factory's concurrency, word for word: older runs would go on "
            f"testing heads nobody reads. Put at its top level, in place of any concurrency it has:\n{CONCURRENCY}"
            for path, text in sorted(files.items())
            if "pull_request" in on_events(text) and CONCURRENCY not in text]


def branch_problems(files: dict[str, str], branch: str) -> list[str]:
    """No workflow that a push to `branch` starts: the lane's candidates would wait for checks that never come."""
    from ..merge.decide import glob_regex

    for text in files.values():
        filters = push_branches(text)
        if filters is not None and (not filters or any(glob_regex(f).match(branch) for f in filters
                                                         if not f.startswith("!"))):
            return []
    return [f"no workflow runs on a push to {branch.rpartition('/')[0]}/…, where the lane tests a change before it "
            f"lands: add '{branch.rpartition('/')[0]}/**' to the push branches of the workflow that runs the gate check"]


def router_problems(settings: CiSettings, files: dict[str, str]) -> list[str]:
    """Why the project's jobs would not follow the routing state: the router missing or edited, or a job that names
    its runner itself (it would stay behind when CI moves)."""
    problems = []
    want = render_router(settings)
    have = files.get(ROUTER_PATH)
    if have is None:
        problems.append(f"{ROUTER_PATH} is missing (factory ci init writes it)")
    elif have != want:
        problems.append(f"{ROUTER_PATH} differs from what .factory.toml [ci] gives (factory ci init rewrites it)")
    callers = [p for p in files if p != ROUTER_PATH]
    if not any("uses: ./" + ROUTER_PATH in files[p] for p in callers):
        problems.append(f"no workflow calls the router (a job `uses: ./{ROUTER_PATH}`)")
    for path in sorted(callers):
        for n, line in enumerate(files[path].splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            m = RUNS_ON.match(line)
            if m and "needs." not in m.group(1) and "inputs." not in m.group(1):
                problems.append(f"{path}:{n} names its runner itself ({m.group(1).strip()}): it would not move "
                                "with CI; use the router's light or heavy output")
    return problems
