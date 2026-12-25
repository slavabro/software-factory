"""How to reach Temporal and how big a payload may get. A product builds this from its own config; the factory's
engine reads it from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from typing import Any

# The size the Temporal server itself warns at; at `limit.blobSize.error` (2 MiB) it refuses the payload, and a workflow
# whose completion is refused retries its task for ever.
BLOB_SIZE_WARN = 512 * 1024  # source: Temporal server dynamic config `limit.blobSize.warn`, default 512 KiB


@dataclass(frozen=True)
class TemporalSettings:
    task_queue: str
    server_url: str = "localhost:7233"
    namespace: str = "default"
    # The server's own warn size, as its dynamic config sets it (BLOB_SIZE_WARN when it is the server's default):
    compress_min_bytes: int = BLOB_SIZE_WARN  # a payload the server would warn about is zlib-compressed
    warn_bytes: int = BLOB_SIZE_WARN  # one still that big once compressed is logged as a warning
    tls: bool = False  # True for a server behind TLS (Temporal Cloud); mTLS: pass a TLSConfig to get_client
    api_key: str | None = field(default=None, repr=False)  # Temporal Cloud API key; implies TLS

    def __post_init__(self) -> None:
        if not self.task_queue or not self.server_url or not self.namespace:
            raise ValueError("TemporalSettings needs a task_queue, server_url and namespace")
        if self.compress_min_bytes < 1 or self.warn_bytes < 1:
            raise ValueError("payload limits must be at least 1 byte")

    @classmethod
    def from_env(cls, prefix: str = "TEMPORAL_", **defaults: Any) -> TemporalSettings:
        """`<prefix>` + TASK_QUEUE, SERVER_URL, NAMESPACE, COMPRESS_MIN_BYTES, WARN_BYTES, TLS, API_KEY;
        `defaults` fill what the environment leaves out."""
        values: dict[str, Any] = dict(defaults)
        for f in fields(cls):
            raw = os.environ.get(prefix + f.name.upper())
            if raw is None:
                continue
            if f.name.endswith("_bytes"):
                values[f.name] = int(raw)
            elif f.name == "tls":
                values[f.name] = raw.strip().lower() in {"1", "true", "yes", "on"}
            else:
                values[f.name] = raw
        return cls(**values)
