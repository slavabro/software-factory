# Principles checks

## Design checks

The design has a `## Principles` section with one answer per rule id. A missing answer, or one that only restates the
rule, is a `[major]` finding; an answer the design or the repository contradicts is `[blocking]`.

- principles.reuse: every new module, table, field, setting kind, event, page or skill is listed with the existing ones it was weighed against and what each lacks. A new thing beside an existing one that does the job is blocking.
- principles.a-flow: a change of behaviour a person may want (an order of steps, a condition, a check, who decides) is a flow, step or block; engine code that names a flow, a step or a kind of task is a finding. An agent that writes state directly, not through a flow, the API or the CLI, is blocking.
- principles.generic: the design names no project, path, person or domain of one project in code, skills or checks, and works for a second agent client, tracker and operating system through the existing port.
- principles.root-cause: a bug fix states the root cause in a sentence and shows why the fix covers the class, not this instance; a retry, a sleep, a special case or an exception list is a finding.
- principles.simple: each part traces to a stated case or acceptance criterion; a part none needs is a finding with "remove it" as the fix.
- principles.prior-art: a new mechanism, page or pattern names at least two systems read and what was taken and left; none named is major.
- principles.scales: a list, filter, menu or table holds at a hundred entries; a new kind is added as data or a registry entry. A list typed in code or markup is a finding.
- principles.a-setting: every number or choice a person may tune, and no signal can replace (principles.no-magic-values), is a setting of an existing group (or a new group with why), with its default and a test; a constant a person would tune is a finding.
- principles.one-owner: each fact the design adds or reads names its owner; two places that keep the same fact, with no check between them, is a finding.
- principles.one-pattern: every screen part comes from the design system or is added there with a sample; page-local markup or styles for a shared need is a finding.
- principles.decision-first: a page, report or message a person decides from leads with the ask and the data behind it, as `factory:data-presentation` says; method first is a finding.
- principles.no-magic-values: every value that decides behaviour (a wait, a poll interval, a timeout, a retry limit, a size, a threshold) comes, in this order, from state, status or event, from a probe of the system, or derived from facts it holds; a chosen value, a setting included, carries a written reason why those cannot work, and a cited outside fact its source. A timer, poll, timeout, count or setting where a signal, probe or derivation exists, or a value measured or tuned on one machine, is blocking; a chosen value with no reason, the same value declared twice, or a test plan that waits by sleeping, is a finding.
- principles.code-over-agent: each agent step or skill the design adds or changes names the judgment the agent keeps, and what code computes for it from state and typed outputs. An agent asked to decide from state, pick a branch, count, parse, render a page or message from typed outputs, file, format, commit, or choose files, checks or lenses is blocking; so is a flow (shipped or made for a project) with an agent step code could do, where a script step or a before or after action belongs. A step that mixes both, not split, is a finding.

## Signs in a diff

Each sign is a lead, not a verdict: read the change and report only when the rule is broken. Run in code mode only when a
project sets `mode` for this practice.

- A project's name, repository, path or person in factory code, a skill or a check: principles.generic.
- A new module, table or setting group whose job an existing one already does: principles.reuse.
- An `if` on a flow id, step id, task kind or project name in engine or service code: principles.a-flow.
- A retry, sleep, `except: pass` or exception list added around a failure with no root cause in the commit message: principles.root-cause.
- A literal list of flows, departments, projects or filter values in code or markup: principles.scales.
- A magic number or literal choice a person would tune, not read from settings: principles.a-setting.
- A second copy of a fact another module owns (a list, a constant, a template), with no drift test: principles.one-owner.
- Page-local styles, colours or markup for a control the design system has: principles.one-pattern.
- Code, a new class or a parameter that no test and no caller needs: principles.simple.
- A report or page whose first lines are method, counts or how it was built, not the ask: principles.decision-first.
- A number deciding a wait, a poll, a timeout, a retry, a limit or a threshold where an event, the process ending or the outside system's own state would tell; a retry counted rather than keyed to its cause; output trimmed by a count rather than by the view; a new setting for a timeout, retry or threshold with no reason why no signal works; the same literal in two places; a comment or commit that says a value was measured or tuned: principles.no-magic-values.
- An agent step, prompt or skill text that only runs commands, or reads "run X, then if Y do Z"; an agent asked to render a page or message from outputs the run already holds, to file, format or commit, or to choose which files, checks or lenses apply; a flow step of kind agent whose work a script step or a before or after action could do: principles.code-over-agent.
- A new mechanism with no system read before it named in the design or the pull request: principles.prior-art.
