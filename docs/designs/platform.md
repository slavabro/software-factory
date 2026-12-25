# One service, three faces: the API, the CLI and the Desk, on live readings

Asked by the principal on 2026-12-05: "in the UI we reuse some central framework for everything like probing live
data … follow best practices and we'll have API and CLI for everything". This is the base [fleet.md](fleet.md) and
[deployments.md](deployments.md) stand on, and it changes how every existing Desk page reads and acts.

## 1. What is there today

- `engine/ops.py` is already the one place that acts. The CLI and the Desk both call it, and every change is logged
  with who made it (`state/actions.jsonl`, `Who = "cli" | "desk" | "engine"`).
- There is **no API**. Anything that isn't the CLI or the Desk can only read files or shell out.
- The CLI acts **only on the machine it runs on**.
- Reads are kept by `desk/kept.py`, but only in the Desk's memory. A reading doesn't say where it came from, a page
  shows its age only if that page builds it in, and nothing is watched while no page is open.
- Pages are "not real time" (desk.md); a page is as old as its load.
- Each command decides its own `--json` shape (CI, cost).

## 2. The layers

```
 model      sfactory/…            plain types and rules, no I/O (CI's model, deploy's, the registry's)
 providers  sfactory/…/providers  I/O behind interfaces: GitHub, health probes, Temporal, a machine's reports
 readings   engine/readings       every read goes through here: stored, refreshed, stamped with source and age
 service    engine/ops            the only place that acts: checked, previewed, logged with who
 faces      api · cli · desk      each a thin translation of the service, and none of them reads or acts any other way
```

- **The faces share their view types.** Each thing the service returns (a project, an instance, a CI snapshot, a
  rollout) is a frozen dataclass with one `to_json()`. The API returns that JSON, `factory … --json` prints the same
  JSON, and the Desk renders HTML from the same objects. The three can't disagree, because they don't have three
  sources.
- **Everything has all three faces.** One table (`engine/api.py`) lists every read and every action
  once: its path, its service function, its CLI command, its scope, and whether it previews first. A test fails when
  a service action has no route, a route has no CLI command, or a Desk form posts to an action that isn't in the
  table.

## 3. The API (`/api/v1`)

- **Where it runs:** on the control plane, in the same server as the Desk, on `listen` and `public_url` (fleet.md
  §4). It is the only door to the control plane, and Temporal and the state files stay on loopback. It is built on
  the standard library, like the Desk.
- **Ids:** one canonical id per thing, used in paths, JSON and the CLI: `owner/repo` for projects,
  `owner/repo/environment/instance` for instances, a machine's id, a run's id. Paths spell them out
  (`/api/v1/projects/slavabro/FamilyOffice/environments/production/instances/default`).
- **Resources:** `projects`, `machines`, `environments` and `instances` under a project, `releases`, `rollouts`,
  `ci`, `flows`, `runs`, `decisions`, `costs`, `actions`, `readings`, `engine`.
- **Reads:** `GET` returns `{"api": 1, "data": …}`. A live value in it is a reading: `{"value": …, "reading":
  {"source", "read_at", "age_seconds", "stale", "error"}}`, so every fact comes with where it came from and its age.
- **Actions:**
  - `POST …/<action>/preview` returns the change as before → after, the same thing the Desk's confirm pages show.
  - `POST …/<action>` does it and returns the state read back.
  - An action may carry an `Idempotency-Key`, claimed before it acts and kept for a day with its answer (each token's
    own keys): a retry gets the same answer and never acts twice; the same key for another request is refused; a 5xx
    is not kept, so a retry after the engine was down acts.
  - A refusal is `{"error": {"code": …, "message": …}}` with a 4xx status, worded for a reader.
- **Auth:** `Authorization: Bearer <token>`.
  - Tokens are issued by the control plane, stored only as hashes, each with a name and a scope:
    - `read`;
    - `act` (read plus actions);
    - `machine`: only its own reports and work.
  - They are listed and revoked from the CLI and the Desk.
  - `Who` becomes a principal id: `desk`, `token:<name>`, `machine:<id>`, `engine`. Every action logs it.
  - The Desk keeps its cookie (`Secure` when `public_url` is `https`), its Host, Origin and form-token checks.
- **Deferred, with no debt:** a generated OpenAPI document. The route table already holds everything it needs, and it
  is added when a client outside this repository first needs it.

## 4. The CLI

- **One CLI, any machine.** On the control plane, `factory …` calls the service in process. Anywhere else it calls
  the API at `control_plane_url` with that machine's token. Commands, output and `--json` are the same either way; a
  test runs commands both ways and compares the output.
- Commands come from the route table, so a new action is in the CLI as soon as it is in the table.
- Commands that only make sense on one machine (`factory engine install`, `factory fleet join`) stay local and say
  so.

## 5. Readings: one way to read anything live

A **reading** is a value plus where it came from, when it was read, and why the last try failed (if it did).

- **One store,** `state/readings.db` (SQLite) on the control plane. It survives restarts, so "silent for 2 days" is
  known after a reboot. Each key keeps its latest reading; short histories (health, load) are kept for a week for
  sparklines.
- **A reader is declared once,** in one table (`engine/readings.py` `READERS`):
  - its key pattern (`instance.health:<id>`, `machine.report:<id>`, `ci.snapshot:<project>`, `github.prs:<project>`);
  - its fetch function, or "reported" for facts that machines push;
  - `fresh` (seconds until it is read again, after a failure too; engine.toml `[readings."<kind>"] fresh_seconds`
    overrides it); a page calls it stale once its refresh has not come back within the liveness bound after that
    (`heartbeat_timeout_seconds`), no number of its own. A person tries a failed read again at once
    (`reading-again`).

  Freshness lives with the reader, never in a page.
- **Watched readers** must stay current while nobody looks: instance health, machine silence, CI control. They are
  run by **one watcher loop** in the control plane's API service, not by a Temporal schedule per instance, which
  would fill Temporal's history. The loop reads every watched key when it is due, a few at a time, and writes the
  store. CI control keeps its engine schedule, because it acts.
- **On-demand readers** are everything else: read when a face asks, kept for `fresh` seconds, refreshed behind the
  page, as `Kept` does today. `desk/kept.py` becomes this, so there is one mechanism.
- **What every reading guarantees:**
  - no face waits a set time for a read: a key of the factory's own record (`local`) with no current value is read
    before the page, to the read's end (a person sees what they did); any other is read behind the page, which says
    it is being read and asks again when a read ends (`Readings.settle`, the Desk's `/settled`), never on a timer (the
    CLI ends with its answer, so it waits for each read: `Readings(background=False)`);
  - only one read per key runs at a time, and a change that lands while it runs makes it read again;
  - a failure keeps the last good value with the reason;
  - a value not read yet is shown as being read, or as why it couldn't be: never as none, zero or a healthy state;
  - every value carries its source and age.
- **Probes are readers.** The health probe is one generic reader configured by the product (URL, expected status,
  where in the JSON the parts are, timeout, which machine probes it). When the prober isn't the control plane, it is
  that machine's work, pulled through the API. No product's health format is in factory code.

**Feeds: push, pull and reconcile.** Polling alone is not the best practice; it is the fallback. The practice for
keeping a copy of another system current is **push, with pull to reconcile**: the system calls back when something
changes (a webhook), and a periodic read catches what a callback lost, delayed or reordered, since callbacks are
delivered at least once and in no promised order. Pull alone is right only where nothing can call in, as on a home
machine with no public address (D-36).

A **feed** is how a reading learns of changes from any outside source (a tracker's tasks, GitHub's PRs and CI runs,
deployments), declared with its reader. Asked by the principal on 2026-12-05 ("is it best practice? … part of some
general mechanism"), designed with the backlog ([backlog.md](backlog.md)):

| Part | What it does |
|---|---|
| **pull** | the provider's `changes(since)` on an interval, from an opaque cursor kept with the reading |
| **push** | a webhook route on the API (`/api/v1/hooks/<provider>`), its signature checked, which applies the change or marks the reading due now (a feed kind's `stale` names the readings an event changed: the read it pushes reads them again, never a kept value behind the event); on only when the control plane has a public URL ([fleet.md](fleet.md) §4) |
| **reconcile** | a full read on a slower interval, which corrects whatever push and pull missed; it reads everything the feed keeps again |
| **delivery** | every change has a stable id; applying one twice changes nothing; events fire once (as `sfactory/events.py` does today) |

- **Configurable, in one place:** each kind of feed declares its defaults (tasks from GitHub Issues: pull every 60 s
  with conditional requests, so an unchanged answer costs no rate limit; reconcile hourly; delivery: pull every 60 s).
  The control plane's settings override them per feed (`[feeds."<subject>/<kind>"]`) or for all of a subject's feeds
  (`[feeds."<subject>"]`), key by key; they are shown and changed on the Desk, the CLI (`factory engine feeds`) and
  the API (`feeds`, `feed-set`, `feed-read`) like any setting, and logged. A project's repo never holds them: how
  often to look is the installation's concern, not the rulebook's.
- **Built (`engine/feeds.py`, `feedkinds.py`, `hooks.py`):** one `FeedWorkflow` per feed, `feed/<subject>/<kind>`
  (a subject is a project, or the machine), whatever it keeps. A **kind** is declared once with its words, defaults,
  the subjects it exists for, how it reads and which webhook events concern it; a new source of change is one
  `register(Kind(...))`, and every face already knows it. Kinds today: `tasks` (a project's tracker) and `delivery`
  (the machine's: what ships next into every product, and production's changes). **Push** is the signed route
  `POST /api/v1/hooks/<provider>` (GitHub first; the proof is the signature, constant-time, never a token): it only
  tells the feeds the event concerns to read now, so a forged, replayed or reordered delivery can at worst cause a
  read that was due anyway. It is on only when a secret exists (`factory engine hooks new-secret`) and `public_url` is
  an address a provider can reach; otherwise the route answers 404 and every feed is pull only, with the reason on the
  Desk (D-36).
- **Run in Temporal:** a feed is a `FeedWorkflow`, one per project and source (an entity workflow that waits for a
  push signal or its pull timer, writes the projection and the cursor in one transaction, and continues as new to
  keep its history small), so it is durable, visible and retried like every flow, without a workflow per reading.
  Designed with the backlog ([backlog.md](backlog.md) §6).
- **Seen on the Desk:** each feed's mode (push and pull, or pull only, and why), its intervals, its last read and its
  age: the Engine page's Feeds part, and `factory engine feeds`.
- **One mechanism for all:** a project's tasks and delivery are feeds. GitHub's PR and CI events
  (`sfactory/events.py`, poll only today) move onto the same feeds, so a flow's `event:` triggers learn of changes the
  same way. Delivery is one feed for the machine that reads every product in one turn; one per product is the same
  mechanism with more subjects, and needs only `subjects` to list them.

**On the Desk:**

- **Ages:** a reading's age is shown by the design system: beside a value by `ui.reading`, once for a section by
  `ui.as_of`, and in a list's finding line by `ui.read_note`. Each says when it was read, says "stale" past `stale`,
  and gives the reason when the last try failed. No page computes an age itself.
- **Live regions:**
  - A read-only region of a page (`ui.live`: a finding, a table; never a form or a button, so nothing moves under a
    click) is kept current by one small script (`desk.js`) while the page is visible. It may hold view-only state
    (disclosures, folded groups), which the script keeps as the reader left it.
  - The script reads the page again, sending its last ETag (`If-None-Match`), as often as the freshest reader on it
    (`readings.every`), sooner while one is being read for the first time (5 s), and puts each region's new HTML in
    place; the region's new interval applies from then on. A page is rendered from kept readings, so reading
    it again costs a render, not a read; an unchanged page is a 304.
  - One refresh at a time; it backs off when the Desk doesn't answer and pauses while the tab is hidden. A region
    holding the focus is left alone (and the page is asked for again next time), unless the focus is on a group's
    fold, which gets it back.
  - `factory:updated` fires on the document after each refresh, for a script that works on what a region holds (the
    list's search narrows the new rows).
  - Every page still works without JavaScript.
- desk.md's "not real time" and its `localhost`-only Host check are superseded by this document and fleet.md §4.

## 6. Build order (for all three designs)

Each step is one or more PRs, each landing with its own review and green CI.

1. **Identity** (fleet.md), built 2026-12-05:
   - a project is its repository (#94): every record, schedule and link keyed by `owner/repo`;
   - the registry of machines and roles; the control plane is the machine holding it;
   - `engine.toml` gains `machine`, `listen`, `public_url` and `network_encrypts`. Their defaults are what one
     machine needs, so none is written by itself and an older build still draining never meets an unknown key.
     `repos` stays the checkouts on this machine, and `time_zone` the company's;
   - pages that name the machine instead of "this machine". Records are stamped with their machine when they leave
     it (the factory agent's reports, step 4).
2. **Readings**, built 2026-12-05:
   - `engine/readings.py`: the readers table (source, fresh, stale, retry, declared once), `Reading` with its age
     and staleness, `Stamped` for a source that keeps its own time; `desk/kept.py` folded in;
   - `ui.reading` (a value with how current it is; quiet in tables), `ui.as_of` (once per section), `ui.live`
     (a read-only region kept current by desk.js, unchanged pages answered with 304);
   - every Desk read on readers: GitHub, CI, flow spend, costs.

   The persisted store and the watcher loop arrive with their first watched reader (machines' reports, step 4,
   the first user of `Stamped`; instances' health, step 5): nothing is built before something needs it.
3. **The API:**
   - the route table, view types with `to_json`, tokens and scopes, preview and act, idempotency;
   - every existing read and action on it (projects, flows, runs, decisions, CI, costs, engine);
   - the coverage test.
4. **The CLI through the API** from any machine, joining, the factory agent and the Fleet page (fleet.md §5), built
   2026-12-05:
   - `factory engine fleet code` (or the Fleet page) makes a one-time join code (15 min); on the new machine
     `factory fleet join URL --as ID --code CODE` registers it, keeps its own `machine` token (0600) and installs
     its agent's service; the control plane's Desk reports on itself;
   - `factory fleet report|agent`: a machine's report (system, cores, memory, load, factory version) through the API,
     every minute, as itself only; the registry keeps it with its time, and past the reader's `stale` it is silent;
   - `factory fleet login|get|do`: the CLI on any joined machine, through the API, with a person's token;
   - the Fleet page: every machine, its roles (changed in its row), load, factory version and last report.
5. **Production, read-only** (deployments.md), built 2026-12-05: `sfactory/deploy` (settings, model, records:
   `github-deployments` and `factory-engine`, health probes), `engine/production.py` on readings (`deploy.record`,
   `instance.health`), the Production pages, `ui.progress` shared by CI and rollouts, reads `/production` and
   `/projects/{project}/production`. Health is probed from the control plane; probing from another machine waits for
   its first need.
   - the model with environments, instances, places, services and waves;
   - `[deploy]` and its validator;
   - the GitHub Deployments record;
   - health probes;
   - the Production page;
   - `ui.progress` for every kind of run.
6. **Production actions**, built 2026-12-05 (the factory side): `Record.request`, `paused` and `set_paused`
   (GitHub Deployments: a deployment per request, followed by its id; the paused state the environment's variable
   `FACTORY_DEPLOY_PAUSED`, which the deployer reads before every rollout and sets for its own pauses); actions
   production-deploy (a `RolloutWorkflow` per environment: waves, each after the last stayed healthy for its soak; it
   stops, saying why, on a failure, a pause or a rollback by hand), production-approve (a later wave whose instance
   asks), production-rollback, production-pause and production-resume, each previewed; the Desk's buttons in each
   instance's row, and each environment's rollout as it goes. FamilyOffice's deployer reports each step and owns its
   pause on the record.
7. **Continuous delivery**, built 2026-12-06: one CD flow for every product (deployments.md §4). The delivery policy
   is one registry (`deploy/policy.py`: what becomes a release, each environment's gate, bake time and replay check,
   each with its words) that the reader, the writer, the Desk's form, the API and the docs all use; delivery control
   on the engine every minute ships each release whose gate lets it; the Desk shows each environment's next release
   and changes the policy through a before → after preview and a PR. Every deployer acts on the deployments it is
   sent (FamilyOffice's too); the `deployer` setting and the GitHub App are gone.

   Then FamilyOffice's own changes: build once, releases as tags.

## Decided here (D-37, for the principal to confirm)

- **One service layer, three faces, one route table,** with a test that every action has an API route, a CLI command
  and a Desk form where one exists.
- **The API is the control plane's only door,** with scoped, named, hashed tokens. Temporal stays on loopback.
- **Every read is a reading** with its source and age, in one store. Watched readers run in one watcher loop. The
  Desk shows every reading through one component and keeps regions live by polling the API.
