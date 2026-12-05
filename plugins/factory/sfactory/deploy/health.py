"""An instance's health, read from outside, the way its users would find it (docs/designs/deployments.md §1).

The probe is the product's: a URL, the status it should answer, and where in its JSON each service's state is. No
product's health format is in this code: a state is read from words products commonly use, and anything else is
said as it was given.
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
from typing import Any

from .. import tls
from .model import Health
from .settings import HealthProbe

GOOD = {"healthy", "ok", "up", "pass", "passing", "connected", "ready", "true"}
SOSO = {"degraded", "warn", "warning", "partial", "slow"}
BAD = {"unhealthy", "down", "fail", "failing", "disconnected", "unavailable", "error", "false"}
LIMIT = 512 * 1024  # bytes of an answer read


def _state(value: Any) -> tuple[str, str]:
    """(healthy | degraded | down | unknown, the word as the product gave it)."""
    if isinstance(value, dict):
        value = value.get("status", value.get("state", ""))
    word = str(value).strip()
    low = word.lower()
    state = ("healthy" if low in GOOD else "degraded" if low in SOSO else "down" if low in BAD else "unknown")
    return state, word


def probe(p: HealthProbe) -> Health:
    """The instance's health now. Never raises: a probe that can't reach it, or can't read its answer, says so."""
    try:
        with urllib.request.urlopen(urllib.request.Request(p.url, headers={"Accept": "application/json"}),
                                    timeout=p.timeout_seconds, context=tls.context()) as resp:
            status, body, kind = resp.status, resp.read(LIMIT + 1), resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        status, body, kind = e.code, e.read(LIMIT + 1), e.headers.get("Content-Type", "") if e.headers else ""
    except urllib.error.URLError as e:
        if isinstance(e.reason, ssl.SSLCertVerificationError):
            return Health("down", "its certificate isn't trusted "
                          f"({getattr(e.reason, 'verify_message', None) or e.reason.strerror or e.reason})")
        return Health("down", f"not answering ({e.reason})")
    except Exception as e:  # noqa: BLE001 — unreachable, refused, cut off, a bad URL: down, said why
        return Health("down", f"not answering ({getattr(e, 'reason', None) or type(e).__name__})")
    if status != p.expect:
        return Health("down", f"answered {status} (expected {p.expect})")
    try:
        data = json.loads(body) if body and len(body) <= LIMIT else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        if p.parts or "json" in kind:
            return Health("unknown", "its answer is not the JSON its health check describes"
                          + (" (an HTML page: a login?)" if "html" in kind else ""))
        return Health("healthy", f"answered {status}")
    parts: dict[str, str] = {}
    words: dict[str, str] = {}
    if p.parts:
        if not isinstance(data.get(p.parts), dict):
            return Health("unknown", f"its answer has no {p.parts!r} to read the services from")
        for k, v in data[p.parts].items():
            parts[str(k)], words[str(k)] = _state(v)
    overall, word = _state(data) if ("status" in data or "state" in data) else ("healthy", "")
    bad = [k for k, v in parts.items() if v != "healthy"]
    if overall == "healthy" and bad:
        overall = "degraded"
    says = ", ".join(f"{k}: {words[k] or parts[k]}" for k in bad)
    if overall == "unknown":
        says = f"it says {word!r}" + (f"; {says}" if says else "")
    return Health(overall, says, parts)
