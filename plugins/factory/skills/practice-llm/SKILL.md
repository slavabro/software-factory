---
name: practice-llm
description: "Best practice for code that calls language models: one gateway, tiers by role, stable prompts, bounded retries, spend control, validated output, untrusted input, no credentials in workers. Use when designing or changing code that calls a model or builds a prompt."
metadata:
  department: design
---

# LLM practice

The reviewer reads `references/checks.md` (its test is `references/fixture.md`); the project's addendum is shown by `factory practices show llm`.

## Digest

- llm.one-gateway: route every model call through one gateway (a module, or a service when the caller is a workflow worker or another process that must not hold the credential); only the process that holds the credential imports provider SDKs.
- llm.tiers-by-name: pick a model by tier or role name (fast, full) resolved to concrete ids in configuration with an ordered fallback list, so no model id, version or price appears in code.
- llm.stable-prefix: keep the system prompt, tool definitions and examples byte-identical across calls and put everything that varies (user text, dates, ids) after them, so prompt caching hits.
- llm.error-classes: classify gateway errors once as retryable (timeout, rate limit, overload) or fatal (auth, quota or budget exhausted, context too long, refusal, invalid request), and never retry a fatal one.
- llm.bounded-retries: retry in exactly one layer, with a capped attempt count, exponential backoff with jitter and a total deadline; provider SDKs retry by default, so the gateway disables or configures the SDK's built-in retries, and rate-limit retries honour the retry-after header.
- llm.timeouts: set a timeout on every call and a cap on output tokens, sized to the task, and stream or split work that cannot fit.
- llm.spend-control: check a budget (tokens or money, per run and per period) before a call, and put every scheduled, triggered or looping use of a model behind a switch that can stop it.
- llm.record-usage: record input, output and cached tokens, model, latency and cost for each call, tagged with who or what caused it, at the gateway and nowhere else.
- llm.structured-output: request a schema for any output code consumes, validate it on receipt, allow at most one bounded repair attempt, and check that every identifier it names exists.
- llm.untrusted-input: treat documents, web pages, emails and tool results placed in a prompt as data (delimited, never merged into instructions), and give the model no tool or permission the untrusted text should not be able to trigger.
- llm.no-credentials-untrusted: keep model credentials only in the gateway process. A process that runs generated code or third-party content, or is client-side (browser, mobile, sandbox), calls the gateway and never holds the key.
- llm.evals: a prompt feeding a decision or user-visible output has a versioned eval set that changes with the prompt.
- llm.figures-by-code: a figure shown to people is computed by code from data, or extracted with a check against the source; never accept one the model calculated.

## Why and how

**One gateway.** Retries, caching, budget, usage records and credentials are cross-cutting. Spread over call sites they diverge, and each missing copy is a silent cost or outage. The gateway also gives tests one seam to fake. It is a module in a single-process app and a service when a workflow worker or another process must call it without holding the key.

**Tiers.** Providers retire and reprice models often. A role name changes in one config line; a literal id is a change in every file, and a fallback list keeps a retired model from being an outage. Choose the cheap tier for routing, classification and extraction, the strong tier for analysis and final answers, and justify any exception in the design.

**Caching.** Caching matches on an exact prefix, so one interpolated timestamp in a system prompt turns every call into a miss. Order content stable first, variable last. Keep a long document before the questions asked about it. A provider needs its own cache markers or none: that detail belongs in the gateway.

**Errors.** Retrying a fatal error repeats the failure and, for quota, the charge. On context overflow, trim or split the input; do not resend it. Where a workflow engine already retries, mark fatal errors non-retryable there and leave the gateway to do no retries of its own, so retries are not multiplied. The same holds inside the gateway: the provider SDK retries on its own unless told otherwise, so set its retry count to zero (or make it the one layer) and wait the retry-after the provider sends on a rate limit.

**Spend.** An unattended loop is the common way to spend a month's budget in a night. A gate that blocks before the call and records after it, with usage attributed to a feature, lets someone find the cause.

**Structured output.** A schema-constrained response removes parsing guesses; validation still matters because the schema cannot know that an id exists. A refusal or truncated output is a result to handle, not an exception to swallow.

**Injection.** Delimiters reduce but do not remove risk. The limit that holds is capability: what the model can do with untrusted text in context. Keep secrets, personal data and account numbers out of prompts unless the task needs them.

**Credentials.** A process that handles untrusted input or runs generated code can leak or misuse a key. Such a process calls the gateway service that holds the key, or uses a short-lived token scoped to one job.

**Figures.** A model rounds, mixes periods and invents plausible numbers. Compute the value in code and pass it in a structured block for the model to quote exactly; where the model must extract a figure from text, check it against the source before showing it. How a figure is shown is `factory:data-presentation`.

**Evals.** A prompt edit is a behaviour change with no compiler. Run the set before the change merges and compare with the previous baseline. Cases come from real failures, graded by code where possible and by a model judge calibrated against human labels otherwise. Record the score with the change. Tests that fake the gateway belong to `testing.no-live-calls`.
