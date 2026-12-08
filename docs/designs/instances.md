# Production instances join and leave: rules in the repo, the inventory live

Builds on [deployments.md](deployments.md) (environments, instances, places, the record, delivery control) and
[machines.md](machines.md) (setup and teardown on the machine itself). Asked by the principal on 2026-12-08: "why
would changing machines require PR? i want this to be agnostic, i should be able to set 10 different machines just
by the setup scripts", then "why we have only one prod? we should have everything generic and scalable. design a
generic deployment solution that is not limiting or require PR".

## 1. What's wrong

The model already allows any number of environments and instances (deployments.md §2). What limits it is where
they are written: every instance is a table in the product's `.factory.toml`, by name, with the machine it runs on.

- **Adding, moving or removing an instance is a PR.** A tenth machine means a tenth table; moving production means
  editing `places`, and setup refuses until that PR is merged.
- **Waves name instances,** so they change with every instance.
- **An address names a machine** (`https://pro-home.…`), so it changes with every move.

The principle behind it, "desired state is declared", was applied to the inventory too. The inventory is not
something to review: which machines run a product changes when a machine is set up, not when the code changes.

## 2. The principle: rules in the repo, the inventory live

Like a cluster: the deployment spec is code, and which nodes run it is decided when they run it.

| In the repo (`.factory.toml [deploy]`, changed by PR) | Live (in the record, changed by setup and teardown, logged) |
|---|---|
| the environments and their order | which instances exist in each environment |
| the policy: gate, bake time, replay check | where each instance runs (its place) |
| the wave rules (§4) | its address, its labels |
| the services and which hold data | serving or warming, paused or not |
| the address and health rules (§4) | the release it runs (already live) |
| which places an instance may join from (§4), and an optional limit | who holds it now (§3) |

A policy change still goes through a PR, because it changes how every instance behaves. Instances do not.

## 3. An instance joins, holds and leaves

**Join.** `factory machine setup <owner>/<repo>:production` on any machine adds an instance to `production`:

- Its name is `--instance NAME`, or the machine's id when none is given. So ten machines are ten instances, and
  nothing is edited.
- It is written to the record: for GitHub Deployments, the environment `production/<instance>` (its `record_name`)
  with variables for its place, its address, its labels, who holds it and since when. The factory-engine record keeps
  the same fields in its store.
- It joins paused. Setup starts the product, and resumes it last (as today).
- **It starts on its environment's current release:** what the other instances there run, not the newest merge.
  Delivery control then brings it forward with the rest. The first instance of the first environment takes the
  newest release that passed CI.

**Hold.** One machine holds an instance at a time. That is the guarantee "one prod" was standing in for: never two
deployers on one instance (one set of data).

- Setup refuses an instance another machine holds and names that machine.
- `--take` takes it over when that machine is gone. The record's holder changes first. A deployer reads the holder
  before every rollout (as it reads the pause), so if the old machine comes back it stops shipping and says why.
- That holder check is the one addition to the deployer contract (deployments.md §4, the trust boundary).

**Leave.** `factory machine teardown <owner>/<repo>:production` (or `…:production/<instance>`) runs today's
pause → backup → stop → remove, then retires the instance in the record:

- Its history stays readable, because the GitHub environment is marked retired, not deleted.
- Nothing ships to it again.
- An instance whose machine died is retired from the Desk ("Retire…", a flow like every change) or with
  `factory machine teardown … --retire-only` from any machine.

**Move.** A move uses the same two commands, in one of two ways:

- **A new instance:** set up the new machine, then tear down the old one. Each instance keeps its own history, and
  for a while both serve.
- **The same instance:** tear down the old machine, then run setup with `--instance <name>` on the new one (or
  `--take` if the old one is dead). The instance keeps its history across the move.

## 4. Rules that replace names

```toml
[deploy.environments.production]
gate = "auto"
soak_minutes = 30
waves = [["label:canary"], ["*"]]   # selectors: "*", a label, a count of instances (1), or a share ("25%")
places = [{ kind = "machine" }]     # may join from: any machine; { kind = "machine", labels = ["linux"] } some;
                                    # { kind = "machine", machine = "minipc" } pins one
max_instances = 0                   # 0: no limit; a product whose data allows one copy says 1
url = "https://{machine}.taila0c1a4.ts.net"   # its address: {machine}, {instance}, {environment} filled in at join
health = { path = "/api/health", expect = 200, parts = "services" }   # read at each instance's address
```

- **Waves select, they don't list.** A selector matches instances as they are when the rollout starts. FamilyOffice
  is `waves = [["*"]]`.
- **An address is a rule:** a template filled in at join (`--url` at setup overrides it when a machine's name and its
  network name differ). The health check is a path on that address, so it moves with the instance.
- **Labels are live:** given at setup (`--label canary`) or changed from the Desk as an action, never by PR.
- **The record is the inventory.** Delivery control, rollouts and the Desk read the instances from it each turn,
  through the record port (§6), and keep the last read for when the record can't be reached (deployments.md §4).

## 5. Data

Every instance owns its data (its own database, its own backups), as today. That is what makes ten instances safe by
default: none can corrupt another's data.

- A product whose instances share one store says so: `[deploy.services] db = { data = true, shared = true }`. The
  store's address comes from each instance's secrets. Only the first wave's deployer migrates it, and teardown backs
  up only the data an instance owns.
- **For FamilyOffice today,** each instance is a whole office with its own data. A second instance is a second
  office: a test copy, a demo, another family. Several copies serving one office need a shared database, which is a
  product change in FamilyOffice, not a factory one.

## 6. What changes where

- **The record port** (`sfactory/deploy/records.py`) gains `instances(environment)`, `join`, `hold`, `retire` and
  `holder`. They are implemented by `github-deployments` and `factory-engine`, and proven by one conformance suite
  (the modules.md shape).
- **deploy settings** (`sfactory/deploy/settings.py`):
  - Instance tables are gone; an environment holds the rules in §4.
  - The validator checks selectors and templates, and no longer checks machines against the registry, because a
    machine may join without being in the fleet.
- **Delivery control, `RolloutWorkflow` and the Desk** take their instances from the record. The Production page
  lists each instance with its place, its holder and since when, and offers "Retire…" for an instance whose machine
  is silent.
- **`factory machine`:**
  - Setup's `places` check becomes the place rule plus the hold.
  - New options: `--instance`, `--label`, `--url`, `--take`.
  - Teardown retires the instance; `--retire-only` retires one whose machine is gone.
- **Other kinds of place** (kubernetes, cloud) join the same way, through a provider that calls the same port. None is
  built until a product runs on one.
- **FamilyOffice:**
  - Its `[deploy]` instance table becomes the environment's rules.
  - Its deployer reads the holder before each rollout.
  - Its `places` and its pinned address leave the repo.

## 7. Build order

1. The record port's inventory (join, hold, retire, list) with its conformance suite, for both records.
2. The deploy settings' rules: selectors, the address template, the health path, place rules and the limit.
3. Delivery control, rollouts and the Desk read instances from the record.
4. `factory machine` joins, holds and retires.
5. FamilyOffice: its rules, and the deployer's holder check.

Each step lands green on its own. Until step 5, FamilyOffice keeps today's configuration (the factory is greenfield,
so no step keeps the old form around once it is replaced).

## Decided here (for the principal to confirm)

- **The repo holds the rules, the record holds the inventory.** Adding, moving or removing an instance is never a PR.
- **Setup joins an instance and teardown retires it,** on the machine itself, named after the machine unless told
  otherwise. Any number of instances per environment, any number of environments.
- **One holder per instance,** in the record, read by the deployer before every rollout. `--take` replaces a
  dead holder.
- **Waves, addresses and health are rules** that hold for any number of instances.
- **Each instance owns its data** unless the product declares a shared store.
