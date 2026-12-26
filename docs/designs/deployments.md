# Production: what runs where, for every product (F-19, F-65)

Builds on [fleet.md](fleet.md) (machines, identity) and [platform.md](platform.md) (service, API, readings). Asked
by the principal on 2026-12-05: "i want to see the production, where each production is running … future proof as
deployments would move and we'll have configuration of production", then "rethink a good production system from
first principles", then "same project might run in multiple environments and multiple production instances".
Mockup: [deployments-mockup.html](deployments-mockup.html).

## 1. First principles

What the principal needs from production, in order:

1. **Is every product serving its users right now?** Health as users see it, from outside.
2. **What is running, and where?** An exact release on named infrastructure, per instance.
3. **What changes next, and who or what lets it?** The next release, its gate, its waves.
4. **Can I undo it?** The previous release, and whether its data allows going back.
5. **Can it move?** Infrastructure changes over a product's life; the product's identity and history don't.

| Principle | What it rules out | What it means here |
|---|---|---|
| **Identity is absolute** | "This Mac", "localhost", "the prod box" | Every machine, place and instance has a stable id; "the Desk runs here" is computed, never stored |
| **Logical is separate from physical** | An environment that *is* a machine | An **environment** is a stage, an **instance** is a running copy, and a **place** is where that copy is kept for now. Moving changes the place, not the instance. |
| **Build once, promote the same artifact** | Building on the production host | A **release** is built by CI, tagged and published once; every instance runs a release |
| **Desired state is declared; actual state is reported** | A dashboard that only shows what someone last did | The product's repository declares what should run where; the deployer reports what does; the Desk shows both and where they differ |
| **Facts flow out of production; the factory never reaches in** | Reading production's files, ssh, running its scripts | Production reports to a record and answers a health URL. The factory reads those and asks for changes through the record. It never deploys (D-15). |
| **Silence is a signal** | Treating "no news" as healthy | Every reading has an age; past its limit it reads as stale, with how long |
| **Data is part of the instance** | A deploy or a move that ignores the database | The deployer reports each store's last backup and migration level; rolling back past a migration, or moving, is a data decision |
| **Every step into an environment has a policy** | One global "auto deploy" | Each environment has a gate (auto or ask) and waves with a soak time |
| **The factory's view is not the product's alarm** | Production watched only while the factory is up | The Desk shows health; alerting and automatic rollback stay with the product and its deployer, so production stays watched when the control plane is down |

## 2. The model (`plugins/factory/sfactory/deploy/`, standard library)

| Concept | What it is | FamilyOffice today |
|---|---|---|
| **Environment** | a stage in the promotion order (preview, staging, production) with its gate and its waves; it holds one or more instances | `production`, gate auto |
| **Instance** | one running copy of the product: its own place, address, health, data and running release, joined by a machine's setup and retired by its teardown ([instances.md](instances.md)). Id `<owner>/<repo>/<environment>/<instance>` | `slavabro/FamilyOffice/production/minipc` |
| **Place** | where an instance runs, by kind: `machine` (a machine's id), `kubernetes` (a cluster id the product names, and a namespace), `cloud` (provider, service, region). An environment says which places an instance may join from; the instance's own place is live, in the record ([instances.md](instances.md)). | any machine |
| **Service** | a part of the product inside an instance, declared with whether it holds data | api, worker, frontend; db and temporal hold data |
| **Release** | what can ship, by the project's `release` setting: today each merge to main whose CI gate passed; next, a git tag plus a GitHub Release (image digests in its body), cut once and promoted | each merge to main that passes "CI OK"; §6 |
| **Deployment** | a release requested for an instance, created in the record | "#205 → production/default" |
| **Rollout** | what happened on one instance: steps with times, outcome, replay check, place, and the data facts the deployer reports | 5 steps, deployed, check passed (report) |
| **Health** | the instance's health probe, read from outside, per service, with its age | healthy: database, Temporal, worker, LLM |

**Several environments, several instances.** A project has any number of environments, in order, and an environment
has any number of instances: one per region, per customer, or per tenant that needs its own data. An environment
with one instance names it `default`, and pages then show the environment alone. A release moves through the
environments in order. Inside an environment it moves through the instances in **waves**, each one only after the
last has been healthy for its soak time. **Customer rings (F-65) are waves,** not a separate concept. Each instance
has its own running release, so a page can say "1 of 5 instances on #48".

**Places relate many to many.** During a move an instance has two places, one serving and one warming. One machine
hosts many things (`home-mbp`: FamilyOffice production, the factory's control plane, agent sessions); the Fleet page
(fleet.md) shows it from the places, and nobody writes "shared with".

## 3. Where each fact lives

| Fact | Owner |
|---|---|
| Machines, their labels, roles and load | the registry and the machines' reports (fleet.md) |
| Environments, services, the rules every instance follows (places it may join from, address and health templates, wave selectors, groups, floor and limit), and the delivery policy (release, gates, bake time, replay check) | the product's `.factory.toml [deploy]`, changed by PR from the Desk |
| Instances: which exist, where each runs, its address, labels and who holds it | **the record**, joined by `factory machine setup` and retired by `teardown` ([instances.md](instances.md)) |
| Releases | the product's repository: tags and GitHub Releases, cut by the product's release process |
| Deployments, rollouts and their steps, data facts | **the record** (first provider: GitHub Deployments, which FamilyOffice already writes) |
| Paused or not | the record, as an instance's state (for GitHub, an environment variable `FACTORY_DEPLOY_PAUSED` with its reason) |
| Health now | the instance's health probe, read by the control plane's watcher (platform.md §5) |

```toml
# the product's .factory.toml
[deploy]
record = "github-deployments"
release = "merges"              # what becomes a release: each merge to the default branch that passes CI
order = ["production"]          # the promotion order; each name must have its table below

[deploy.services]
api = {}
worker = {}
frontend = {}
db = { data = true }
temporal = { data = true }

[deploy.environments.production]
gate = "auto"                   # auto | ask: a release ships by itself, or waits for a person's yes
replay_check = "report"         # report | enforce: what the deployer does with a failing check
waves = [["*"]]                 # selectors: "*", "label:<l>", a count, a share ("25%"), an instance's name
soak_minutes = 30               # bake time: healthy this long before the next wave, or environment, gets it
places = [{ kind = "machine" }] # any machine may join an instance
url = "https://{machine}.example.ts.net"   # each instance's address, as users reach it
health = { path = "/api/health", parts = "services" }   # read at that address, by the control plane
```

A second instance is a second machine running setup: nothing here changes ([instances.md](instances.md)). A group
(`[deploy.environments.<env>.groups.<label>]`) sets the policy of the instances with its label (one enforces the replay
check while the rest report). A validator checks every name: `order` against the environment tables, wave selectors,
templates and place rules. Health parts are the product's own checks, shown as it names them; services name what is
deployed and what holds data.

## 4. Continuous delivery, and how the factory acts without reaching in

**One CD flow for every product.** CI proves a commit; the delivery policy decides where it goes and when. The
policy is a few settings, each declared once in a registry (`sfactory/deploy/policy.py`) with its words: what it
decides, each option and what it means. The reader, the writer, the Desk's form and its before → after and the API
(`GET /production/policy`) all come from it, and a test holds this table to it. A new option or setting is one entry
there, and every face shows it; an option with new behaviour adds that behaviour where it acts (a release source in
`releases.py`, a gate's rule in `engine/delivery.py`).

| Setting | Where | Options | What it decides |
|---|---|---|---|
| `release` | the project | `merges`: each commit the default branch moved to (a merge, a landing by fast-forward, a push by hand; never a PR's own commits before the one it merged as) that passes CI | which commits can ship; next: release tags |
| `gate` | an environment, or a group of its instances (by label) | `auto` ships by itself · `ask` waits for a person's yes | when a release goes out |
| `soak_minutes` | an environment | minutes | bake time: healthy this long before the next wave or environment gets it |
| `yes_within_days` | an environment | days | how long a wave waits for a person's yes before its rollout stops, saying so (a rollout has no stop of its own yet) |
| `replay_check` | an environment, or a group of its instances (by label) | `report` · `enforce` | what the deployer does with a failing replay check |

Where a release comes from is not a setting: the first environment in `order` takes the newest merge that passed CI
([ci] `gate`, the job merge and deploy wait for: a success on the commit, which a later run of it doesn't undo, as
the lane's candidate is the very commit it lands and the push to main runs CI on it again; a commit CI skipped is not
a release); each later one takes the release the environment before it runs on every instance, healthy, past
its bake time, read from its record (build once, promote the same release). Delivery never goes back to an older
release: a person rolls back.

**Delivery control** (`engine/delivery.py`; the machine's `delivery` feed, `machine/delivery`: it reads on a merge, a
finished CI run or a deployment's status when a webhook can say so, and every minute otherwise) decides each
environment's next release, the one way every face shows it:

| State | When |
|---|---|
| Ships next | a newer release is ready and the gate is `auto`: its rollout starts within a minute |
| Waits for you | a newer release is ready and the gate is `ask`: the Desk offers "Release #N…" |
| Rolling out | a rollout is going through it (one at a time; the newest release goes next) |
| Paused | an instance is paused: nothing ships there until it is resumed |
| Held | the release already went out here and failed, was refused, stopped or was rolled back: it is never retried by itself; the next release ships, or a person releases it again |
| No instance | none has joined the environment, or none has been seen lately: said before anything else about its release, never as up to date |
| Up to date · Nothing to ship · Unknown | it runs the newest release · nothing is ready · a read failed, said with why |

A rollout no person asked for has no yes: a first wave whose instance's gate asks waits for one too. Each turn
fetches every project's default branch first (a merged policy applies at once), keeps its reads between turns (each
refreshed by its own reader), reads a pause fresh before it starts anything, and never lets one product's failure
stop another's. If the control plane is down, nothing new ships and production keeps running what it runs. A
person can always ask for a release by hand (the Desk's "Release another version…", the API, or the product's own
command), and its deployer checks it the same way.

**A change to the policy is a PR,** like code: the Desk's "Change…" under each environment (or `factory engine do
production-settings production.gate=ask`) shows each change before → after with what it will mean, then opens a PR
that changes only `.factory.toml`; it applies once merged. Pause, resume, release and roll back are actions, not
settings: they act at once and are logged.

GitHub Deployments was built for this: whoever wants a change creates a **deployment** (ref, environment, payload),
and the environment's deployer, watching for them, does the work and posts **statuses** back.

- **Deploy or promote:** the factory creates a deployment of a release (a tag or a commit) for an instance's
  `record_name`, and follows it by the deployment's own id. Waves run as a durable engine workflow
  (`RolloutWorkflow`, one per environment at a time: `rollout/<project>/<environment>`): it creates one wave's
  deployments, waits for each to report its end, then for `soak_minutes` with none falling, then moves on. Its plan
  (waves, each instance's gate, the soak) is read with the request and goes in it, fixed for its life: a plan that
  can't be read makes no request, and delivery's next turn or the person asks again. It stops where it is, saying
  why, when an instance fails, is paused or no longer runs the release (rolled back by hand); one that falls
  (degraded or down, debounced) in its soak fails it to the person. It reads nothing from the record itself: delivery
  control's feed holds each instance's rollouts, health and pause (`engine/watch.py`) and tells the rollout to look
  when that changes (pushed by the provider's `deployment_status` hook, which names the record's rollouts as changed so
  the read takes them fresh, and reads a rollout it asked for by its id once the record's listing no longer
  holds it; pulled at the feed's own setting; an engine deploy asks the feed for a full read at its
  end). So a GitHub or control-plane outage is the feed's, said in its status, and the rollout waits in a safe state.
  No deadline of the factory's own: until a deployer reports, the rollout says who hasn't since when, and a person
  stops it. A request is made once. The Production page shows where a running rollout is (its wave, what it waits
  for) and how the last one ended; the action log keeps both its start and its end.
- **Roll back:** a deployment of the release the instance ran before its current one came (`payload.rollback =
  true`); a second rollback goes further back, never forward. Rolling back on its own when health falls is the
  deployer's job, because it must work while the factory is down.
- **Pause and resume:** the environment's variable `FACTORY_DEPLOY_PAUSED` in the record, holding why: set by the
  factory (`Record.set_paused`) or by the deployer itself (a failed deploy, its replay check blocking a release), and
  deleted to resume. It is the one owner of "paused": a deployer keeps at most an offline copy, and honours it by
  reading it before every rollout. It is not a deployment, so it never shows up as the running release. A release is
  refused while an instance of its environment is paused.
- **Reading:** every rollout step comes from the statuses (`in_progress` with the step's name, then `success` or
  `failure` with the reason). Their times give each step's duration. The final status's payload carries the data
  facts (backup, migration level).

**The trust boundary:**
- **Every deployer acts on the deployments it is sent,** and on nothing else: it never picks a commit by itself.
  It ships nothing once its instance has changed hands: the record's generation of its instance is ahead of the one it
  was given at setup (`.factory-instance.json`, [instances.md](instances.md) §3). It
  takes the newest pending deployment (older pending ones are marked replaced) and ships it only if its commit is on
  the default branch and CI's gate passed on it; otherwise it fails it, saying why. So what ships is always merged,
  reviewed and tested code, whoever asked. That is the boundary that matters: anyone who could create a deployment
  can already merge to main, so no separate identity for the factory (a GitHub App) is needed.
- The factory asks through the control plane's `gh` login.
- **A yes is a person's:** the Desk's confirm page, or the API with a token that may act (`act` scope, made by a
  person; agent sessions get `read` tokens). The yes that starts a rollout covers its first wave; a later wave with an
  instance whose own `gate = "ask"` waits for its own yes (`production-approve`, a button where the rollout waits).

The record is a provider behind an interface (`Record.read`, `Record.request`), so another forge, or the factory's
own store for products off GitHub, can be added without touching the pages.

**Flows operate production** (the principal, 2026-12-06: "the flows are the main conceptual business block for the
systems operations"). A flow pauses, resumes or asks for a release only through the factory's production blocks
(`factory:production-pause`, `-resume`, `-request`), which call the same functions as the page's buttons, and only in
a run a person started or once a person approved a step of it; no script of a project's may change production
([factory-sdlc.md](../factory-sdlc.md), Production blocks). A flow's release request is no person's yes to its first
wave: a wave whose gate asks still waits for a person's yes, as for a release delivery control starts. A person's
yes comes through the Desk (signed in) or a person's API token; the API's production actions refuse a script's
token. Inside a flow, `$FACTORY_FLOW_RUN` and the agents' deny rules keep a step from answering or changing
production by accident or by a prompt injection; they are not a security boundary, since steps run as the user,
unsandboxed, and code a step writes and runs can get around them. The CLI on the engine's machine outside a flow
counts as a person, so an agent session someone runs there by hand has that person's reach
([factory-sdlc.md](../factory-sdlc.md), Who counts as a person). **Production's changes are
events:** delivery control
sends `production.down`, `production.degraded`, `rollout.failed` and `release.paused` once per change (debounced, and
none while the last one's run is open), each naming its environment, so a flow can start on them (`{"event": "rollout.failed", "on": "environment"}`). The factory's
`incident` flow writes up an incident from the environment's facts, holds releases if asked once its report is
approved, and lands the report as a PR; a project binds it to these events in its own copy. This adds no alerting:
production stays watched by the product when the factory is down.

## 5. On the Desk

- **Production** (`/production`): one sentence from the data, then one row per product and environment. When there
  are several instances they fold into the row ("5 instances: 1 on #48, 4 on #47; all healthy"), and the row opens
  to them. Columns: release and age, where it runs, health with its age, next release and what it waits for.
- **One product** (`/production/project?project=<owner>/<repo>`): a production console, an environment at a time.
  1. **The decision:** "Production runs #205 on Home MacBook Pro, healthy (read 20 s ago). #206 ships by itself
     within a minute."
  2. **Where it stands,** one strip per environment (label, figure, note), each state a word and a shape:
     - **Serving:** its health (Healthy, Degraded, Down, Not checked; Unknown when the read failed or is stale,
       with the last value and its age), the services that aren't healthy, when it was read, and the app's address;
       down or degraded points at the machine too;
     - **Releases,** apart from Serving so "Rolling out" never hides "Degraded": Rolling out (wave n of m), Waits for
       you, Releases paused (why; the app keeps serving), Held, Ships next, Up to date;
     - **Running:** the release by its title, its PR a small link under it, and since when;
     - **Machine:** one word on the fleet machine it runs on (OK, Overloaded, Silent for 5 min, Never reported: the
       same words Fleet uses, from one function) and its name, linked to Fleet, which owns its numbers;
     - **Agent spend, last 7 days:** the factory's agent spend on the project over the last 7×24 hours against the
       7×24 hours before (▲/▼ and a word), linked to Costs; never its hosting.
  3. **Its actions** in one bar under the strip, one primary by its state: "Resume…" when releases are paused (the
     whole environment); "Roll back to #N…" when it is down or degraded and its release went live within the bake
     time; "Release #N…" when the next release waits for a yes; else none. The rest stay quiet. With several
     instances, each instance's pause and roll back are on its row.
  4. **Running now,** only when something runs: the rollout (its wave, with the yes a waiting wave needs) and the
     flow runs open on the project, each by its flow and step, "Waits for you" or "Running".
  5. **Flows on this environment** (`ProductView.flows`, read by `production.environment_flows` as a reading behind
     the page): every catalog action on an environment whose flow takes this one (Write up an incident), then every
     flow of the project's that a person may run on it (a manual trigger `on = "environment"` whose filter lets it
     in) and no action names, started through `environment.run`. Each row: its name and what it does, its last run
     here (a word and a shape, linked to the run, and when), whether it runs agents, whether it touches production,
     and **Start…**, quiet, to the act confirm page (its inputs and what will happen); or, in its place, why it can't
     start now (already running, its record can't do what it needs, the flow doesn't take it), and a note when its
     agents will wait for the spend switch. A new flow on an environment shows with no change to the page; a read
     that fails is Unknown, with why.
  6. Then the instances (when there are several), the rollout history, how releases reach each environment (each
     policy setting with what it means, changed through "Change…": form → before → after → PR), the findings, and
     the mechanics folded: the commits each instance runs, the record, delivery control, record names, addresses and
     health checks.
- **Machines** are the Fleet page's (fleet.md `/fleet`). This page links to them.
- **A move** is read off the history, because each rollout keeps its place. During a cutover the instance shows two
  places, serving and warming.
- **A release on a page** is its title, with its PR ("#205") as a small link beside it; its PR alone when its title
  isn't known. A commit is only a link's target or a technical detail, never the name shown (a deployer's words that
  quote a commit read with its PR, and words that only restate the outcome are dropped). A release with no PR is its
  short commit, linked to the commit. A replaced rollout says by what.
- **One way to draw a run:** CI runs, flow runs, rollouts and the factory's own upgrades all use one
  `ui.progress(steps)` (name, state, time, an optional gate), the "same chain everywhere" of F-69.

## 6. What it says about FamilyOffice today

Read against the principles, the model shows these as findings, not as settings:

- **Production builds its images on the host that serves users** (build once). The 2026-12-03 outage was that host
  under load. The fix, in FamilyOffice: CI builds and pushes images by digest, and the deployer pulls them.
- **It shares its machine** with the factory's control plane and every agent session.
- **Its health answers only on its own machine** (`localhost:8000`). It works today because the
  control plane is the same machine; the instance needs a URL its users and the control plane can reach anywhere.

## 7. Build order

The order is platform.md §6, which covers all three designs.

## Decided here (D-35, for the principal to confirm)

- **The factory reads and steers production only through a record and health probes.** It never deploys or reaches
  in, and alerting and automatic rollback stay with the product.
- **A project has environments; an environment has instances; an instance has places.** Rings are waves of
  instances.
- **A release is a tag and a GitHub Release,** built once and promoted.
- **One CD flow for every product:** delivery control ships each release by its environment's policy (one registry
  of settings, changed by PR); every deployer acts on the deployments it is sent, and ships only merged code whose CI
  passed (2026-12-06, the principal: "we should have a CI and configurable CD"). No GitHub App.
- **The deploy strategy** (rolling, blue-green, canary) is the deployer's, and stays out of `[deploy]` until a
  deployer reads it.
