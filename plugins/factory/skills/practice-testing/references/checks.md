# Testing checks

## Design checks

- testing.proof-plan: every acceptance criterion names the test that proves it, at which tier, asserting what value or invariant; a criterion with no test, or proven only by "manual check" where a test is possible, is a finding.
- testing.one-tier, testing.real-subject: each test is at the lowest tier that exercises what it claims; the flow a feature adds has at least one test through the real layers it crosses, with only external systems faked.
- testing.no-live-calls: the plan names no paid or live call in the default run; any live test is marked and gated.
- testing.unknown-is-unknown, testing.figures: the plan covers the empty input, one-of-many failing, each error the design promises, a missing value, and every figure the feature computes or shows with its expected value worked out.
- testing.red-first: a design for a bug fix lists the failing test that reproduces the bug before the change.
- testing.deterministic: anything time-dependent (expiry, schedules, ages, month ends, timezones, timeouts, waits) states how the clock is controlled or which event the test waits on; a wait sized to the machine's speed is a finding.
- testing.no-flaky: no step in the plan depends on a retry, a sleep or test order.

## Signs in a diff

Each sign is a lead, not a verdict: read the test and report only when the rule is broken.

- A sleep in a test (`time.sleep(`, `asyncio.sleep(`, `setTimeout(` awaited, `Thread.sleep(`): testing.deterministic. Fix: wait on the event the code emits or advance a controlled clock; where only polling can tell, poll the condition under a deadline that only bounds failure.
- `datetime.now()`, `date.today()`, `Date.now()`, `new Date()`, `time.time()` or `random` / `uuid4()` in a test body, or in code it asserts on, without injection: testing.deterministic. Fix: inject the clock, seed, or ids.
- A skipped or disabled test (`@pytest.mark.skip`, `skipIf`, `xit(`, `it.skip(`, `describe.skip(`, `@Disabled`, `t.Skip(`) with no reason or no owner, or a focused test (`.only(`, `fit(`, `fdescribe(`) left in: testing.no-disabled.
- A retry wrapper or flag on a test (`@flaky`, `reruns=`, `retries:`, `--reruns`): testing.no-flaky.
- A test with no assertion (no `assert`, `expect(`, `Equal(`, `raises`), or one whose only check is "did not raise" or `is not None` / `toBeTruthy()`: testing.behaviour.
- A real gateway, provider or network call in a CI-selected test (an HTTP client to a public host, a model gateway or payment SDK constructed with a real key, a key read from the environment): testing.no-live-calls.
- A UI assertion on exact rendered text built by joining parts (`textContent` `toBe('Inbox2')`) or on markup order, where the fact is a value being present: testing.behaviour.
- An assertion on a snapshot or golden file of current output, or an expected literal copied from a first run, for something extensible or generated (`toMatchSnapshot`, `assert_snapshot`, a full response dict): testing.behaviour, testing.no-inventory. A declared contract or schema test with exact keys is allowed.
- An exact `len(...) ==` or set equality on an extensible registry, enum, route list or seed data: testing.no-inventory.
- A mock or patch of the function, class or module the test is named after, or an assertion that only checks the mock was called: testing.real-subject.
- Module-level mutable test data mutated by a test, a test that reads what another created, or ordering markers: testing.fixtures.
- A new bug-fix commit that changes source with no test in the diff: testing.red-first.
- A rendered or computed value asserted only for presence (`status == 200`, key exists, text non-empty) or compared as a float with `==`: testing.figures.
- A missing input with no assertion that it is reported absent: testing.unknown-is-unknown.
