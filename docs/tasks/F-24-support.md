# F-24 — Support: integration breaks found and repaired without domain knowledge

**Goal.** When an outside service a product calls changes (it moves an endpoint, puts up a bot wall, changes the
shape of its replies, goes down), the product's support desk notices it from the calls alone, tells a broken
integration from one bad input, and the project's Incident process repairs the client code through the normal gate.
Nothing in the factory knows what the service is for.

**Status.** Spec, direction decided (D-30). The design is to be written here, as part of F-24; this file is its
starting point. Only the integration-break slice is specified; the rest of F-24 (conversations, tickets, the support
agent's jobs, the module extracted from FamilyOffice's support desk) stays as the backlog row says.

**What exists (#417).** The support module, `factory_runtime.support`: one open case per cause, the operations tried, one
diagnosis, then a person, with its ports and conformance cases. The factory's engine runs it for runs, CI, pull requests
and production (docs/factory-sdlc.md, "Support"). What stays here: the detection this spec describes, as signals of that
module raised inside the product, and a product's own composition of it (its catalog, adapters, driver and a binding for
its database).

## Why: the case that started it (FamilyOffice, 2026-12-01)

TASE moved its fund data to a new API (`maya.tase.co.il/api/v1/funds/mutual/{id}`); the old host answered every call
with a bot-wall HTML page. The data client turned each failure into "no answer", so FamilyOffice's support desk saw
three per-fund "no price source" incidents and could not tell a moved API from three wrong fund numbers. A person
found the new endpoint by hand. The first draft of FamilyOffice's fix (its task 1.127) taught the desk about each
data provider (a known-good symbol per provider, provider-specific checks). That is the wrong level: the same break
can happen to any integration of any product, and none of the signals needs to know what the data means.

## Decided (D-30)

- **Detection lives in F-24's support module, as a library inside the product** (D-15 section 2): no separate
  container reading logs. It gets typed records at the send point, so there is no log parser and nothing to drift.
- **One structured record per outbound call**, made at the product's single send point per client: the
  integration's name, the operation (an endpoint template, never the raw URL with its inputs), the input key, the
  status, the content type, a digest of the reply's shape, the duration and the outcome. It is also written to the
  log as one line, so a person reading the log sees every call.
- **The module classifies without domain knowledge:**
  - the kind of failure: moved or gone (404, 410), refused or bot wall (401, 403, HTML where JSON was expected),
    outage (5xx, timeouts, connection errors), rate limited (429), shape changed (a 200 reply whose shape digest no
    longer matches the replies that used to succeed);
  - the scope: **integration-wide** (every input fails) or **one input** (this input fails while others succeed);
  - for a suspected integration-wide break with too little traffic to tell, it re-sends the **last request that
    succeeded** (recorded, read-only, charged to the product's call budget) instead of a hand-picked known-good input.
- **What it emits:** `incident.opened` with kind `integration.broken` or `integration.input_rejected` and an evidence
  bundle: the classification, the last good request and a sample of its reply, the failing request and a sample of
  its reply now, counts. The bundle is redacted by the project's rules before it leaves the product.
- **Who repairs:** a broken integration goes to the project's own **Incident process** (the template in its
  `.factory/processes/`, D-15): reproduce from the bundle, find what changed (the vendor's docs, the site's own
  network calls), fix the client, record a new test fixture from the real reply, the project's gate, its own
  deploy. The incident closes when the module sees that integration's calls succeed again.
- **A rejected input is the product's to resolve.** The module asks the product's resolver for that integration, if
  it registered one (FamilyOffice: search the listing and propose a correction the principal approves); with none,
  it escalates with the diagnosis.
- **Per project, as config, not code in the factory:** its integration names, where each client lives and how to
  test it, its call-budget wrapper, its redaction rules, its resolvers, and whether a repair PR may land itself.

## For the design to settle

1. **The record's schema** and the shape digest: which features of a reply it keeps (keys and types to a depth?),
   and how a digest change counts as drift rather than an optional field missing once.
2. **The thresholds:** how many failures, over how many distinct inputs and how long, make a scope call; whether they
   are the module's defaults with a per-integration override.
3. **The send-point hook:** a binding per HTTP client the products use (`requests`, `httpx`, a vendor library that
   hides its HTTP), and how a project proves every outbound call goes through it (FamilyOffice already has an
   invariant test for its call budget at the same points).
4. **Storage:** the last good request per operation and the recent records (the product's database through the
   storage port, or its key-value store), and how long they are kept.
5. **The hand-off to the Incident process:** how `incident.opened` reaches the project's process while the engine
   takes no inbound connections (the engine's event reader, the product's support API, or another source).
6. **The repair step:** one generic skill (`/factory:repair-integration`) with the project's nuances from config;
   what it may reach (F-72), and how its PR shows the gate ran.
7. **How FamilyOffice moves onto it** in the same change set: its data clients route through the hook, its listing
   resolver registers, its per-provider incident kinds and its `fix_runner.py` go away (FamilyOffice task 1.127).

## Done when

- A product's integration that starts answering 404, a bot-wall page, 5xx or a changed shape for every input raises
  one `integration.broken` incident with its evidence, and a single wrong input raises `integration.input_rejected`
  for that input only, in the module's tests with no domain in them.
- The project's Incident process turns an `integration.broken` bundle into a fix PR through the project's gate, and
  the incident closes on the first successful calls after the deploy.
- Replaying FamilyOffice's 2026-12-01 TASE break (recorded fixtures) gives one `integration.broken` incident for
  `tase_maya`, not three per-fund incidents.
