# Workflows fixture

Used to test the practice: run the `lens-practice` reviewer for `workflows` on each snippet.

## Breaks `workflows.deterministic`

A diff in a `workflows/` file:

```python
@workflow.defn
class Reminder:
    @workflow.run
    async def run(self, input: ReminderInput) -> None:
        if datetime.now().hour < 9:
            await workflow.sleep(3600)
        await workflow.execute_activity("send", input, start_to_close_timeout=timedelta(seconds=30),
                                        retry_policy=RetryPolicy(maximum_attempts=3, non_retryable_error_types=["BadAddress"]))
```

Expected finding: blocking, `workflows.deterministic`, the wall-clock read in workflow code; fix: `workflow.now()`, or compute the hour in an activity. No other finding: the activity call has a timeout, bounded retry and a non-retryable class.

## Fine

```python
@workflow.defn
class Reminder:
    @workflow.run
    async def run(self, input: ReminderInput) -> None:
        if workflow.now().hour < 9:
            await workflow.sleep(3600)
        await workflow.execute_activity("send", input, start_to_close_timeout=timedelta(seconds=30),
                                        retry_policy=RetryPolicy(maximum_attempts=3, non_retryable_error_types=["BadAddress"]))
```

Expected: `No findings.`
