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
| **Instance** | one running copy of the product: its own place, address, health, data and running release. Id `<owner>/<repo>/<environment>/<instance>` | `slavabro/FamilyOffice/production/default` |
| **Place** | where an instance runs, by kind: `machine` (a fleet machine id), `kubernetes` (a cluster id the product names, and a namespace), `cloud` (provider, service, region). Only `kind` is generic until a product first uses it. | `machine = "home-mbp"` |
| **Service** | a part of the product inside an instance, declared with whether it holds data | api, worker, frontend; db and temporal hold data |
| **Release** | a git tag plus a GitHub Release (version, commit, PR, CI verdict; image digests in its body), cut once and promoted | today the release is main's head (D-21); §6 |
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
| Environments, instances, places, services, health probes, gates, waves | the product's `.factory.toml [deploy]`, changed by PR from the Desk |
| Releases | the product's repository: tags and GitHub Releases, cut by the product's release process |
| Deployments, rollouts and their steps, data facts | **the record** (first provider: GitHub Deployments, which FamilyOffice already writes) |
| Paused or not | the record, as an instance's state (for GitHub, an environment variable `FACTORY_DEPLOY_PAUSED` with its reason) |
| Health now | the instance's health probe, read by the control plane's watcher (platform.md §5) |

```toml
# the product's .factory.toml
[deploy]
record = "github-deployments"
deployer = "polls"              # requests | polls: whether the product's deployer acts on deployments it is sent
order = ["production"]          # the promotion order; each name must have its table below

[deploy.services]
api = {}
worker = {}
frontend = {}
db = { data = true }
temporal = { data = true }

[deploy.environments.production]
gate = "auto"                   # auto | ask: the step into this environment
replay_check = "report"         # report | enforce: what the deployer does with a failing check
waves = [["default"]]           # instances in order; "*" is every instance not named before
soak_minutes = 30               # healthy this long before the next wave starts

[deploy.environments.production.instances.default]
places = [{ kind = "machine", machine = "home-mbp", serving = true }]
record_name = "production"      # its environment's name in the record; default "<environment>/<instance>"
url = "https://familyoffice.example"   # as users reach it

[deploy.environments.production.instances.default.health]
url = "https://familyoffice.example/health"
expect = 200
parts = "services"              # where in the JSON each service's state is; absent: the status alone
timeout_seconds = 5             # probed by the control plane (from another machine: when a product first needs it)
```

A second instance is one more table, and an instance may override its environment's settings (one enforces the
replay check while another reports). A validator checks every name: `order` against the environment tables, wave members
against instances, places' machines against the registry. Health parts are the product's own checks, shown as it names
them; services name what is deployed and what holds data.

## 4. How the factory acts without reaching in

GitHub Deployments was built for this: whoever wants a change creates a **deployment** (ref, environment, payload),
and the environment's deployer, watching for them, does the work and posts **statuses** back.

- **Deploy or promote:** the factory creates a deployment of a release (a tag or a commit) for an instance's
  `record_name`, and follows it by the deployment's own id. Waves run as a durable engine workflow
  (`RolloutWorkflow`, one per environment at a time: `rollout/<project>/<environment>`): it creates one wave's
  deployments, waits for them to succeed and stay healthy for `soak_minutes`, then moves on. It stops where it is,
  saying why, when an instance fails, is paused, no longer runs the release (rolled back by hand) or doesn't stay
  healthy. Reads are retried until a deadline, so if GitHub or the control plane goes down the rollout stalls in a
  safe state and goes on when they are back; a request is made once. The Production page shows where a running
  rollout is (its wave, what it waits for) and how the last one ended; the action log keeps both its start and its
  end.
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
- The factory acts with a GitHub App installed per repository. Permissions: Deployments (write), Environments
  (write, for the paused state), Contents (read, for tags and releases), Checks (read, for CI's verdict) and Metadata
  (read). Its private key lives only on the control plane (`~/.config/software-factory/github-app.pem`, mode 0600), is
  never shown, and is replaced from the CLI.
- A deployer that honours `gate = "ask"` acts only on deployments created by that App. Anyone else with write
  access can't bypass the gate through the record.
- **A yes is a person's:** the Desk's confirm page, or the API with a token that may act (`act` scope, made by a
  person; agent sessions get `read` tokens). The yes that starts a rollout covers its first wave; a later wave with an
  instance whose own `gate = "ask"` waits for its own yes (`production-approve`, a button where the rollout waits).
- **Until the App exists** (the principal creates it), requests go through the control plane's `gh` login: a
  deployer can't tell the factory's requests from those of anyone with write access to the repository, so the gate
  holds on the factory's side only.
- Waves and the gate need a **request-driven deployer** (`deployer = "requests"`), one that acts on deployments rather
  than polling main. While a product's `deployer = "polls"`, its `[deploy]` validates only with one instance,
  `gate = "auto"` and one wave, and the Desk says why.

The record is a provider behind an interface (`Record.read`, `Record.request`), so another forge, or the factory's
own store for products off GitHub, can be added without touching the pages.

## 5. On the Desk

- **Production** (`/production`): one sentence from the data, then one row per product and environment. When there
  are several instances they fold into the row ("5 instances: 1 on #48, 4 on #47; all healthy"), and the row opens
  to them. Columns: release and age, where it runs, health with its age, next release and what it waits for.
- **One product** (`/production/<owner>/<repo>`), in the three layers:
  1. **The decision:** "Production runs #205 on Home MacBook Pro, healthy (read 20 s ago). #206 ships next once CI
     passes; no gate stops it."
  2. **The meaning:**
     - the lane: main → gate → each environment, each with its instances and the waves in progress;
     - the instances (release, place, health);
     - the services and their data facts;
     - the last rollout as progress;
     - the rollout history with its place;
     - findings;
     - settings, per environment and instance (form → review → PR).
  3. **The mechanics,** folded: record, App, deployer, digests.
- **Machines** are the Fleet page's (fleet.md `/fleet`). This page links to them.
- **A move** is read off the history, because each rollout keeps its place. During a cutover the instance shows two
  places, serving and warming.
- **A release on a page** is its tag, with its PR beside it ("v2026.12.05-1 · #205"). Until a product tags releases,
  it is its PR and commit ("#205 `a0d2903`"), and the findings say why.
- **One way to draw a run:** CI runs, flow runs, rollouts and the factory's own upgrades all use one
  `ui.progress(steps)` (name, state, time, an optional gate), the "same chain everywhere" of F-69.

## 6. What it says about FamilyOffice today

Read against the principles, the model shows these as findings, not as settings:

- **Production builds its images on the host that serves users** (build once). The 2026-12-03 outage was that host
  under load. The fix, in FamilyOffice: CI builds and pushes images by digest, and the deployer pulls them.
- **Its deployer polls main** instead of acting on requests, so neither a gate nor waves can hold it (D-21).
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
- **Gates and waves need a request-driven deployer,** and only the factory's GitHub App can create the deployments a
  gate lets through.
- **The deploy strategy** (rolling, blue-green, canary) is the deployer's, and stays out of `[deploy]` until a
  deployer reads it.
