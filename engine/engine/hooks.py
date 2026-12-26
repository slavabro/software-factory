"""The push half of feeds: a provider's webhook, its signature checked, telling the feeds it concerns to read now
(docs/designs/platform.md §5; D-43). `POST /api/v1/hooks/<provider>` on the Desk's API; the proof it needs is the
signature, never a token, as for a machine's join code.

A hook only says *look now*. What a feed then reads comes from the source itself, never from the payload, so a forged or
replayed or reordered delivery can at worst make a read happen that was due anyway (and a read of nothing new is cheap).
Deliveries are at least once and in no promised order, which is why pull and reconcile stay.

Push is on only when it can work and be trusted: a secret exists (`hooks.secret`, 0600, made by `factory engine hooks
new-secret`) and the control plane has an address a provider can reach (`public_url`, not loopback). Otherwise the route
answers 404 and every feed is pull only, which the Desk says with the reason (D-36: pull alone is right only where
nothing can call in). A provider is one entry in `PROVIDERS`; the feeds it concerns declare it in their kind's `hooks`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from temporalio.client import Client

from engine import feeds
from engine.factory import install
from engine.settings import EngineSettings

SECRET = install.CONFIG_DIR / "hooks.secret"
ROUTE = "/api/v1/hooks/"


@dataclass(frozen=True)
class Provider:
    name: str
    verify: Callable[[bytes, Mapping[str, str], bytes], bool]  # (secret, headers (lowercased), body) → genuine
    event: Callable[[Mapping[str, str]], str]  # the event's name, from the headers
    events: tuple[str, ...]  # what to subscribe to, as the provider names them
    content_type: str
    payload_bytes: int  # the most a delivery's body holds, as the provider says


def _github_verify(secret: bytes, headers: Mapping[str, str], body: bytes) -> bool:
    given = headers.get("x-hub-signature-256", "")
    want = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(given, want)  # constant time: never learn a byte from how long a refusal took


PROVIDERS: dict[str, Provider] = {
    "github": Provider("github", _github_verify, lambda h: h.get("x-github-event", ""),
                       ("push", "check_suite", "workflow_run", "deployment_status", "status", "issues", "issue_comment",
                        "label"), "json",
                       # source: GitHub docs, "Webhook events and payloads": payloads are capped at 25 MB
                       25 * 1024 * 1024),
}

# The most a request's body may hold: the largest a provider's webhook sends, the one body that comes before anything
# says who sent it (a Desk form or the API's JSON is far smaller). Images added to an action ride in such a body too.
BODY_LIMIT = max(p.payload_bytes for p in PROVIDERS.values())


def secret() -> bytes | None:
    try:
        text = SECRET.read_text().strip()
    except OSError:
        return None
    return text.encode() if text else None


def new_secret() -> str:
    """A new secret (replacing any), kept 0600; it is shown once, to be given to the provider."""
    value = secrets.token_hex(32)
    SECRET.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(SECRET, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        out.write(value + "\n")
    os.chmod(SECRET, 0o600)
    return value


def reachable(settings: EngineSettings) -> bool:
    """The control plane has an address a provider can call: a public_url that is not this machine's loopback."""
    if not settings.public_url:
        return False
    host = (urlsplit(settings.public_url).hostname or "").lower()
    return host not in ("", "localhost", "127.0.0.1", "::1") and not host.startswith("127.")


def mode(settings: EngineSettings) -> tuple[bool, str]:
    """(push is on, why not): what every feed's mode says."""
    if secret() is None:
        return False, "no webhook secret yet (factory engine hooks new-secret)"
    if not reachable(settings):
        return False, "the control plane has no public address a provider can call (public_url in engine.toml)"
    return True, ""


@dataclass(frozen=True)
class Received:
    status: int
    body: dict[str, Any]


async def receive(client: Client, settings: EngineSettings, provider: str, headers: Mapping[str, str],
                  body: bytes) -> Received:
    """One delivery: refused (404) while push is off, unknown provider (404), a bad signature (401), a body that is not
    a JSON object (400); else accepted (202) with the feeds it told to read now."""
    known = PROVIDERS.get(provider)
    held = secret()
    if known is None or held is None or not mode(settings)[0]:
        return Received(404, {"error": {"code": "not-found", "message": "no webhook here: push is off or the provider "
                                                                          "is unknown (factory engine hooks)"}})
    if not known.verify(held, headers, body):
        return Received(401, {"error": {"code": "unauthorized", "message": "the signature does not match"}})
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError
    except ValueError:
        return Received(400, {"error": {"code": "bad-request", "message": "the body must be a JSON object"}})
    event = known.event(headers)
    if event == "ping":
        return Received(200, {"data": {"pong": True}})
    told = await feeds.route(client, settings, known.name, event, payload)
    return Received(202, {"data": {"event": event, "told": told}})
