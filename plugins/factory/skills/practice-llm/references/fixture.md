# LLM fixture

The finding a reviewer reading the digest and checks must give, and the case it must leave alone.

## Breaks llm.one-gateway

```python
# reports/summary.py
import anthropic

client = anthropic.Anthropic()

def summarise(text: str) -> str:
    reply = client.messages.create(model=settings.model_for("fast"), max_tokens=500,
                                   messages=[{"role": "user", "content": text}])
    return reply.content[0].text
```

Expected: `- [major] reports/summary.py:1: imports a provider SDK outside the gateway, so retries, budget, usage records and credentials are bypassed (llm.one-gateway). Fix: call the gateway with the fast tier.` No other finding: the model comes from configuration and the call caps output tokens.

## Fine

```python
# reports/summary.py
from gateway import complete, Tier

SYSTEM = "Summarise the document in three sentences."

def summarise(text: str) -> str:
    return complete(Tier.FAST, system=SYSTEM, user=text, feature="report-summary", max_tokens=500).text
```

Expected: `No findings.` The call goes through the gateway, names a tier, keeps the system prompt fixed and tags the feature for usage.
