---
name: practice-testing
description: "Best practice for writing tests: one tier per test, behaviour over inventory, no paid calls in CI, factory fixtures, deterministic time, failing test first. Use when writing or reviewing a test, a test plan in a design, or a bug fix."
metadata:
  department: design
---

# Testing practice

The reviewer reads `references/checks.md` (its test is `references/fixture.md`); the project's addendum (tier names, markers, run commands, fixture index) is shown by `factory practices show testing`.

## Digest

- testing.one-tier: Give every test exactly one tier (unit, integration or end-to-end), the lowest one that exercises what the test needs, and mark it the way the project's CLAUDE.md says.
- testing.behaviour: Assert behaviour and invariants the code promises, derived from the test's own inputs or a stated contract, never "what it returns today".
- testing.no-inventory: assert membership, ordering or a floor for anything extensible (registered items, enum members, seed rows, response keys), never its exact set or count; a declared contract or schema test with exact keys is allowed.
- testing.no-live-calls: keep paid and live external calls out of CI by faking them at the client boundary (code under test uses a gateway fake); a test that needs the real service is gated and marked, and runs only on request.
- testing.fixtures: Build test data with factories that take defaults and overrides, unique per test, and never rely on shared mutable state or on test order.
- testing.deterministic: Inject the clock, the random seed and id generation, and drive time with events or a controlled clock; never read the real time, sleep, wait for a time tuned to the machine's speed, or depend on a generated value.
- testing.real-subject: Never mock the thing under test or the layer it is meant to prove; fake only what is outside it, and keep one test through the real layers.
- testing.figures: Test every rendered or computed figure (money, rates, totals, dates, units) against a value worked out by hand in the test, with the tolerance or rounding rule stated.
- testing.unknown-is-unknown: Assert a missing or unavailable input as absent and reported, and the failure paths (empty input, one of many failing, each error the design promises) beside the happy one.
- testing.no-flaky: Fix a flaky test or quarantine it with an owner and a deadline; never retry it into green.
- testing.red-first: a bug fix starts with a test that fails for the reported cause; see every new test fail once for the right reason.
- testing.no-disabled: a skipped or focused test carries a reason and an owner and is never committed focused (`.only`).
- testing.proof-plan: State in a design how each acceptance criterion is proven: which test, at which tier, asserting what.

## Why and how

**Tier by need, not by habit.** Pure logic is a unit test; a real store, queue or HTTP layer is integration; a user-visible flow across layers is end-to-end. A higher tier than needed is slow and brittle; a lower one proves nothing about the seam. A test that mocks the seam it claims to cover is the low-tier test in a high-tier name.

**Invariants over inventory.** A test that lists every registered item fails when someone adds a legitimate one and says nothing when one breaks. Assert what must stay true (every item has an owner, ids are unique, output is sorted). Copying an expected value from a first run pins a bug as the spec; derive it from the inputs and show the arithmetic in a comment.

**No live calls.** CI must cost nothing and need no network. Fake the provider at the client boundary (the project's own client class or the model gateway), not by patching the code under test. A live test carries a marker CI never selects, and a run command that names it.

**Time, randomness, ids.** A sleep, or a wait sized to how fast the machine ran today, is a guess that turns flaky on a slower one: wait on the event the code emits, or advance a controlled clock. Where only polling can tell, poll the condition under a deadline that bounds failure alone: the test passes the moment the condition holds, and its result never depends on the deadline's value (`principles.no-magic-values`). Freeze or inject the clock for anything near a boundary (midnight, month end, a timezone shift, a daylight-saving day); seed the generator; assert on ids the test supplied.

**Fixtures.** A factory builds a valid object and lets a test override only what it is about, so the test shows what matters. Shared mutable state couples tests: one passes alone and fails in a suite, or the reverse. Prefer a fresh value or a rolled-back transaction per test.

**Figures.** A rendered number is a claim to a person. Test the value after formatting (rounding, units, sign, locale, currency), with an explicit tolerance for floats (exact money: `data-layer.exact-numbers`); check the empty and the one-row case, where totals and averages break.

**Flaky.** A retry hides a race, an ordering or a clock dependency until it costs a release. Quarantine means skipped with a reason, an owner and a date in the tracker, and a check that fails when the date passes; then find the cause.

**No disabled.** A skip hides a failure and a focused test (`.only`) silently stops the rest running: a skip names its reason and owner, a focus never reaches a commit.

**Unknown is unknown.** Missing is not zero: see `frontend.missing-not-zero` and `data-layer.exact-numbers`; here assert only that the test checks the absent case.

**Red first.** The failing test is the bug report in executable form: it must fail on the unfixed code for the reported reason, or a test written after the fix may pass for another reason. For every new test, break the code (or invert the assertion) once and watch it fail with a message that names the cause. A test with no assertion, or one that only checks "did not raise", passes forever.
