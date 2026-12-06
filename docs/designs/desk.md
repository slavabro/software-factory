# F-25 design: the Factory Desk (management dashboard)

One page on the home machine: the factory's admin panel. The principal sees the factory's health and what it can do,
registers projects, designs each project's SDLC ([sdlc.md](sdlc.md)), and turns things on and off without a
terminal. The day-to-day work (tasks in flight, PRs waiting, agents' questions) is not here: each developer handles
it in their own tool (D-13). Mockup (interactive, sample data marked): https://claude.ai/artifact/DEoZ3SSHqqgNo5y21Ur5Vc

Not real time: pages read fresh on load and the principal reloads; nothing polls or streams. *(Superseded by
[platform.md](platform.md) §5: readings with their age, and live regions; and by [fleet.md](fleet.md) §4 for where
the Desk listens and which Host it accepts.)*

## What it shows and does

| Area | Shows | Actions |
|------|-------|---------|
| Header | engine health in words (running / stopped / degraded) and the current build; link to Temporal's UI | — |
| Spend | the spend switch (`engine.toml` `unattended`) and, once F-33 lands, budgets near or over their limit | turn the switch on / off |
| Inbox (`/inbox`, in the nav) | the decisions flow runs wait for (human steps), oldest first, with one-click answers; why a trusted step asks again; what was answered from the Desk, the CLI or the API in the last 7 days (the action log). The Overview shows the oldest of them in its Waiting for you window, answered the same way, and every "waits for you" link opens the Inbox (D-19, amended 2026-12-05) | answer; trust it… |
| Needs you | a repo the engine can't read (its settings or flows refused, its checkout gone, not opted in), in the reader's words and with what to do; flows whose schedule is paused waiting for their first run, or after three failed runs in a row (with the note); budgets over their limit | run once now…, resume |
| Projects | each repo in `engine.toml`: why it can't be read, first, when it can't; its flows ("none yet" when it has none, "not read" while it can't be read); main's CI; open factory PRs; its flows' schedules (paused, or the next run; kept and shown while it can't be read) | open a flow; add a flow; add a repo; remove a repo |
| Flow (per process) | the process as its building blocks; a block opens on one sentence (what runs, on what, for how long), then parts that each show one fact closed: settings (open), the skill (its whole SKILL.md on its own page), what it's asked, the checks around it, spend, recent runs. Flow settings closed to one line: schedules, cost cap, time budget, where it runs, what its agents may use | any setting a person controls (`ops.step_fields`, `ops.flow_fields`): model, context, time budget, instructions, name; a check's failure handling; how a human step asks; add or remove a check; the flow's schedule, cost cap, time budget and where it runs. Every change goes into the flow's draft: settings, checks, and its structure (**Add a step** from a grouped, filterable picker; move a step earlier, later or to another stage; remove it; rename, start or join stages). The page shows the draft applied, with each change marked and undoable; **Review and open the PR…** shows before → after and opens one PR (`ops.add_to_draft`, `publish_draft`; drafts are lists of `sfactory/flow.py` ops in `<state>/drafts/`, replayed on what is merged). Stop trusting and pause / resume act at once |
| Runs | every project's flow runs from the run log: task, flow, result as a word and a shape, where it ran and what started it; each run's steps, spend and log | — |
| Engine | server, workers per build (current, draining), time zone, the running build's commit next to the source checkout's HEAD; upkeep: leftover test servers the engine stopped in the last day, or could not stop (shape and word) | deploy the checkout's HEAD |
| Costs | — (F-33 owns it) | link to `factory cost page` |

Semantics the page states where the button is:

- **Spend switch off** stops runs that have not started; a session already running finishes. **Run once now** while the
  switch is off asks first, because the run would only stop at once.
- **Needs you** comes from current state (a repo's read, a schedule's pause and its note), not from history, so it
  empties when things are fixed.
- **Remove a repo** deletes its schedules (reconcile) and lists the runs still open; they finish, nothing new starts.
  **Add a repo** requires a `.factory.toml` on its default branch, then reconciles (new schedules start paused).

Out of scope: a cost view of its own (F-33's page); anything a product's own dashboards show; the day-to-day work
(D-13: F-26 removes the open factory PRs from Projects, and Needs you keeps only admin items). Designing each
project's processes from building blocks, their triggers and events, and its gates (team schedules included, which
leave `.factory.toml`) is [sdlc.md](sdlc.md)'s (D-6, D-10).

## How it is built

### Foundations first (build order step 0)

The review of this design found that the actions have no callable owner yet. They are built first and the CLI moves
onto them, so the desk and the CLI share one owner per action:

- **`engine/engine/ops.py`**: the engine's operations as functions that return dataclasses and print nothing:
  `snapshot() -> EngineSnapshot` (schedules, each repo's flow schedules, builds, settings), `pause(schedule_id,
  note)`, `resume(schedule_id, note)`, `run_flow(repo, process)`, `set_unattended(on)`, `add_repo(path)`,
  `remove_repo(path)`; runs come from the run log. `engine.cli` keeps only argument parsing and formatting. Schedules come from their IDs and
  each repo's already-fetched `origin/<default>` ref; a read never runs `git fetch` (only an action does).
- **One settings writer** in `sfactory/engine.py`. It sits on the stdlib side so install can use it too. It can add or
  remove a repo and set a key, and writes atomically (temp file, then rename). It does not keep comments: the file is
  machine-written, and the reference lives in `engine/engine/settings.py`. `write_settings` goes, and install, the CLI
  and the desk all call this writer. Keys only a person sets (`listen`, `public_url`, `network_encrypts`, `machine`; fleet.md §4): every
  build refuses keys it doesn't know, so nothing the factory writes by itself adds a key while older builds still run.
  Machine state that isn't a setting (`current`, `source`) lives in the share dir, next to the builds.
- **One action log**: `state/actions.jsonl`, one line per change (time, who: `cli` or `desk`, action, target,
  before → after). Written by `ops`, so the CLI's changes are logged too.
- **One owner for status words and shapes**: the done / interrupted / failed / skipped / paused / over-limit words, their
  shapes and the stylesheet live in one sfactory module, shared with F-33's cost page rather than a second copy.

### The desk itself

- **`engine/engine/desk/`**: a standard-library `ThreadingHTTPServer` that renders HTML on the server, with one
  asyncio loop in a background thread holding the Temporal client (requests use `run_coroutine_threadsafe`). There is
  no JSON API and no JS framework. Changes are HTML forms posted to `/act/<action>` and then redirected
  (post-redirect-get) to a page that reads the result back from the engine. Spend on, run now, deploy and remove a
  repo confirm once, on a server-rendered page (`/confirm`, a GET that changes nothing), so CSP needs no script. No new dependency: the engine's lockfile is part of the Build ID, so a web stack
  would sit in every worker and redeploy them on each bump.
- **Its own service**, `com.software-factory.engine.desk` (launchd / systemd user unit), one label that always runs the
  `current` build. `deploy()` restarts it on the new build right after set-current and before `retire()`, so a build
  is never deleted from under it. `start`, `stop` and `status` include it; the worker loops (`installed_builds`,
  `stop_worker`) skip it. It gets the worker's PATH so `gh` is found, restarts when it crashes, and logs to
  `desk.log` in the state dir. It is restarted only when its service file would change (a new build, a new PATH).
  Its systemd unit uses `KillMode=mixed`, as the worker's. The upgrade the desk starts must outlive the desk's
  restart, so it is never in the desk's reach: on systemd it runs as a transient unit of its own (`systemd-run
  --user --unit factory-deploy-<id> --collect`, outside the desk's control group); under launchd, in a session of
  its own, outside the desk's process group, which is what launchd stops. launchd's `bootout` returns before the
  job is gone, so a restart waits for the label to go (bounded) and retries `bootstrap`; a desk that still does not
  start is said in words and the deploy goes on to retire and reconcile.
  Under systemd without a desktop session, `gh`'s keyring may be locked: the desk then shows CI as unknown with the
  reason.
- **Reads**: Temporal live (cheap and local); `engine.toml`, notebooks, logs and the run log from disk. A page never
  waits for a slow read it has made before (`desk/kept.py`): `gh` (CI, PRs; 10 minutes), each flow's usage (every
  transcript, the slow part of its spend; 2 minutes) and the costs view are kept, and a stale one is read again behind
  the page; the desk makes them all as it starts. Spend is worked out from a flow's usage for any shape of it, so a
  change to a draft never reads transcripts; a committed flow is extracted once per commit (`flow.at_ref`). When a
  read fails, the page keeps the last value with its age, or shows "unknown" plus the reason, and never fails.
- **Buttons say they are working**: a change, once sent, shows "Working…" (or what it does, "Opening the PR…") and
  can't be sent twice.

- **Panels** (the data-presentation skill's "Layout and interaction"): a block links to `#step-<id>`, and its panel is
  an `<aside class="drawer">` that slides in while the address points at it (CSS `:target`): no script needed, and a
  confirm page's way back (`…#step-<id>`) reopens it. `/desk.js`, served by the desk (so the CSP allows it), only adds
  Esc to close and focus into the panel; every page works without it.

### Deploy from the desk

`factory engine upgrade` snapshots the checkout it runs from. A frozen build is not a checkout, so the desk can't call
`deploy()` itself. Instead:

- `deploy()` records **`source`** next to `current` in the share dir (`~/.local/share/software-factory/engine/source`)
  once the new build is current: the main worktree of the checkout it ran from (never a linked worktree such as an
  agent's). Every build also records the commit it was made from (a `COMMIT` file written by `snapshot()`).
- The Engine panel shows "running build X from commit A; source checkout `~/Dev/software-factory` at B (branch b)".
  When they differ, it offers **Deploy**. The desk never pulls or switches branches in the checkout: that checkout
  belongs to the principal, and the desk deploys exactly what the CLI would.
- Deploy runs `<source>/home/bin/factory engine upgrade` as a detached process (its own session, stdin closed) with
  its output in `state/deploys/<time>.log`, then redirects to a page that shows that log by its ID (the UTC start
  time), never a path. Because the upgrade restarts the desk itself, the upgrade must not be the desk's child. It
  runs under `sh`, which appends the upgrade's exit status to the log, so a desk started after the restart still
  says whether it worked; `<time>.json` keeps what it was started with and when. Whether it still runs is decided
  by the deploy lock, never by a stored pid (a reboot can hand it to another process): the newest deploy without
  an exit status runs while the lock is held, or in its first minute, before the upgrade has taken the lock.
  Whether the lock is held is asked with a non-blocking shared `flock` that is let go at once (no `flock(1)`,
  which macOS lacks); the deploy lock waits two seconds for such a probe before it refuses. A second deploy while one is running is refused, with a lock file
  shared with the CLI (`install`, `upgrade`, `start` and `stop` all take it). The desk reads who holds it without
  taking it, so asking never fails a real deploy.

### Safety

The desk can spend money and deploy, so:

- It binds to 127.0.0.1 and answers only `Host: localhost:<port>` or `127.0.0.1:<port>`, which defeats DNS
  rebinding.
- **Token.** A random token lives in a 0600 file under `~/.config/software-factory` (a looser mode is set back to
  0600). Only the desk's startup and `factory engine desk` make it; a request never does. `factory engine desk`
  prints the sign-in link with the token (`--open` opens it); `factory engine status` prints only the desk's address
  and whether the desk answers there (it recognises the desk by its `X-Factory-Desk` header, so another program on
  the port is reported as such). The first visit trades the token for an HttpOnly, SameSite=Strict cookie and
  redirects to a URL without it. The cookie holds HMAC(token, "desk-cookie"), never the token. Every request, reads
  included, needs the cookie, because pages show repo paths, summaries and logs. The Cookie header is parsed by
  hand, so another localhost app's malformed cookie can't hide the desk's.
- **Every POST** must also carry a form token and an `Origin` that equals the desk's own exactly: scheme, host and
  port (`http://localhost:<port>` or `http://127.0.0.1:<port>`), because SameSite treats every port on localhost as
  the same site. The desk sends no CORS headers and serves CSP `default-src 'self'`. Its `Referrer-Policy` is
  `same-origin`, not `no-referrer`: under `no-referrer` browsers send `Origin: null` even on a same-origin form
  POST, so every change would be refused; `same-origin` still keeps the Referer (and a `?token=`) from other sites.
- **Untrusted text.** Agent-written text (summaries, failure notes, logs) comes from agents that read untrusted PR
  text, so all of it is escaped. A run's log is served by its run in the run log, never by a client-given path.
- **What it can't promise.** Temporal's own frontend (7243) and UI (8243) take connections from any local process
  without auth. The desk does not make the machine safe from other local users, and the doc says so. Cookies are
  not scoped by port, so every other app served on localhost receives the desk's cookie (the derived value, not
  the token), and SameSite=Strict does not separate one localhost port from another. The sign-in link with
  `?token=` stays in the browser's history.
- **Other devices (F-06)** need real authentication and TLS. That will get its own design; it is not a setting.

## Build order

0. **Foundations:** `ops` (with the CLI moved onto it), the settings writer, the action log, `COMMIT` per build,
   and the shared status words and stylesheet (taken from F-33's page if #26 has landed, else made here and
   reused by it).
1. **Read-only views:** overview, projects, flows, runs and engine, all from the real sources.
2. **Actions:** the spend switch, pause / resume, run now, add / remove repo and deploy, with confirmation and the
   action log.
3. **Service:** `factory engine install` / `upgrade` / `start` / `stop` manage the desk's service; `status` says whether
   it is up.

## Tests

- **The ops layer** runs against the local test server that `test_server.py` already starts. Each action's effect is
  checked through `snapshot()`, the read the CLI uses too.
- **Rendering:** each state shows a word and a shape. A summary containing `<script>` renders escaped. There are no
  whole-page snapshots, which would break on every wording change.
- **Security:** a wrong Host is refused, as are a request without the cookie, a cross-origin POST and a POST without
  the form token.
- **Links** (`engine/tests/test_desk_links.py`): a crawl from the Overview, on a real local engine with a run waiting
  for a decision, follows every link, GET form and redirect, and fails on a page that doesn't answer 200, a
  `#fragment` its page doesn't have, a link that lands on the Overview without being meant to, and a nav item that
  doesn't open its own page. A refused change offers the way back to the page it was sent from (its same-origin
  Referer), never the Overview by default.
- **Deploy:** the desk service is restarted onto the new build before `retire()`. A second deploy is refused while
  one runs.
