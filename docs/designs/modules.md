# Design: runtime modules — who runs what, and how a module is built

The rules every building block in `runtime/` (F-42) follows, and the boundary between the factory and the products
it builds (D-15, D-16). It applies to the pieces already moved (the Temporal core, the process engine) and to every
piece still to come: agent jobs (F-41), decisions (F-13), support (F-24), notifications and triggers. It is written
for any framework: Temporal is today's choice for durable work, and the same shape holds for whatever comes next.

## The picture

The factory is a construction company; each project is a house it builds and maintains.

| In the picture | What it is |
|---|---|
| The company's office | the Factory Desk: see and configure, never the day-to-day work (D-13) |
| The night crew and its notebook | the factory engine and its own Temporal: development work that runs unattended |
| A house | a project, for example FamilyOffice |
| Living in the house | the project's production: its containers, its Temporal, its data, its users |
| Appliances the company supplies | runtime modules: the same code in every house |
| The plug type | a port: what an appliance needs (durable work, storage, a channel to a person …) |
| The adapter for a socket type | a binding: a port served by one framework (Temporal, Postgres, FastAPI …) |
| The house's fuse box | the composition root: the one place a house lists its appliances and their adapters |
| The safety certificate | a conformance suite: a binding is used only once it passes |

## 1. Who runs what (D-15)

**The factory supplies; each product runs its own production.** The factory never operates anything a product's
users depend on. It reaches a product only through that product's repo: PRs, CI and the product's own deploy.

| Side | Runs | Owned and operated by |
|---|---|---|
| Development | the engine, its Temporal, the Desk, agent sessions in worktrees, the tower | the factory, one set per machine (D-16) |
| Production | the product's containers, its Temporal, its database, its runtime modules | the product, one set per product |

Why the line sits there:
- **Uptime.** The factory runs on a laptop that sleeps, upgrades and takes no inbound connections. A product's users
  must never wait on it.
- **Data.** A module's records live in the product's database, in the same transactions as the product's own (a
  support ticket and the client's account change together), behind one backup and one privacy boundary.
- **Durable work.** A module's long waits live in the product's Temporal, next to the product's workflows, and pass
  the product's replay check before every deploy.
- **Blast radius.** A factory bug reaches a product only when that product moves its pin by PR, through its own CI,
  and it rolls back alone.

The cost is a copy per product and an upgrade per product. At one principal's scale that is cheap, and the upgrade
run (F-01) moves the pin.

**The one run-time link allowed between products** is a typed call between two Temporals, each run by its owner
(Temporal Nexus), and only when a design names the need. Nothing needs one today.

## 2. Library by default, a container only with a reason

A module runs **inside the product's own processes**: its workflows and activities on the product's worker, its
routes in the product's API, its tables in the product's database. One deploy, one replay check, one rollback, no new
endpoint, no network call between a module and the product it serves.

A module ships as **its own container**, which the product still runs in its own compose, only when its design names
one of these:

| Reason | Example |
|---|---|
| it scales separately from the product | a burst of inbound messages that would starve the worker |
| it needs another language or runtime | a model server |
| its dependencies are too heavy or conflict with the product's | a browser for scraping |
| it must be isolated | it runs untrusted code |

Either way the product runs it (section 1).

## 3. The shape of a module

A module has four layers. Only the last two know any framework.

1. **Core: plain Python, no framework imports.** The module's rules and state machine. It works as "given the state
   and what just happened, return what to do next", so it is tested in milliseconds without a server. For support:
   a ticket's states (open, waiting on the client, answered, closed), reply deadlines and routing; next actions such
   as "send this message", "wait for the client's reply, at most 3 days", "emit `support.escalated`".
2. **Ports: what the core needs**, each a short typed interface (`typing.Protocol`) the module declares. A port says
   what is needed ("wait until this event or 3 days"), never how a framework does it.
3. **Bindings: a port served by one framework.** Thin code that turns the core's next actions into framework calls.
   Each binding uses the framework's own extension point, so the product composes it the way the framework intends:
   a Temporal plugin, a FastAPI router, a set of migrations.
4. **Composition root: one per product, in the product's code.** It lists the modules the product uses, picks the
   binding for each port and passes the product's settings and adapters in. From that one list it builds the
   product's worker definition, its API app and its migrations, so they cannot disagree.

Where a module's flow is a sequence of steps, it is written as a process file and run by the process module, and the
module adds its own step types (`StepType`); it does not write a second interpreter.

**Package layout** (one package, `factory-runtime`, one version for the whole factory, D-2):

```
factory_runtime/<module>/
├── core/            rules, state machine, models — standard library and pydantic only
├── ports.py         the Protocols the core needs
├── events.py        the events it emits and listens for
├── bindings/
│   ├── temporal/    workflows, activities, step types, and its Temporal plugin
│   ├── postgres/    tables and migrations
│   └── fastapi/     routes, when it has any
└── testing/         fakes for each port, and the module's conformance cases
```

A framework's dependency is an optional extra (`factory-runtime[temporal]`), so a core never pulls a framework in.

**Checked in CI** (`runtime/tests/test_module_contract.py`, `factory_runtime/testing/contract.py`): a package with a `core/`
is a module. Its `core/`, `ports.py` and `events.py` import only the standard library, pydantic and its own core, ports and
events, and read no environment; its bindings may import its core and ports, never the reverse; no module imports another,
except `factory_runtime.temporal` and, in bindings, the process module's step-type API (the one cross-import this section
needs: a module adds its own step types). The packages that predate the contract (`process`, `temporal`, `testing`) are
listed as exempt in the check, not skipped silently.

**A module never:**
- reads a product's config (everything comes in as arguments, as the Temporal core already does);
- imports another module (they talk through events, section 6);
- names a product's domain.

## 4. Ports and today's bindings

| Port | What the core asks for | Default binding (house stack, F-40) |
|---|---|---|
| Durable execution | run steps that survive crashes, retry, wait for an event or a time, take a person's answer | Temporal |
| Storage | save and query the module's records, in the product's transaction | Postgres |
| API | receive requests and webhooks | FastAPI |
| Channels | reach a person: send, and receive their reply | Telegram, email |
| AI | a typed job: draft, classify, decide | F-41's backends: a subscription session, LiteLLM, or off |
| Events | tell other modules and processes what happened | the process engine's named events |

**Frameworks are never hidden from their bindings.** There is no common layer over Temporal (or any framework) that
offers only what every framework shares. A binding uses all of its framework: Temporal's replay, versioning, signals
and schedules. The core is what never sees the framework. That is how "Temporal is the house stack" and "any
framework can come next" hold together: a new framework is a new binding, and the cores do not change.

**A second binding is written only when a second framework is chosen.** The shape keeps a switch cheap; nobody
builds for a framework no product uses.

## 5. Conformance suites

Each port ships one shared test suite, written against the port, not a framework. A binding is accepted only when the
suite passes. The suites are the modules' guarantee that a binding behaves the same as any other, and that a
product's fakes in tests behave like production.

The process engine's golden runs (`factory_runtime.testing.golden`) are the first such suite: every step type and
option, compared command by command. Temporal-only checks (the replay check, the patch report) stay in the Temporal
binding.

## 6. Modules talk through events

A module never calls another module. It emits a named event (`support.escalated`, `decision.answered`), and any
module or process that listens starts or continues. The names are the same vocabulary the SDLC's processes use
(F-26), each documented in the module's `events.py`. Inside a product, the durable-execution binding delivers them;
with Temporal, signal-with-start.

## 7. Versions, upgrades and migrations

- **One pin per product**, the same commit as its action pin (D-2), moved by an upgrade PR (F-01).
- **A module's tables** are migrations that run in the product's own migration step, before its worker starts.
- **The replay check** builds from the product's one worker definition, so it covers every module's workflows.
- **A change that would break open runs** is a breaking change for the module: the release notes say so, and the
  upgrade run classifies it as risky.

## 8. The factory engine is a house too

The engine is built from the same modules and bindings, with its own composition root: the process module with the
SDLC's step types (F-26), the Temporal binding with its worker definition and replay check, and Pinned worker
versioning for its own upgrades. Its Temporal and a product's Temporal are two installations of one kit, run by
different owners.

## 9. Where `runtime/` stands

| Today | Becomes |
|---|---|
| `factory_runtime.temporal` (settings, client, converter, sandbox, worker definition, replay check) | the Temporal binding's base, shared by every module's Temporal binding |
| `factory_runtime.process` | the process module: a core (step interpreter, conditions, templates; today they import `temporalio.workflow` for a few calls) and its Temporal binding, proven by the golden runs |
| `factory_runtime.testing` | the test kit; the golden runs become the durable-execution conformance suite |
| `factory_runtime.support` | built in this shape (#417): a framework-free core, its ports, a SQLite and a command binding with their conformance cases. The factory's engine is its first system; a product composes its own |
| Agent jobs, decisions, notifications, triggers (in FamilyOffice), and its support desk | modules written in this shape when their tasks move them (F-41, F-13); the desk adopts `factory_runtime.support` (F-24) |
| The engine's hand-written team workflow | the process module with factory step types, built from a worker definition (F-26) |

## Build order

1. **This design and the boundary** (D-15, D-16).
2. **The contract in code:** the module layout, the port Protocols, the test kit's fakes and conformance base, and a
   check that a core imports no framework.
3. **The process module in the shape:** core and Temporal binding split, golden runs unchanged, FamilyOffice moved to
   the new imports in the same change.
4. **The engine on the kit:** its composition root, its worker definition and the replay check (with F-26's step
   types).
5. **Each later module with its task:** agent jobs (F-41), decisions (F-13), support (built: #417; a product's adoption is F-24), notifications, triggers.

## Tests that prove it

- A core imports no framework (a static check in the runtime's CI).
- Every binding passes its port's conformance suite.
- A product's worker definition, API and migrations are built from one composition root (a test in the product).
- No module imports another.

## Out of scope

- Running anything for a product (section 1).
- A second binding for any port before a product needs one.
- Cross-product calls (Nexus) before a design names the need.
