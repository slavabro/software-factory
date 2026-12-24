---
name: practice-principles
description: "The principal's standing principles that every design answers. Use when designing a task or reviewing a design."
metadata:
  department: design
---

# Principles practice

The bar every design meets in every project, before a person is asked to approve it. The design answers each rule in its
`## Principles` section; a fresh reviewer checks the answers against the design and the repository (`references/checks.md`,
its test `references/fixture.md`). A project adds to these in its addendum (`factory practices show principles`) and waives
none. The engineering rules (`factory rules engineering`) and the other practices stay their own owners: these rules do not
restate them.

## Digest

- principles.reuse: Name the existing mechanism (a flow, step, block, setting, event, read, page part, the agent's own command) each part of the design uses; add a new one only where none fits, and say why none does.
- principles.a-flow: Behaviour a person may want to change is a flow, a step or a block run by the engine, and an agent changes state only through the system's flows, API or CLI; never a process hard-coded in code or a special path in the engine.
- principles.generic: The design holds for every project, flow, agent client, tracker and operating system; it names no project, and the factory is one project among them.
- principles.root-cause: A fix names the root cause and fixes its class, so the next instance is handled by construction; no workaround, retry or special case around one symptom, one flow or one error.
- principles.simple: Build the smallest design that meets the ask: each part is needed by a stated case, and nothing is machinery where a stage, a field or a setting will do.
- principles.prior-art: Before designing a mechanism, a page or a pattern, read how established systems solve it; name them, and what is taken from each and what is left.
- principles.scales: It works the same for one and for a hundred (flows, projects, steps, values of a filter, people): a new one is data or a registry entry, never new code or markup.
- principles.a-setting: A value a person may want to tune is a setting with a default the factory ships and a project overrides, changed the way settings change; never a constant or a list in code.
- principles.one-owner: Every fact has one owner (a module, a file, the tracker); every other place reads or derives it, with a check where a copy cannot be avoided.
- principles.one-pattern: What a person sees is drawn from the design system's parts; a problem with how something looks is fixed as a pattern there, never as a patch to one page.
- principles.decision-first: What a person reads to decide shows the ask, the main considerations and the data behind them first, in few words; method and mechanics sit behind it.
- principles.no-magic-values: Behaviour follows state and events; a number that decides behaviour (a time, a count, a retry limit, a size, a threshold, a percentage, a budget) is a bound that detects a failure nothing signals (named for what it bounds, declared once, correctness never resting on its exact value), a setting the person chooses with its reason, or a cited fact of the domain; never a measured or tuned guess standing in for a missing signal, never one value in two places, and tests drive time with events or a controlled clock, never sleeps.

## Why and how

**Where these come from.** Each rule is a reason the principal sent work back more than once, nearly always at a design
approval: a new mechanism beside an existing one, a special case for one project, a fix of the symptom, a page patched
instead of the pattern, a list that would not survive ninety entries, a report that hid the decision. Caught in review,
each costs a review; caught at the approval, it costs a day of waiting.

**The answers, not the author.** A design states how it meets each rule; the reviewer reads the claim against the
repository (does the named mechanism exist, is there really none, does the setting exist or is it new) and never accepts
"not applicable" without a reason a reader can check. A rule a task does not touch is answered in a few words ("no page").

**Reuse before new.** The cheapest mechanism is the one already tested and operated: a flow step over engine code, a
setting over a constant, a stage over a field, the agent's own command over a factory skill. A new mechanism is right only
when the design shows what each existing one lacks.

**Generic and root cause.** A special case works once and is debt from the second project on. Ask what makes the next
instance automatic: one owner and a derived copy with a check, a contract every implementation passes, a setting any step
overrides. Then cut every part no observed case needs: generic is not elaborate.

**Prior art.** Information-dense pages, queues, engines and trackers are solved problems; the design says which systems
were read (for example a workflow engine's own UI, an issue tracker's list views, a merge queue) and why ours differs.

**No magic values.** A wait, a poll interval or a threshold read off one machine's timings is a guess that holds until
the machine, the load or the project changes, and then fails in a way nobody can trace. Ask first what event or state
would tell: the step that finished, the run that changed, the count derived from the data. Where nothing can signal (a
process that hangs), a bound detects the failure: it says what it bounds, lives in one place, and a run that meets it is
reported as stuck, never treated as done. A limit a person may want different is `principles.a-setting`; a protocol or
API limit cites its source. A second copy of a number is `principles.one-owner`'s drift by another name.

**The decision first.** `factory:data-presentation` owns how a page or report reads; this rule holds a design to it
wherever a person decides from what the design shows.

**The habit.** A reason the principal gives twice for sending work back becomes a line here (a rule with its id, its
design check and, where a diff shows it, its sign) or, where a machine can tell, a check whose message carries the fix (a
test, `factory sdlc check`, skillcheck). Once is a remark; twice is the bar. The review that runs after a send-back
records it, so the second one is seen:

- A reason a rule here covers is a miss of that rule: the principles lens runs again and holds the work to it.
- A reason no rule covers is looked up on the board (`factory task board --q "The bar:" --json`). With no open task for
  it, file one: `factory task new --title "The bar: <the reason in a few words>" --body-file F`, its body the person's
  words and the task they were said on, by number and title. With one open, the reason has now been given twice: raise
  it (`factory task change KEY --priority P1`) and say so in the review's report. That task adds the line or the check,
  by a pull request like any other change to the factory.
