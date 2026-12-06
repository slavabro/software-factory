# Setting up and leaving a machine

Asked by the principal on 2026-12-06: "close the running sessions of prod and dev on this laptop of both the
factory and the family office, and bring both up … on two other machines, one for all prod and one for dev", then
"it should be implemented generically as setup and teardown scripts for each machine and be part of the factory …
the basis to such workflow … where the code/script is the heart of it, and then it should be given to the family
office". Builds on [fleet.md](fleet.md) (machines, roles, joining) and [deployments.md](deployments.md) (instances
and their places).

## 1. What is wrong today

Bringing a machine into service, or taking it out, is a list of commands in two places that nobody runs the same way
twice:

| Part | Today |
|---|---|
| The factory on a new machine | `install.sh`, then `factory engine install` or `factory fleet join`, each remembered by hand |
| The factory leaving a machine | nothing: `factory engine stop` keeps every service file, container, volume, build and token |
| A product's production | its own runbook (FamilyOffice: "Moving prod to another machine", six manual steps across two boxes) |
| A product's dev | its own scripts (`kill_all_dev.sh`), dev databases left in Docker |
| Things a product installed on the host | timers and watchdogs (launchd, systemd) that only their author remembers |

So a machine is never left clean, a new one is set up from memory, and the order that matters (pause before the
backup, the old deployer gone before the new one resumes) lives in prose.

## 2. Principles

1. **One command per direction, run on the machine itself.** `factory machine setup` and `factory machine teardown`.
   The CLI acts only on the machine it runs on (platform.md); nothing reaches into another machine.
2. **The factory knows the order; each product knows its own steps.** The factory never names a product's paths,
   services or commands. A product says them in its `.factory.toml`, the way it says its `[verify]` commands.
3. **What a machine hosts is decided elsewhere.** Its fleet roles (fleet.md) decide the factory's part; a product's
   `[deploy]` places decide where its production runs. Setup and teardown read those and never store them again.
4. **Leaving never loses data.** Teardown backs up before it removes, refuses while work exists nowhere else, and
   prints what it would do before it does it.
5. **Starting is clean.** Setup starts what the machine hosts empty, or from a backup when asked. Data moves only on
   purpose.
6. **Secrets travel with a person, never in a backup.** A backup holds no secret. Setup checks that each secret file a
   product needs exists, and says which one is missing.
7. **The script is the heart; a flow is how people run it.** The commands work alone, and two blocks and two starter
   flows wrap them, so a project gets the same steps with an approval, a record and the Desk.

## 3. The model

| Concept | What it is | Where it lives |
|---|---|---|
| **Setup** | bring this machine into service for everything it hosts | `factory machine setup` |
| **Teardown** | take this machine out of service: back up, stop, remove | `factory machine teardown` |
| **The factory's part** | install the engine (control plane) or join the fleet (any other machine); on teardown, back up and uninstall the engine, or leave the fleet | factory code: `sfactory/machine.py`, calling `factory engine …` and `factory fleet …` |
| **A product's part** | its commands for what it hosts here: `production` (an instance placed on this machine) and `dev` (a dev checkout) | the product's `.factory.toml` `[machine.production]`, `[machine.dev]` |
| **A backup** | one archive per part, kept on the machine being left | the factory's in `~/.local/share/software-factory/backups/`; a product's where its own backup command puts it |

### What a machine hosts

| Part | Hosted here when |
|---|---|
| the factory, as control plane | this machine has the `control-plane` role (it holds the registry) |
| the factory, as a member | it joined the fleet (`agents`, `ci`, `dev` roles) |
| a product's production | one of the product's `[deploy]` instances names this machine in its `places` |
| a product's dev | a checkout of the product is in this machine's `engine.toml` `repos`, and the machine has the `dev` role |

`factory machine show` prints that list for this machine, from those sources.

## 4. The commands

```
factory machine show                          what this machine hosts, and each part's setup and teardown
factory machine setup    [--part P …] [--yes] bring up every part (or the ones named) this machine should host
factory machine teardown [--part P …] [--yes] back up and remove every part (or the ones named) that runs here
```

A part is `factory`, `<owner>/<repo>:production` or `<owner>/<repo>:dev`. Without `--yes`, both commands print the
plan (each part, each command, in order) and change nothing.

**Setup, in order:**
1. **Checks:** Python 3.11+, Docker with Compose v2, git, `gh` logged in, the agent CLI (for `agents`). Each missing
   tool is named with how to get it. Nothing starts until all pass.
2. **The factory:** on the control plane, `factory engine install`; elsewhere, `factory fleet join URL --as ID
   --code CODE` (the code from the control plane's Fleet page).
3. **Each product's production**, then **each product's dev**: clone to its `checkout` when missing, check its
   `secrets` exist, then run its `setup` commands in the checkout. A failed command stops that part and says which.

**Teardown, in order (the reverse):**
1. **Each product's dev**, then **each product's production**: run its `teardown` commands in the checkout. The
   contract a product's teardown keeps: back up its data first, stop its services, remove everything it installed on
   the host (timers, watchdogs), leave its checkout and its backups.
2. **The factory:** `factory engine uninstall` on the control plane (it backs up first: Temporal's databases, the
   state, `engine.toml`; never a token), or leave the fleet elsewhere. Refused while an engine worktree holds work on
   no remote.
3. **What is left** is printed: the backups (paths and sizes) and the checkouts, which teardown never deletes.

Leaving the control plane leaves every other machine without one. Teardown says so and names them; they join the new
control plane after its setup.

## 5. A product's part: `[machine]` in `.factory.toml`

```toml
[machine.production]            # run when one of [deploy]'s instances is placed on this machine
checkout = "~/MyApp-prod"       # its own clone; setup clones the repo here when missing
secrets = [".env.prod"]         # files setup requires in the checkout; never in a backup, never copied by the factory
setup = ["make up", "make smoke", "make deploy-install"]
teardown = ["make deploy-pause REASON=leaving", "make backup", "make deploy-uninstall", "make down"]

[machine.dev]                   # run when this machine is a dev machine with a checkout of the repo
setup = ["make setup"]
teardown = ["make dev-down"]
```

- Commands run in the checkout with `sh -c`, one after another; each sees `$FACTORY_MACHINE` (this machine's id) and
  `$FACTORY_PART`.
- `factory sdlc check` (the product's CI) validates the section: known keys, lists of strings, a `checkout` for
  `production`.
- A product without the section has nothing to set up or tear down here; `show` says so.

## 6. As flows: blocks and starters

| Block | Kind | Does |
|---|---|---|
| `factory:machine-setup` | script | `factory machine setup --yes` for the run's parts (input `parts`, default all) |
| `factory:machine-teardown` | script | `factory machine teardown --yes` for the run's parts; `touches = "deploy"` |

| Starter | Steps |
|---|---|
| `set-up-machine` | Show the plan → Set up → Check health (each production instance's `[deploy]` health URL answers) |
| `leave-machine` | Show the plan → You decide (the plan in full) → Tear down → Report what is left |

Both run **in a session on the machine itself** (`runs_in = ["session"]`, `/factory:run leave-machine`): a teardown
of the control plane would remove the engine running it, and a new machine has no engine yet. A project copies a
starter with `factory sdlc new leave-machine --from leave-machine` and changes it like any flow: an extra approval,
a notification, a step of its own.

## 7. Moving production between machines

A move is two runs on two machines, and the product's own pause keeps them safe:

1. On the old machine, `leave-machine` for `<repo>:production`. The product's teardown pauses its deploys on the
   record (deployments.md §4) before it backs up and stops, so the pause holds every machine.
2. Change the instance's `places` to the new machine (a PR, or the Desk's Production page).
3. On the new machine, `set-up-machine`. It starts the product clean; to bring the data, restore the backup with the
   product's own restore command before resuming. The product's setup ends by resuming its deploys.

The old deployer is gone before the new one resumes, so there are never two deployers on one production.

## 8. FamilyOffice, as the first product

Delivered as a PR to FamilyOffice, through its review gate:

- `[machine.production]`: `checkout = "~/FamilyOffice-prod"`, `secrets = [".env.prod"]`;
  setup `make check-env-prod`, `make up`, `make smoke`, `python3 scripts/deployer.py bootstrap`,
  `make deploy-install`, `make deploy-resume`;
  teardown `make deploy-pause REASON="leaving <machine>"`, `make backup`, `make deploy-uninstall`, `make down`, and
  its host extras (the Tailscale watchdog, the fix runner, the agent job runner) through one `make host-uninstall`.
- `[machine.dev]`: setup `make setup`; teardown `scripts/kill_all_dev.sh` and `make dev-down` (stops its dev
  databases, data kept).
- `.factory/processes/`: `set-up-machine.json` and `leave-machine.json` from the starters.
- `docs/deployment.md`: "Moving prod to another machine" becomes the two flows and section 7 above.

## 9. Build order

1. **Factory:** `factory engine backup` and `factory engine uninstall` (the engine's own part, with tests).
2. **Factory:** `sfactory/machine.py` (`show`, `setup`, `teardown`), the `[machine]` section in `config.py` and
   `factory sdlc check`, tests with a stand-in product.
3. **Factory:** the two blocks and two starters, each run through every step in a fresh repo (the starters' test).
4. **Docs:** factory-toml.md (`[machine]`, and "Moving to another machine" points here), fleet.md links here.
5. **FamilyOffice:** the PR in section 8.
6. **This Mac:** `leave-machine` for both projects. Then, on each new machine, `install.sh` and `set-up-machine`.

## Decided here (#221, for the principal to confirm)

- **Setup and teardown are factory commands run on the machine itself;** the factory knows the order, and each
  product supplies its steps in `.factory.toml [machine]`.
- **What a machine hosts is read, never stored again:** fleet roles for the factory, `[deploy]` places for
  production, `repos` and the `dev` role for dev.
- **Teardown backs up before it removes, and never deletes a checkout or a backup;** setup starts clean unless a
  restore is asked for.
- **Secrets travel with a person:** never in a backup, checked by setup.
- **The flows are starters run in a session on the machine,** never on the engine.
