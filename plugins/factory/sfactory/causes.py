"""The run log's own causes of a failed step (`runlog.StepRow.cause`), apart from the run store so `sdlc` can refuse
them as a block's outcome words without loading it. Standard library only, no I/O."""

TRANSIENT = "transient"  # a step failure cause: the world failed (a cancelled runner, a network), not the work
RESUMED = "resumed"  # a step cause: it ended interrupted (the machine slept) and a person resumed the run: it runs again
ENGINE = "engine"  # a step failure cause: the engine failed while the step was open, not the work nor the world
CONTRACT = "contract"  # a step failure cause: the agent returned no result (agentresult.Answer), asked once more
