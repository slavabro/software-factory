# LLM checks

## Design checks

- Does the design name the gateway entry point it calls? A design that adds a provider SDK, an HTTP call to a model endpoint or a second client wrapper breaks llm.one-gateway.
- Is the tier chosen for each call and justified when not the cheap one? Does a new model or fallback go to configuration (llm.tiers-by-name)?
- Which part of each prompt is fixed and which varies, and where does the variable part sit (llm.stable-prefix)?
- For each failure (timeout, rate limit, quota, context too long, refusal, malformed output) is the behaviour named: retried by whom how many times, or surfaced to whom (llm.error-classes, llm.bounded-retries)?
- Is there an estimated cost for a scheduled, triggered or high-volume use, a cap on tokens and time per call, and a switch that stops it (llm.timeouts, llm.spend-control)?
- Does any process holding a model credential also read untrusted text or run generated code? Which tools does the model get while untrusted text is in context (llm.untrusted-input, llm.no-credentials-untrusted)?
- Is every figure a person sees computed by code, with the model only phrasing it (llm.figures-by-code)?
- Which eval cases cover the new or changed prompt (llm.evals)?
- Is a model call placed where the platform forbids it (workflow code, a request handler on the hot path, a retried activity that is not idempotent)?

## Signs in a diff

- llm.one-gateway: an import of a provider SDK or aggregator (`anthropic`, `openai`, `litellm`, `google.genai`, `langchain`, `@anthropic-ai/sdk`, `ai`) outside the gateway module; `messages.create`, `chat.completions`, `generateContent` or a request to a `/v1/` model URL elsewhere.
- llm.tiers-by-name: a string literal naming a model (`model="`, `model:`, a family name followed by a version or date), a price table, or a branch on a model id.
- llm.stable-prefix: an f-string, `.format`, template or `now()` inside a system prompt or tool definition; per-request data placed before the fixed instructions; tool lists rebuilt in varying order.
- llm.error-classes: `except Exception` or a bare except around a model call that retries or returns empty; a retry of an auth, quota, budget or context-length error; a refusal or `stop_reason` of truncation never checked.
- llm.bounded-retries: `while True` or a loop with no attempt cap around a model call; a retry decorator on a function that already sits inside a workflow or queue retry; a sleep with no backoff or jitter; a provider client built with its default retries on top of the gateway's own; a rate-limit retry that ignores `retry-after`.
- llm.timeouts: a client built with `timeout=None`, a model call with no `max_tokens`, or a timeout copied from a database call.
- llm.spend-control: a new schedule, trigger, queue consumer or agent loop that reaches the gateway with no budget check or stop switch.
- llm.record-usage: a gateway call whose usage is dropped, or usage logged by a caller instead of the gateway; no feature tag on a call.
- llm.structured-output: `json.loads` or a regex on free text from a model; a parsed field used without validation; an id from the model used as a key with no existence check; a repair loop with no cap.
- llm.untrusted-input: user, file, web or email text concatenated into a system prompt or into the instruction sentence; a tool such as shell, file write, payment or send-mail given to a call that also carries untrusted text.
- llm.no-credentials-untrusted: a model key (`*_API_KEY`) in a workflow worker, sandbox, container for generated code, browser bundle, mobile app, CI log, or an env file read by one; a key passed into a job's parameters.
- llm.evals: a prompt or model change with no change in the eval set or its recorded score; an eval that grades with the same call it tests.
- llm.figures-by-code: a prompt that asks the model to calculate, total, convert, round or rank; a figure extracted by the model and shown with no check against the source; model prose rendered next to a figure with no check that the figure equals the computed one.
