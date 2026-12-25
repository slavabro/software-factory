"""The DevTools Protocol over a WebSocket, standard library only. `Transport` is the port: a socket in production
(`WebSocket`), a recording in tests. `Cdp` is one command at a time with the events it saw on the way kept for `event`.

Every wait is for the browser's own answer or event. A browser that stays alive and never sends it is taken as gone
once unheard for `timeout`: the factory's one liveness bound (engine.toml `heartbeat_timeout_seconds`, runner.liveness_bound)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import time
import urllib.parse
from collections import deque
from typing import Any, Protocol

from ..port import DriverError

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
# source: RFC 6455, 5.2: a payload length below 126 is the length; 126 says a 16-bit one follows, 127 a 64-bit one
LENGTH_16, LENGTH_64 = 126, 127
# source: RFC 6455, 5.2 and 11.8: the frame opcodes
CONTINUED, TEXT, BINARY, CLOSE, PING, PONG = 0, 1, 2, 8, 9, 10


class CdpError(DriverError):
    """The browser refused a command, closed, or did not answer in time."""


class Unheard(CdpError):
    """The browser, alive, sent no answer to a command within the liveness bound."""


class Transport(Protocol):
    def send(self, text: str) -> None: ...
    def recv(self, timeout: float) -> str | None: ...  # one message, None when none came within `timeout`
    def close(self) -> None: ...


class WebSocket:
    """A client of RFC 6455: the handshake, masked text frames out, text frames (continued ones joined) in, ping answered."""

    def __init__(self, url: str, timeout: float):
        parts = urllib.parse.urlsplit(url)
        self.timeout = timeout
        self.buffer = b""
        self.sock = socket.create_connection((parts.hostname or "127.0.0.1", parts.port or 80), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {parts.hostname}:{parts.port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CdpError("the browser closed the connection during the handshake")
            head += chunk
        header, _, self.buffer = head.partition(b"\r\n\r\n")
        lines = header.decode("latin-1").split("\r\n")
        fields = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}
        want = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        if " 101" not in lines[0] or fields.get("sec-websocket-accept") != want:
            raise CdpError(f"the browser did not accept the WebSocket: {lines[0]}")

    def _take(self, n: int) -> bytes:
        while len(self.buffer) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise CdpError("the browser closed the connection")
            self.buffer += chunk
        out, self.buffer = self.buffer[:n], self.buffer[n:]
        return out

    def _frame(self, opcode: int, payload: bytes) -> None:
        n = len(payload)
        head = bytes([0x80 | opcode])
        if n < LENGTH_16:
            head += bytes([0x80 | n])
        elif n < 1 << 16:  # what 16 bits hold
            head += bytes([0x80 | LENGTH_16]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | LENGTH_64]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def send(self, text: str) -> None:
        self._frame(TEXT, text.encode())

    def recv(self, timeout: float) -> str | None:
        if not self.buffer:  # only the wait for a first byte is bounded by `timeout`: a frame that began is read whole
            self.sock.settimeout(max(timeout, 0.001))
            try:
                chunk = self.sock.recv(65536)
            except TimeoutError:
                return None
            finally:
                self.sock.settimeout(self.timeout)
            if not chunk:
                raise CdpError("the browser closed the connection")
            self.buffer = chunk
        message = b""
        while True:
            first, second = self._take(2)
            size = second & 0x7F
            if size == LENGTH_16:
                size = struct.unpack(">H", self._take(2))[0]
            elif size == LENGTH_64:
                size = struct.unpack(">Q", self._take(8))[0]
            payload = self._take(size)  # a server's frames are not masked
            opcode = first & 0x0F
            if opcode == PING:
                self._frame(PONG, payload)
            elif opcode == CLOSE:
                raise CdpError("the browser closed the connection")
            elif opcode in (CONTINUED, TEXT, BINARY):
                message += payload
                if first & 0x80:
                    return message.decode()

    def close(self) -> None:
        try:
            self._frame(CLOSE, b"")
        except OSError:
            pass
        self.sock.close()


class Cdp:
    def __init__(self, transport: Transport, timeout: float):
        self.transport, self.timeout = transport, timeout  # the liveness bound on each answer and event waited for
        self.last = 0
        self.events: deque[dict[str, Any]] = deque()

    def _read(self, deadline: float) -> dict[str, Any] | None:
        text = self.transport.recv(max(deadline - time.monotonic(), 0))
        return None if text is None else json.loads(text)

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send one command and return its result; events that arrive first are kept. Unheard when the browser sends
        no answer within the liveness bound."""
        self.last += 1
        self.transport.send(json.dumps({"id": self.last, "method": method, "params": params or {}}))
        deadline = time.monotonic() + self.timeout
        while True:
            message = self._read(deadline)
            if message is None:
                raise Unheard(f"{method}: no answer in {self.timeout:g} s (heartbeat_timeout_seconds)")
            if message.get("id") == self.last:
                if "error" in message:
                    raise CdpError(f"{method}: {message['error'].get('message', message['error'])}")
                return message.get("result", {})
            if "method" in message:
                self.events.append(message)

    def event(self, name: str) -> dict[str, Any] | None:
        """The params of the next event called `name` (one already kept counts), None when it does not come within the
        liveness bound."""
        deadline = time.monotonic() + self.timeout
        while True:
            for kept in self.events:
                if kept["method"] == name:
                    self.events.remove(kept)
                    return kept.get("params", {})
            message = self._read(deadline)
            if message is None:
                return None
            if "method" in message:
                self.events.append(message)

    def seen(self, name: str) -> list[dict[str, Any]]:
        """The params of every kept event called `name` (drains the transport's pending messages first)."""
        while (message := self._read(time.monotonic())) is not None:
            if "method" in message:
                self.events.append(message)
        return [e.get("params", {}) for e in self.events if e["method"] == name]

    def forget(self) -> None:
        self.events.clear()

    def close(self) -> None:
        self.transport.close()
