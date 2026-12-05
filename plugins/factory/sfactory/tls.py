"""The one TLS context for every https call the factory makes (a registry, a health check, the control plane, a
task tracker): the platform's trust store, or, for a Python shipped without one (python.org's macOS builds), certifi
when installed, else the system's CA bundle. Standard library only."""

from __future__ import annotations

import functools
import ssl
from pathlib import Path

CA_FILES = ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt")


@functools.cache
def context() -> ssl.SSLContext:
    try:
        import certifi  # optional

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    ctx = ssl.create_default_context()
    if not ctx.get_ca_certs():
        for path in CA_FILES:
            if Path(path).is_file():
                return ssl.create_default_context(cafile=path)
    return ctx
