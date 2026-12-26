# One factory, many machines: identity from first principles

Asked by the principal on 2026-12-05, reviewing the production design: "why you call it 'this mac'? how is this
generic and scalable? rethink … from first principles", then "rethink also other places", then: "why we need [a fleet
file] in version control? the machines should reach each other in a configurable manner … the connectivity part should
be solved outside the system". This design sets the identities that every other part of the factory names things by.
[platform.md](platform.md) is the service, API and readings it is built on; [deployments.md](deployments.md) builds
on both. Setting a machine up and taking it out of service: [machines.md](machines.md).

## 1. What is wrong today

The factory was built as one engine on one machine (D-16). Since then the facts it handles come from several
machines: a laptop where sessions run, a home machine running the engine and production, and a mini PC running CI.
Each of these facts is named relative to the machine reading it:

| Where | Today | Why it breaks |
|---|---|---|
| Projects | `engine.toml repos = ["/Users/<me>/Dev/FamilyOffice", …]`: a project *is* a path | The same project on a second machine is a different project; a renamed folder loses its history |
| Costs | "every agent session **on this machine**" | Spend on any other laptop is invisible, so the budgets undercount |
| Runs and logs | "the latest runs … **on this machine**" | A run started elsewhere doesn't exist on the Desk |
| The Desk | listens on `127.0.0.1` only, and its Host check accepts only `localhost` | It can't be opened from a phone or another laptop, though every page is designed for 390 px |
| Links | `http://localhost:8243/…` for the Temporal UI | The link points at whoever clicks it, not at the engine |
| Time zone | "default: **this machine's**" | Schedules shift when the engine moves to a server in another zone |
| Schedules' home | "the machine that should run the schedules (**the home machine**, F-06)" | A role implied by where things happen to be installed |
| CI runners | the runner name defaults to the hostname; the pool is a label, not a machine | The Desk can't say which machine a pool is, nor what else that machine runs |
| Engine builds | "**this machine's** `current` build" | Other machines' builds and health are unknown |
| Production | "This Mac" (the first production draft) | Relative to the viewer, and two machines would both claim it |

## 2. Principles

1. **Identity is absolute.** A project is its repository (`<owner>/<repo>`). A machine is the id it joined with
   (`home-mbp`). An instance of a product is `<owner>/<repo>/<environment>/<instance>` (deployments.md). Paths,
   hostnames, `localhost` and "this" are local bindings, never identities.
2. **Observed facts are reported; only choices are configured.** A machine reports its cores, memory, OS, build and
   load. The principal chooses only its label and its roles.
3. **Every fact carries its source and its age:** which machine or provider reported it, and when (platform.md §5).
4. **Roles are assigned, not implied.** "Runs the schedules and the API", "runs agent sessions", "runs CI" are
   roles. Moving a role is a choice made on the Desk or the CLI, recorded in the action log.
5. **Connectivity is outside the system.** The factory knows URLs, not networks. Whether a URL is reached over a
   LAN, Tailscale, a VPN, a Cloudflare private network or only on the machine itself is the network's business, set
   up outside the factory, the way GitHub and the CI providers are reached today.
6. **The only door is the API.** Machines and clients talk to the control plane only through its API, with a token
   (platform.md §3). Temporal, its UI and the state files never leave the control plane's loopback.
7. **"Here" is computed, never stored.** A page may say "the Desk runs here".
8. **One machine is a fleet of one.** Today's setup has no special case, and nothing is built for later that today
   would have to fake.

## 3. The model

| Concept | What it is | Where it lives |
|---|---|---|
| **Control plane** | the one machine whose engine holds the registry, runs the schedules, the watcher and the API, and serves the Desk | the registry: the machine with the `control-plane` role |
| **Machine** | a computer that runs the factory and has joined: `home-mbp`, `minipc`, `laptop-2` | the **registry** on the control plane: its id, label and roles are chosen; everything else is reported |
| **Role** | `control-plane` (exactly one), `agents`, `ci`, `dev` | the registry |
| **Place** | where a product instance runs (deployments.md): a machine, a Kubernetes namespace or a cloud service. Only a machine is a fleet member; the others are described, not joined | the product's `.factory.toml [deploy]` |
| **Project** | `<owner>/<repo>` | the registry's project list (today's `engine.toml repos`, by repository instead of by path) |
| **Checkout** | (project, machine) → path | that machine's `engine.toml`: a binding, found or cloned, never an identity |
| **Reading** | (key, source, time) | the readings store (platform.md §5) |

Hosting production is not a role. A machine hosts production when a product's `[deploy]` places an instance on it,
and the Fleet page shows that from the places.

**The registry** is a table in the control plane's state (`state/registry.db`, SQLite, beside the action log). It is
not a file anyone edits:

- **Joining:** on the new machine, `factory fleet join <control-plane URL> --as minipc --code <one-time code>`. The
  code comes from the Fleet page or `factory engine fleet code`, is used once, ends when a newer one is made, and lasts engine.toml's `join_minutes` (15) unused. Joining exchanges it for the
  machine's own token (scope `machine`, platform.md §3). The machine then reports what it observes about itself.
- **Choosing:** the Fleet page, or `factory engine fleet set minipc --label "Home mini PC" --roles ci`, through the
  confirm page and the action log like every other action.
- **Leaving:** `factory fleet remove minipc` revokes its token. Its history keeps its id and label.
- **Projects in the registry:** a repository the forge can name. A `local/<folder>` id (a checkout without a remote)
  names spend and sessions on its own machine only and is never registered. A project is registered with the forge's
  own spelling of its id (GitHub's `nameWithOwner`), so two clones that spell the remote differently are one project.
- **Rules the registry enforces:** ids are unique and stable, lowercase letters, digits and hyphens; there is exactly one control plane; a machine's token
  can report only as that machine.
- **Backup and move:** `factory fleet export` prints the registry as TOML, without tokens, and `import` restores it on
  a new control plane, where machines join again. It is a backup and move tool, not where the truth is edited.

Products and CI name machines by id (`[ci.targets.pool] machines = ["minipc"]`, a place `machine = "home-mbp"`). The
Desk checks each id against the registry and shows an unknown one as a finding, the way the CI pages show a `[ci]`
name that matches no job.

## 4. Connectivity: URLs only

Each machine's `engine.toml` holds these keys (built 2026-12-05 but `control_plane_url`, which comes with joining).
Their defaults are what one machine needs, so none is written until a person sets it, and an older build that is
still draining never meets a key it doesn't know.

| Key | On | What it is |
|---|---|---|
| `machine` | every machine | this machine's fleet id (default: its host name as an id) |
| `control_plane_url` | a joined machine | the control plane's API as *this* machine reaches it (empty on the control plane, which reads its registry directly); `https://desk.<tailnet>` or a LAN or Cloudflare private address elsewhere |
| `listen` | the control plane | where its API and Desk listen: `127.0.0.1:8245` by default (only this machine), or an interface the principal's network exposes. Replaces `desk_port`. |
| `public_url` | the control plane | the address people and machines use. The Host and Origin checks accept exactly this; every link the Desk builds uses it; the Desk cookie is `Secure` when it is `https`. |
| `network_encrypts` | the control plane | `false` by default. Listening beyond loopback over plain `http` is refused unless this is `true`, which the principal sets for a network that encrypts itself (Tailscale, WireGuard). This keeps encryption the network's job without letting a token cross a LAN in clear text by accident. |
| `server_host`, `server_port` | the control plane | the engine's own Temporal, loopback only |
| `time_zone` | the control plane | the company's time zone: schedules and "today" on the Desk |

`repos` stays as it is: the checkouts on *this* machine, each a local binding whose project id is read from it
(sfactory/identity.py). A record is stamped with its machine when it leaves the machine (the factory agent's reports,
§5), not in each local store: everything in a machine's own stores is that machine's.

Every machine connects *out* to `control_plane_url`. Only the control plane accepts connections, and only on
`listen`. Today nothing changes: one machine, every URL local. The mini PC joins once whatever network the principal
chooses reaches the control plane.

## 5. How the machines talk

A joined machine runs the **factory agent** (a small service like today's worker loop) that speaks only to the API:

- **It reports** what it observes, each liveness beat (the heartbeat bound × 0.8, as a worker beats): load, its factory build, its CI runners, and its agent sessions'
  usage records. Each report goes to the readings store, stamped with the machine and the time. A machine that stops
  reporting reads as silent, with how long.
- **It pulls work** addressed to it, such as "upgrade the factory on this machine" or "send this run's log", and
  posts the result. Nothing ever connects in to a machine.
- **Costs** become the fleet's: usage records are keyed by machine, so "by machine" is one more grouping.
- **Runs and logs** stay where they ran. The run record names its machine; opening a log asks that machine's agent
  for it.
- **Production** is not read through the agent. A product's instances report through the record and their health
  URLs (deployments.md); a machine hosting production reports its own load like any other.

## 6. What changes, place by place

| Where | Becomes |
|---|---|
| Projects | the registry's projects by repository; each machine binds its checkout; history and costs keyed by repository |
| Costs | the fleet's spend, with a "by machine" grouping; the page says which machines reported and when |
| Runs | every machine's runs, each with its machine |
| The Desk | `listen` and `public_url`, with the same checks; usable from a phone wherever the network allows |
| Links | built from `public_url`. Temporal's UI is not linked from off the control plane: the Desk shows what the UI showed. |
| Time zone | the control plane's `engine.toml` `time_zone`: the company's, for schedules and "today" |
| Schedules | run on the `control-plane` machine (F-06 becomes a role) |
| CI | the pool names its machines (`[ci.targets.pool] machines = ["minipc"]`); runners are named `<machine>-<n>`; the CI pages show each machine and its load |
| Engine | every machine's factory build and health; "Upgrade" per machine, as work its agent pulls |
| A **Fleet** page (`/fleet`, the Machines tab of System) | one row per machine: roles, what runs on it (instances placed on it, CI runners, sessions, the engine), load, build, last report; "the Desk runs here" computed; join, set and remove |

## 7. Build order

The order is platform.md §6, which covers all three designs.

## Decided here (D-36, for the principal to confirm)

- **Machines join a registry on the control plane.** Observed facts are reported; only labels and roles are chosen,
  as Desk and CLI actions with the action log as their history. There is no fleet file in version control.
- **A machine is a fleet member; a place is where an instance runs.** A place may be a machine, a cluster or a cloud
  service.
- **The factory knows URLs, never networks.** Connectivity (local only, a LAN, Tailscale, a VPN, a Cloudflare private
  network) is set up outside it. The API is the only door, and Temporal stays on loopback.
