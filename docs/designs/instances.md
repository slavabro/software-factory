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

**Hold.** One machine holds an instance at a time: never two deployers on one instance (one set of data). That is
the guarantee "one prod" was standing in for.

- The hold is the instance's entry in the record: its holder (a machine id) and a **generation**, a number that goes
  up each time the instance changes hands, like a Kubernetes Lease's `leaseTransitions`.
- Setup writes the instance's identity, generation included, to `.factory-instance.json` in the checkout (§6, the
  product contract). The product's deployer compares that generation with the record's before every rollout, as it
  reads the pause. A deployer whose generation is behind no longer holds the instance: it stops shipping and says
  why. This is a fencing token, so a box that comes back from the dead can't ship over its successor.
- Setup refuses an instance another machine holds, and names that machine.
- `--take` takes it over only when the holder is silent: its health check doesn't answer, or it has none. A holder
  that answers healthy is never taken from by accident; it is torn down first.
- The record has no atomic compare-and-set (GitHub's variables don't), so a join writes, then reads back and
  confirms it is the holder, and refuses otherwise. Two people running setup on one instance in the same second is
  the only race left, and the generation check makes even that safe: the loser's deployer stops at its first
  rollout.

**Leave.** `factory machine teardown <owner>/<repo>:production` (or `…:production/<instance>`) runs today's
pause → backup → stop → remove, then retires the instance in the record:

- Its history stays readable, because the GitHub environment is marked retired, not deleted.
- Nothing ships to it again.
- An instance whose machine died is retired from the Desk ("Retire…", a flow like every change) or with
  `factory machine teardown … --retire-only` from any machine.

**Silent.** A machine that dies without teardown leaves its instance on the record. Left alone, it would hold up
every rollout (asked for each release, answering none), count toward the floor, and keep its name taken. So:

- **Its deployer checks in every tick:** `FACTORY_INSTANCE_SEEN` on its environment, the time it last ran.
- **Silent after `silent_after_minutes`** (an environment's rule, default 15): not seen, nor joined, that recently.
  Rollouts, pauses and resumes skip a silent instance, the floor doesn't count it, and the Desk lists it apart with
  when it was last seen. One that checks in again is used again.
- **A person retires it:** the Desk's Retire… on the silent instance (paused, then retired; logged), or
  `teardown --retire-only` from any machine. Nothing is retired by itself, so a machine away for a while keeps its
  place, as Kubernetes marks a node NotReady and stops scheduling on it but doesn't delete it.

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
places = [{ kind = "machine" }]     # may join from: any machine; { kind = "machine", machine = "minipc" } pins one
min_instances = 1                   # fewer than this is a finding on the Desk (a floor, not a controller)
silent_after_minutes = 15           # not seen this long: silent (rollouts skip it, the Desk offers Retire…)
max_instances = 0                   # 0: no limit; a product whose data allows one copy says 1

[deploy.environments.production.groups.canary]   # the policy for instances labelled canary
gate = "ask"
url = "https://{machine}.taila0c1a4.ts.net"   # its address: {machine}, {instance}, {environment} filled in at join
health = { path = "/api/health", expect = 200, parts = "services" }   # read at each instance's address
```

- **Waves select, they don't list.** A selector matches instances as they are when the rollout starts. FamilyOffice
  is `waves = [["*"]]`.
- **An address is a rule:** a template filled in at join (`--url` at setup overrides it when a machine's name and its
  network name differ). The health check is a path on that address, so it moves with the instance.
- **Labels are live; the policy for a label is a rule.** Labels are given at setup (`--label canary`). A group sets
  the gate or replay check of every instance with its label, which replaces the per-instance overrides that named an
  instance. Octopus Deploy's target tags and Kubernetes' node labels work the same way.
- **A floor, not a controller.** The factory can't buy a machine, so `min_instances` doesn't create instances. It
  makes "production has 0 of at least 1" a finding on the Desk and an event a flow can follow.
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
- **The product contract** (one file, like Kubernetes' downward API):
  - Setup writes `.factory-instance.json` in the checkout, with the environment, the instance, its record name, the
    machine, its labels, its address and its generation, and keeps the file out of git.
  - The product's deployer reads it for which record to act on and which generation it holds.
  - Teardown deletes it.
  - The product's commands also see it as `FACTORY_INSTANCE_FILE`.
- **Secrets from a store:** `[machine.secret_store]` (Bitwarden, any store through its own commands, or a folder;
  [machines.md §5](machines.md#secrets)) gives setup a missing secret, and teardown keeps it there first. Ten
  machines don't mean ten copies of the same file passed by hand.
- **Other kinds of place** (kubernetes, cloud) join the same way, through a provider that calls the same port. None is
  built until a product runs on one.
- **FamilyOffice:**
  - Its `[deploy]` instance table becomes the environment's rules.
  - Its deployer reads the holder before each rollout.
  - Its `places` and its pinned address leave the repo.

## 7. How other systems do it

| System | Spec (reviewed, in code) | Inventory (live) | How a node joins | One owner |
|---|---|---|---|---|
| Kubernetes | Deployment / DaemonSet, node selectors | Nodes, Pods | `kubeadm join` with a token | Lease (holder, transitions) |
| Nomad | job file, constraints; a `system` job runs on every eligible client | clients, allocations | the client agent joins | the scheduler's allocation |
| Octopus Deploy | the deployment process, by environment and target tag | deployment targets | a Tentacle `register-with` an environment and tags | per target |
| Argo CD | applications in git | clusters (`argocd cluster add`) | registered, then selected by generators | one cluster per destination |
| **The factory** | `[deploy]` rules: environments, policy, selectors, groups, templates | instances in the record | `factory machine setup` | holder plus generation |

What matches is the split itself (spec in code, inventory live), registration from the machine, selection by label
and rolling waves by count or share (Octopus's window size, Kubernetes' `maxUnavailable`). What the comparison added
is in the design above:

- the generation as a fencing token (§3);
- taking over only from a silent holder, the role a Lease's expiry plays (§3);
- a floor on the number of instances (§4);
- policy by label rather than by instance name (§4);
- secrets from a store (§6).

What is deliberately different: the factory has no scheduler. Machines here are bought and set up by a person, not
created by an API, so an instance is placed by running setup where it should be, as with Octopus Tentacles and
Nomad's system jobs. A cloud or Kubernetes place can bring a scheduler later, through the same port.

## 8. Scale

- **Reads:** the inventory is one environments listing plus one read per instance, kept as a reading and refreshed
  each minute. That is about 600 GitHub calls an hour for ten instances, well inside the 5,000-an-hour limit.
  Hundreds of instances belong in a record with its own store, behind the same port.
- **Rollouts** go wave by wave, as today; selectors by count or share keep a hundred-instance environment's waves
  short.
- **Build once.** Today FamilyOffice builds its images on each box (deployments.md §6). With N instances that is N
  builds of one release. CI-built images pulled by digest are what make many instances cheap. It is a FamilyOffice
  change, already a finding on the Desk, and it does not block this design.

## 9. Build order

Built together, in one change to the factory and one to FamilyOffice (the principal, 2026-12-08: "after this and all
design fixes go ahead and implement all"): the record port's inventory and its conformance suite
(`sfactory/deploy/inventory.py`, `tests/test_inventory.py`); the deploy settings' rules; delivery control, rollouts,
facts and the Desk reading instances from the record; `factory machine` joining, holding and retiring; then
FamilyOffice's rules and its deployer's hold check.

## Decided here (the principal, 2026-12-08)

- **The repo holds the rules, the record holds the inventory.** Adding, moving or removing an instance is never a PR.
- **Setup joins an instance and teardown retires it,** on the machine itself, named after the machine unless told
  otherwise. Any number of instances per environment, any number of environments.
- **One holder per instance,** in the record, with a generation the deployer checks at every tick (a fencing token).
  `--take` replaces only a holder that doesn't answer healthy.
- **A silent instance is skipped, never deleted by itself:** its deployer checks in every tick; one not seen within
  `silent_after_minutes` is skipped by rollouts and left out of the floor, and a person retires it from the Desk.
- **The product contract is one file,** `.factory-instance.json`, written by setup and removed by teardown.
- **Secrets come from a store** (`[machine.secret_store]`) instead of by hand.
- **Waves, addresses and health are rules** that hold for any number of instances.
- **Each instance owns its data** unless the product declares a shared store.
