# AI access: one place for every model the factory and its products use

Status: proposed, for the principal's read. Priority: now (2026-12-15). Task F-41; the house stack's "LiteLLM for every
model call" (F-40, VISION). Nothing here is built; the design ends in open questions the principal decides.

## The problem

AI is reached from four kinds of caller, and each grew its own idea of "which model, what it costs, who may spend":

1. **A flow's agent step**: a coding or design session on a client (Claude Code today, Codex or another tomorrow), in a
   sandbox. It runs a command the config spells out (`[agent] command`, `model_args`, `result`, `isolation`).
2. **The factory's own small AI passes**: a decision's brief, a "written" view of a run, the sandbox probe, the efficiency
   scan. One cheap call, no sandbox.
3. **A product's own AI work**: FamilyOffice's agents and Chief of Staff, as typed jobs on a backend (LiteLLM per call, a
   subscription session that claims the job, or off).
4. **The accounting under all three**: what was spent (on the subscription or billed), the budget, the unattended switch.

Today the facts about a model are in many places:

| Fact | Where it lives now |
|---|---|
| the tier names (`opus`, `sonnet`, `haiku`) | the factory catalog (`catalog.toml models`); FamilyOffice has another pair, `FULL` and `FAST` (`common/llm/models.py`) |
| the small model | was a literal `"haiku"` in five places; the catalog's `cheap_model` now (the first one gathered) |
| tier → concrete model id | `flow.py` derives it from the price table; FamilyOffice from `LLM_FULL_MODELS` / `LLM_FAST_MODELS` |
| prices | two tables in the factory (`usage.py` by exact id, `efficiency.py` by pattern), `[cost]` settings, and FamilyOffice's own usage and cost models |
| how a client takes a model | `[agent] model_args`, and the agent command |
| plan usage windows (subscription) | read from Claude Code transcripts in `usage.py`; FamilyOffice's `PlanSource` adapters per client |
| the budget and the off switch | the factory's spend switch (F-25) and cost caps; FamilyOffice's `LLMSettings` budget gate (`common/llm/control.py`) |
| display names | the Desk's pages |

Two vocabularies, two cost systems, two switches, and a client that is spelled out in a command, so a second client
(or a second provider) means finding every place. A rule we hold elsewhere says one owner per fact; here there are
about eight owners of "which model".

## The picture

```
callers                      ONE module: the AI port (a runtime module, F-43's shape)              backends
 a flow's agent step ─┐   ┌────────────────────────────────────────────────────────────────┐   ┌ worker: a session on a client
 a factory AI pass  ──┼──▶│ job (typed: prompt, tier, output model) ─▶ route ─▶ run ─▶ check │──▶│   (Claude Code, Codex, …) in the sandbox
 a product's AI work ─┘   │          ▲                 ▲        ▲              ▲             │   ├ api: LiteLLM, per call, tiers with failover
                          │  registry: tiers → ids,    │        │   spend gate: budget,       │   └ off
                          │  prices, limits (one table)│        │   unattended switch         │
                          │          routing: job type / agent → backend, tier, limits        │
                          │          usage: every call recorded; plan windows per client       │
                          └────────────────────────────────────────────────────────────────┘
 the project says (`[ai]` in .factory.toml, small): default backend, budget, tier overrides
```

Every caller hands over a **typed job**; the port decides the backend by configuration, never by code, checks the answer
against the job's output model so behaviour holds on any backend, and records the call. This is FamilyOffice's
agent-operated-office architecture (`docs/architecture/agent-operated-office.md`), lifted: what exists there and works
(routing with exceptions, subscription-first with a fallback, plan-window reading with "unknown is not full", a budget
gate that fails open) is the donor; the factory's own callers become its first users.

## What is one place, and what stays a project's

- **One registry**: tiers, the concrete model per client and provider, prices, context limits. Prices and limits come
  from LiteLLM's maintained model data (a vendored snapshot refreshed by a command, with local overrides), so the two
  factory tables and FamilyOffice's collapse into one and a model we have not heard of is priced.
- **One routing table** (the donor's `RoutingTable`: office defaults, then job type, then agent): every switch (everything
  to the subscription, one job type to another tier, a different client) is one line.
- **One spend gate**: the factory's spend switch, cost caps and budgets, and the product's budget gate are the same
  module; the budget is a property of spend, not of the caller.
- **One usage record and one adapter per client** for plan windows (Claude's 5-hour and 7-day, Codex's primary and
  secondary), shared by the Desk's cost pages and the products' Costs page.
- **What stays the project's**: its job types (what it asks), its prompts and skills, its output models, its budget numbers
  and exceptions in `[ai]`. Nothing about a provider, a client or a price.

## Where LiteLLM fits, and where it does not

- **Yes: the registry data and the `api` backend.** Its model price and limit data is maintained across providers, and its
  client and router give failover, retries and caching for a call we make. FamilyOffice already runs it that way.
- **Yes, optional: a gateway in front of any client** (a LiteLLM proxy) for one place for keys, per-key budgets and spend
  logs across every tool. It is a service to run; the design makes it a deployment choice, not a requirement.
- **No: as what runs a coding-agent session.** A coding agent is a client with its own loop, tools, sandbox and
  permission layer. The `worker` backend runs it (the sandbox format, the probe and the guard are that backend's, and stay
  as built); LiteLLM sits behind the client, if anywhere.
- **Where it lives**: a runtime module (D-1 allows Pydantic, Temporal and LiteLLM there). The factory's stdlib-only plugin
  reads the registry as a data file (the vendored snapshot plus overrides) and never imports LiteLLM.

## Slices, each contract tests first

1. **The registry.** One table (snapshot plus overrides), the tiers, `cheap_model` folded in; `usage.py`, `efficiency.py`,
   `flow.py` and the Desk read it; the factory's two price tables go. No service, no new dependency in the plugin.
2. **One spend gate.** The factory's switch, caps and budgets and the product's gate become the one module and one record.
3. **The AI port lifted.** The job model, routing, backends, validation and plan-window adapters from FamilyOffice's
   `common/llm` and `common/agent_jobs` into the runtime module, with the module's conformance suite; FamilyOffice switches
   onto it as it will onto the decisions module, its tests unchanged.
4. **The factory's callers as jobs.** The small AI passes first, then an agent step: the engine's agent activity hands the
   port a job, and `[agent]` (command, model arguments, result format, isolation) becomes the worker backend's own config.
   Backends per step, subscription first with a fallback, and the plan windows, all by configuration.
5. **A gateway**, only if the principal wants one.

## Open questions

1. **Tier names.** The factory says `opus`/`sonnet`/`haiku` (Claude's names, on every flow and in the Desk); FamilyOffice
   says `FULL`/`FAST`. Neutral tiers (top, standard, small) are agnostic to the provider but touch every flow setting that
   names a model. *Recommendation*: neutral tiers in the registry, the old names kept as aliases so no flow changes.
2. **Should an agent step become a job at all?** A coding session is long, tool-using and sandboxed, unlike a drafted
   answer. As a job on the `worker` backend it gains routing, budgets and fallback (a step could run on the API when the
   plan window is full); it risks forcing a short-answer shape on something that is not. *Recommendation*: yes, with the
   worker backend owning the client and sandbox exactly as built, and typed output optional for a step.
3. **A gateway or not.** One LiteLLM proxy gives central keys, per-key budgets and logs for every client, at the price of a
   service on every machine and a new failure point. *Recommendation*: not now; slice 5 only on a need.
4. **Prices: snapshot or live.** A vendored snapshot is reproducible and works offline, and goes stale; a live fetch is
   fresh and adds a network dependency to a cost page. *Recommendation*: the snapshot, refreshed by a command and by a
   scheduled flow, with local overrides for a contract rate.
5. **Subscription first, then pay per call: the factory's default?** FamilyOffice runs it so (a window near its limit
   diverts a job). For the factory's unattended runs that means spending real money without a person's yes when the plan
   is full. *Recommendation*: the factory's default is `worker` only with the spend switch deciding, never an automatic
   fallback to billed, until the principal sets a budget.
6. **Keys.** One place for API keys, and agents never see them (a sandboxed agent session does not need a provider key; the
   `api` backend runs outside it). Where that store is (the engine's config, the machine's keychain, the product's
   secrets) is a choice the principal should make once.
7. **How the lift lands on FamilyOffice.** The decisions module's route (a contract suite, then a switch with the product's
   tests unchanged) is the model. The cost: its `LLM_*` environment and routing file become `[ai]`, and its Costs page reads
   the shared record. Is that the order the principal wants against the Feature delivery work already open there?
8. **Other agent clients.** The worker backend and the plan-window adapters are built for more than Claude Code, but only
   Claude Code is tested. Does the principal want Codex (or another) proven in slice 4, or later?
9. **What the factory's own cost pages keep.** They read Claude Code transcripts today (the subscription's usage is only
   there). With one usage record, the transcripts become one adapter among others; the plan-versus-billed split must stay.

## What this does not change

The sandbox, the guard hook, the deterministic box check and the probe (`agentsandbox`, `agentprobe`) are the worker
backend's and stay as built; the probe takes its model from the registry instead of the catalog's one line. Flows, steps
and the decisions module are untouched.
