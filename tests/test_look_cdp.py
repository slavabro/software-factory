"""sfactory/look/providers/cdp.py: the standard-library WebSocket client against an in-process server (the handshake,
masked frames out, framing in, ping, close, timeouts), and the protocol client over a fake `Transport`."""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory.look.port import DriverError  # noqa: E402
from sfactory.look.providers import cdp  # noqa: E402


class Server:
    """One WebSocket connection on 127.0.0.1, served by hand: the test sends raw frames and reads the client's."""

    def __init__(self, accept: bool = True):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.conn: socket.socket | None = None
        self.accept, self.ready = accept, threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        conn, _ = self.listener.accept()
        head = b""
        while b"\r\n\r\n" not in head:
            head += conn.recv(4096)
        key = next(line.split(":", 1)[1].strip() for line in head.decode().split("\r\n")
                   if line.lower().startswith("sec-websocket-key"))
        answer = base64.b64encode(hashlib.sha1((key + cdp.GUID).encode()).digest()).decode()
        if not self.accept:
            answer = "wrong"
        conn.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     f"Sec-WebSocket-Accept: {answer}\r\n\r\n".encode())
        self.conn = conn
        self.ready.set()

    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/devtools/page/X"

    def raw(self, data: bytes):
        self.ready.wait(5)
        assert self.conn is not None
        self.conn.sendall(data)

    def frame(self, opcode: int, payload: bytes, fin: bool = True):
        n = len(payload)
        head = bytes([(0x80 if fin else 0) | opcode])
        if n < 126:
            head += bytes([n])
        elif n < 65536:
            head += bytes([126]) + struct.pack(">H", n)
        else:
            head += bytes([127]) + struct.pack(">Q", n)
        self.raw(head + payload)

    def _take(self, n: int) -> bytes:
        assert self.conn is not None
        out = b""
        while len(out) < n:
            chunk = self.conn.recv(n - len(out))
            if not chunk:
                raise EOFError
            out += chunk
        return out

    def read_frame(self) -> tuple[int, bytes, bool]:
        """(opcode, the unmasked payload, whether the client masked it)."""
        self.ready.wait(5)
        first, second = self._take(2)
        size = second & 0x7F
        if size == 126:
            size = struct.unpack(">H", self._take(2))[0]
        elif size == 127:
            size = struct.unpack(">Q", self._take(8))[0]
        mask = self._take(4) if second & 0x80 else b"\0\0\0\0"
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(self._take(size)))
        return first & 0x0F, payload, bool(second & 0x80)

    def close(self):
        if self.conn is not None:
            self.conn.close()
        self.listener.close()


class WebSocketTest(unittest.TestCase):
    def connect(self, timeout: float = 5) -> tuple[Server, cdp.WebSocket]:
        server = Server()
        self.addCleanup(server.close)
        ws = cdp.WebSocket(server.url(), timeout=timeout)
        self.addCleanup(ws.sock.close)
        server.ready.wait(5)
        return server, ws

    def test_the_handshake_checks_the_servers_accept(self):
        server = Server(accept=False)
        self.addCleanup(server.close)
        with self.assertRaises(cdp.CdpError) as caught:
            cdp.WebSocket(server.url(), timeout=5)
        self.assertIn("did not accept", str(caught.exception))
        self.assertIsInstance(caught.exception, DriverError)

    def test_masked_client_frames_of_every_length_arrive_whole(self):
        server, ws = self.connect()
        for size in (5, 300, 70000):
            with self.subTest(size):
                text = "x" * size
                ws.send(text)
                opcode, payload, masked = server.read_frame()
                self.assertEqual((opcode, payload.decode(), masked), (1, text, True))

    def test_server_frames_of_every_length_are_read(self):
        server, ws = self.connect()
        for size in (5, 300, 70000):
            with self.subTest(size):
                server.frame(1, b"y" * size)
                self.assertEqual(ws.recv(5), "y" * size)

    def test_a_ping_is_answered_and_the_next_message_read(self):
        server, ws = self.connect()
        server.frame(9, b"hi")
        server.frame(1, b"after")
        self.assertEqual(ws.recv(5), "after")
        self.assertEqual(server.read_frame()[:2], (10, b"hi"))

    def test_a_fragmented_message_is_joined(self):
        server, ws = self.connect()
        server.frame(1, b"one ", fin=False)
        server.frame(0, b"two ", fin=False)
        server.frame(0, b"three")
        self.assertEqual(ws.recv(5), "one two three")

    def test_a_close_frame_raises(self):
        server, ws = self.connect()
        server.frame(8, b"")
        with self.assertRaises(cdp.CdpError):
            ws.recv(5)

    def test_nothing_within_the_timeout_is_none_and_a_later_frame_is_read_whole(self):
        server, ws = self.connect()
        self.assertIsNone(ws.recv(0.05))
        server.frame(1, b"z" * 300)
        self.assertEqual(ws.recv(5), "z" * 300)

    def test_a_frame_cut_off_midway_fails_within_the_socket_timeout(self):
        server, ws = self.connect(timeout=0.2)
        server.raw(bytes([0x81, 126]) + struct.pack(">H", 300) + b"partial")
        with self.assertRaises((cdp.CdpError, OSError)):
            ws.recv(5)

    def test_close_sends_a_close_frame(self):
        server, ws = self.connect()
        ws.close()
        self.assertEqual(server.read_frame()[0], 8)


class Fake:
    """A Transport: what was sent, and the messages queued to come back."""

    def __init__(self, *incoming: dict):
        self.sent: list[dict] = []
        self.incoming = [json.dumps(m) for m in incoming]
        self.closed = False

    def send(self, text: str) -> None:
        self.sent.append(json.loads(text))

    def recv(self, timeout: float) -> str | None:
        return self.incoming.pop(0) if self.incoming else None

    def close(self) -> None:
        self.closed = True


class CdpTest(unittest.TestCase):
    def test_a_result_is_matched_by_id_and_events_before_it_are_kept(self):
        fake = Fake({"method": "Page.loadEventFired", "params": {"timestamp": 1}}, {"id": 99, "result": {"no": 1}},
                    {"id": 1, "result": {"frameId": "F"}})
        client = cdp.Cdp(fake, 0)
        self.assertEqual(client.call("Page.navigate", {"url": "http://x/"}), {"frameId": "F"})
        self.assertEqual(fake.sent, [{"id": 1, "method": "Page.navigate", "params": {"url": "http://x/"}}])
        self.assertEqual(client.event("Page.loadEventFired"), {"timestamp": 1})
        self.assertIsNone(client.event("Page.loadEventFired"))

    def test_an_error_reply_raises_with_the_browsers_message(self):
        client = cdp.Cdp(Fake({"id": 1, "error": {"code": -32000, "message": "Cannot navigate"}}), 0)
        with self.assertRaises(cdp.CdpError) as caught:
            client.call("Page.navigate")
        self.assertIn("Page.navigate: Cannot navigate", str(caught.exception))

    def test_a_browser_unheard_for_the_liveness_bound_is_taken_as_gone(self):
        """A browser alive that never answers: the call ends once it has been unheard for the bound it was given (the
        factory's one liveness bound, runner.liveness_bound), and says which setting that is."""
        with self.assertRaises(cdp.Unheard) as caught:
            cdp.Cdp(Fake(), 0).call("Page.enable")
        self.assertIn("no answer in 0 s (heartbeat_timeout_seconds)", str(caught.exception))

    def test_seen_drains_pending_events_and_forget_clears_them(self):
        client = cdp.Cdp(Fake({"method": "Log.entryAdded", "params": {"entry": {"level": "error"}}},
                              {"method": "Log.entryAdded", "params": {"entry": {"level": "info"}}}), 0)
        self.assertEqual(len(client.seen("Log.entryAdded")), 2)
        client.forget()
        self.assertEqual(client.seen("Log.entryAdded"), [])

    def test_close_closes_the_transport(self):
        fake = Fake()
        cdp.Cdp(fake, 0).close()
        self.assertTrue(fake.closed)


if __name__ == "__main__":
    unittest.main()
