# Setting up and leaving a machine

Asked by the principal on 2026-12-06: "close the running sessions of prod and dev on this laptop of both the
factory and the family office, and bring both up … on two other machines, one for all prod and one for dev", then
"it should be implemented generically as setup and teardown scripts for each machine and be part of the factory",
"if there are generic things they should take them directly from factory and only in the projects add theirs in some
order", and "common things like temporal … might be coming from there as well … so new frameworks would be added in
some good mechanism and can be configurable". Builds on [fleet.md](fleet.md) (machines, roles, joining) and
[deployments.md](deployments.md) (instances, places, the record's pause).

## 1. What is wrong today

Bringing a machine into service, or taking it out, is a list of commands in several places that nobody runs the
same way twice:

| Part | Today |
|---|---|
| The factory on a new machine | `install.sh`, then `factory engine install` or `factory fleet join`, remembered by hand |
| The factory leaving a machine | nothing: `factory engine stop` keeps every service file, container, volume, build and token |
| A product's production | its own runbook (FamilyOffice: "Moving prod to another machine", six manual steps on two boxes) |
| A product's dev | its own scripts (`kill_all_dev.sh`); dev databases left in Docker |
| Services a product installed on the host | launchd or systemd jobs that only their author remembers |

The same work (stop a Compose project, dump a Postgres, remove a launchd job, pause deploys) is written again in
every product, and the order that matters (pause before the backup, the old deployer gone before the new one
resumes) lives in prose.

## 2. Principles

1. **A script, run on the machine itself.** `factory machine setup` and `factory machine teardown` are deterministic:
   the same configuration gives the same steps. Nothing else is needed: no second machine, no engine, no approval.
   `--dry-run` prints the steps without running them.
2. **The factory owns the order and the common work; a project adds only its own.** The stages and their order are
   the factory's. Common work is done by the factory: pausing deploys on the record, Docker Compose, Postgres, host
   services, the factory itself. A project declares which of those it has and adds its own commands to a stage.
3. **Frameworks are kinds, added the way runtime modules are** ([modules.md](modules.md)): one interface, one
   conformance suite, one module per framework. A new framework is a new kind; no project changes for it.
4. **What a machine hosts is chosen once, by the principal, on that machine.** Setup records it; teardown reads it.
   Where production runs stays in the product's `[deploy]` places, and setup refuses production on a machine its
   places don't name.
5. **Leaving never loses data.** Teardown backs up before it stops anything, never deletes a checkout, a backup or a
   data volume, and refuses while an engine worktree holds work that is on no remote.
6. **Starting is clean.** Setup starts everything empty. Data comes back only by restoring a backup on purpose.
7. **Secrets travel with a person.** A backup holds no secret; setup checks that each secret file is there and names
   the missing one.

## 3. The stages

The order is fixed by the factory. A stage with nothing to do is skipped.

**Teardown** (parts in the reverse of their setup order: dev, then production, then the factory):

| Stage | What happens |
|---|---|
| `pause` | production: the instance this machine holds is paused on the record, so nothing ships to it while it leaves |
| `backup` | first, the secret store has the secret files this machine runs with (put there when missing; a different one stops the teardown); then every part with data writes a backup: Postgres dumps, a project's own backup command, the engine's archive |
| `stop` | everything running stops: a project's own stop commands, then its Compose projects (`down`, volumes kept) |
| `remove` | what was installed on the host goes: launchd or systemd jobs; the factory engine (uninstall) or its fleet membership |
| `retire` | production: the instance is retired on the record (its history stays; nothing ships to it again) ([instances.md](instances.md)) |
| `forget` | the part leaves this machine's record of what it hosts |

**Setup** (factory, then production, then dev):

| Stage | What happens |
|---|---|
| `tools` | every tool the part needs is here: each missing one is installed with the machine's package manager, then checked again (§5, Tools) |
| `check` | `gh` is logged in; Docker Compose answers |
| `checkout` | the repository cloned to the part's checkout when missing; each secret file there, else fetched from the secret store (§5, Secrets) |
| `join` | production: an instance joins the environment (or this machine keeps holding it), paused, and `.factory-instance.json` tells the product which ([instances.md](instances.md)) |
| `install` | the factory engine installed, or the machine joined to the fleet; a project's own install commands |
| `start` | Compose projects up and healthy; a project's own start commands (smoke checks, its deployer's timer) |
| `resume` | production: the instance's pause lifted, so deploys flow to it |
| `record` | the part is added to this machine's record of what it hosts |

## 4. Parts and kinds

A **part** is one thing a machine hosts: `factory`, or `<owner>/<repo>:production`, or `<owner>/<repo>:dev`.

A part is made of **pieces**, each of a **kind**. A kind is the factory's code for one framework's life on a machine:
what it checks, starts, backs up, stops and removes.

| Kind | Configured by | Does |
|---|---|---|
| `compose` | `file`, `project`, `env_file`, `build`, `wait_seconds` | `start`: `up -d --wait`, failing after `wait_seconds` (600); `stop`: `down` (never `--volumes`); `check`: Docker Compose v2 |
| `postgres` | `compose` (the piece it runs in), `service`, `user`, `database` | `backup`: `pg_dump -Fc` (or `pg_dumpall` without a database) into the part's backup folder |
| `host-service` | `labels` (exact, or ending in `*`) | `backup`: a copy of each plist or unit; `remove`: each job stopped and its file deleted (launchd or systemd) |
| `commands` | a list per stage: `install`, `start`, `backup`, `stop`, `remove` | the project's own commands, in its checkout, with `sh -c` |
| `factory` | the machine's role (`control-plane` or `member`) | `install`: `factory engine install` or `factory fleet join`; `backup` and `remove`: `factory engine uninstall` (backs up first) or leaving the fleet |

Production's `join`, `pause`, `resume` and `retire` are not a kind: they come with every production part whose
`[deploy]` record keeps instances.

**Temporal.** A product's Temporal is a Compose service whose history is in a Postgres. It is configured as those
two pieces, and that covers its whole life on a machine. A `temporal` kind is added when a step needs Temporal
itself, for example waiting for open runs to finish before `stop`. Until then it would only repeat `compose` and
`postgres`.

### Adding a kind (the mechanism)

A kind is a module in `plugins/factory/sfactory/machine/kinds/`, registered in `KINDS`, implementing one interface:

```python
class Kind(Protocol):
    name: str
    keys: dict[str, str]                      # its settings and what each means; anything else is refused
    def parse(self, raw: dict, part: PartContext) -> Piece: ...        # validates its settings
    def steps(self, piece: Piece, direction: str) -> list[Step]: ...   # its steps, each tagged with a stage
```

A `Step` is a stage, a sentence saying what it does, and a callable that does it through the machine context (run a
command, write a backup, read a file). Steps never run on their own, so a dry run prints exactly what a real run does.

Every kind passes the **conformance suite** (`tests/test_machine_kinds.py`, run for each entry of `KINDS`):

- it refuses a setting it does not know, and names the ones it knows;
- its steps use only the stages of their direction (`setup` or `teardown`);
- a dry run runs no command and writes nothing;
- a teardown step that removes or stops never comes before its part's `backup`;
- nothing in teardown deletes a volume, a checkout or a backup.

That is the whole cost of a framework: one module and a passing suite. Every project that has the framework then
uses it with a few lines of configuration.

### Is this good practice?

Yes, within one limit. Typed resources with a shared engine is how Ansible modules, Terraform providers and systemd
units work: the common lifecycle is written once and each user only declares. Two choices keep it from growing into a
second Ansible:

- **Kinds do lifecycle only** (check, start, back up, stop, remove), never a product's logic. Anything else is a
  `commands` piece.
- **A product's own command beats a kind when the product has one.** The product owns its data (D-15): FamilyOffice
  has its own backup with a restore drill, so its backup is a `commands` piece. `postgres` is for a product without
  one. The factory never tests a product's restore, so it never claims that a dump of its own is enough.

## 5. A project's configuration

```toml
[machine.production]
checkout = "~/MyApp-prod"          # where its production clone lives on a machine
secrets = [".env.prod"]            # required in the checkout; the secret store keeps them between machines
requires = ["docker", "tailscale"] # tools it needs (git and gh always): setup installs the missing ones
pieces = ["stack", "db", "jobs", "own"]   # setup order; teardown runs the reverse

[machine.secret_store]             # where its secrets live, for every role (a machine's own one wins)
kind = "bitwarden"

[machine.production.stack]
kind = "compose"
file = "infra/docker-compose.prod.yml"
project = "myapp-prod"
env_file = ".env.prod"

[machine.production.db]
kind = "postgres"
compose = "stack"
service = "db"
user = "myapp"

[machine.production.jobs]
kind = "host-service"
labels = ["com.myapp.*"]

[machine.production.own]
kind = "commands"
start = ["make smoke", "make deploy-install"]
stop = ["make deploy-uninstall"]

[machine.dev]
checkout = "~/Dev/MyApp"
pieces = ["own"]

[machine.dev.own]
kind = "commands"
install = ["make setup"]
stop = ["scripts/stop_dev.sh"]
```

- Within a stage, pieces run in `pieces` order on setup and in reverse on teardown.
- `skip = ["pause"]` (any stage) turns a stage off for that part.
- `factory sdlc check` (each product's CI) validates the section, every piece against its kind.
- A project with no `[machine]` has no part on any machine.

### Tools

Setup's first stage makes every tool a part needs ready: git and `gh` always, Docker for the factory's control plane,
a project role's `requires`, and what its secret store needs (`bw` for Bitwarden). How a tool is checked and
installed is data, never code: the factory's catalog (`sfactory/machine/tools.toml`), changed key by key by the
project's `[machine.tools.<name>]`, then by the machine's own (below). A tool with no entry is found with
`command -v` and installed under its name by the machine's package manager: the first found of its platform's list
(brew on macOS; apt, dnf, pacman, apk, zypper, brew on Linux), or the one the machine names.

```toml
[machine.tools.docker]             # an entry's keys: check, package, hint, default, and one per package manager
check = "docker compose version && docker info"
brew = "brew install colima docker && colima start"     # this project, on macOS: Colima instead of Docker Desktop
```

### Secrets

The project names the files it needs (`secrets`); a secret store keeps each as an item named
`{project}:{role}/{file}` (or the store's `item` form). Setup fetches a missing file from it (mode 0600). Teardown,
before anything stops, makes sure the store has what this machine runs with: a missing item is put there, and one
that differs stops the teardown, because two versions need a person to say which is right
(`factory machine secrets save PART` keeps this machine's). Nothing secret travels by hand or goes into a backup.

A store is one class in `sfactory/machine/secrets.py` that passes the conformance suite
(`tests/test_secret_stores.py`):

| `kind` | Keeps an item as | Its keys |
|---|---|---|
| `bitwarden` | a secure note; signs in once per run (`bw login` or `bw unlock`), or uses `BW_SESSION` | `server`, `organization` + `collection` (a shared vault), `folder` |
| `command` | whatever its commands do: 1Password (`op`), sops, Vault, pass, a cloud secret manager | `get` (prints the item; fails when there is none), `put` (reads it on stdin), `tools` |
| `folder` | a file under a directory: an encrypted volume, a synced or mounted folder | `path` |

### This machine's own settings

`~/.config/software-factory/factory.toml` may carry a `[machine]` of the machine's (or its person's) own, over every
project's: `package_manager`, `[machine.tools.<name>]` and `[machine.secret_store]` (a person who keeps secrets in
another store uses theirs, whatever the project names).

```toml
[machine]
package_manager = "dnf"
[machine.secret_store]
kind = "command"
get = "op read op://Factory/{item}/notesPlain"
put = "op item edit {item} notesPlain=\"$(cat)\""
tools = ["op"]
```

## 6. This machine's record

`~/.config/software-factory/machine.toml` lists what this machine hosts: each part and its checkout. Setup adds a
part, teardown removes it, and teardown of `factory` removes the file with the rest of the factory's config.
A part set up by hand, with no record, is torn down by naming it: the factory is found by what is installed, a
project's part at its config's `checkout` (or `--checkout PATH`).

```
factory machine show                                    what this machine hosts, each part's pieces and steps
factory machine setup PART … [--role control-plane | --join URL --as ID --code CODE] [--dry-run]
factory machine teardown [PART …] [--checkout PATH] [--dry-run]   every part it hosts when none is named
factory machine resume PART                             lift production's pause (after a restore, with --no-resume)
factory machine step                                    the factory:machine block's command ($FACTORY_IN_DIRECTION, _PARTS)
```

Setup reads a project's `[machine]` and `[deploy]` as merged on its default branch (a checkout on the machine may
lag, as a deploy clone does); teardown reads the checkout the machine runs. `setup <owner>/<repo>:production`
refuses a place the environment doesn't admit and an instance another machine holds, before anything runs.

## 7. As a step in a flow

One script block, `factory:machine`, runs `factory machine step`: `setup` or `teardown` (its `direction` input) for
its `parts` input, so a project can build any flow around it (a notification after teardown, a health check after
setup). The command is the heart; the block adds nothing to it. A flow that tears down the control plane's `factory` part can't run on the engine it
removes, so the block runs in a session (`runs_in = ["session"]`).

## 8. Moving production between machines

No PR: the instances are live ([instances.md](instances.md)).

1. On the new machine: `install.sh <repo>:production` (the factory's install, then this setup) or
   `factory machine setup <repo>:production`. A new instance joins, on the release the others
   run, and resumes once it is up. To bring data, set up with `--no-resume`, restore the backup with the product's own
   restore command, then `factory machine resume <repo>:production`.
2. On the old machine: `factory machine teardown <repo>:production`. It pauses its instance, backs up, stops,
   removes the deployer and retires the instance.

To keep one instance's history across the move instead, tear down first, then set up with `--instance <name>` (or
`--take` it when the old machine is gone). One machine holds an instance at a time, and its deployer checks the hold
before every rollout, so there are never two deployers on one instance.

## 9. FamilyOffice, the first product

A PR to FamilyOffice, through its review gate. It moves its software-factory pin to the build that has `[machine]`.

- `[machine.production]`: checkout `~/FamilyOffice-prod`, secrets `.env.prod`. Pieces: `stack` (compose
  `infra/docker-compose.prod.yml`, project `familyoffice-prod`, built on start); `db` (postgres: one `pg_dumpall`,
  because its own `make backup` holds the app database only and Temporal's history would otherwise be lost); `own`
  (commands: install `make check-env-prod`; start `make smoke`, the deployer's bootstrap when not yet done and
  `make deploy-install`; backup `make backup`; stop `make deploy-uninstall`); `host` (host-service: the deployer's
  launchd and systemd names and the tailnet watchdog).
- `[machine.dev]`: checkout `~/Dev/FamilyOffice`. Pieces: `own` (install `make setup`), `db` (compose
  `infra/docker-compose.yml`, project `infra`) and `host` (the agent job runner and the fix runner). The dev stack
  itself (`make dev`) runs in its terminal and stops with it.
- `docs/deployment.md`: "Moving prod to another machine" becomes section 8 in its words.

## 10. Build order

1. Engine: `factory engine backup` and `factory engine uninstall`, with tests.
2. `sfactory/machine/`: the core (stages, plan, run), the `Kind` interface, the conformance suite, then the kinds
   `commands`, `compose`, `postgres`, `host-service` and `factory`; the record pause; `machine.toml`; the CLI.
3. `[machine]` in `config.py`, checked by `factory sdlc check`; the `factory:machine` block.
4. Docs: factory-toml.md (`[machine]`, "Moving to another machine"), fleet.md links here.
5. Proven without touching this machine: every kind against a throwaway Compose project with a Postgres (setup,
   backup, teardown, setup again); `--dry-run` of both directions against FamilyOffice's real configuration here.
6. FamilyOffice's PR (section 9).
7. When the principal says so: teardown on this Mac, then `install.sh` and setup on each new machine.

## Decided here (#221, confirmed by the principal on 2026-12-06)

- **Setup and teardown are factory commands run on the machine itself**, deterministic, in a fixed order of stages
  the factory owns.
- **Common work is the factory's, in kinds** (Compose, Postgres, host services, the factory itself, the record's
  pause), each one module with one interface and one conformance suite. A project declares its pieces and adds its
  own commands.
- **A product's own command wins over a kind** for its data.
- **Teardown backs up before it stops, and never deletes a checkout, a backup or a volume;** setup starts clean.
- **Secrets travel with a person.**
