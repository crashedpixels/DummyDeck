"""End-to-end tests for the DummyDeck server: real sockets, standard library only.

Run from the repository root:  python3 -m unittest discover -s desktop/tests
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dummydeck_server as srv  # noqa: E402
from profiles import ProfileStore  # noqa: E402

PIN = "123456"

PROFILES = [
    {
        "id": "default",
        "name": "General",
        "rows": 2,
        "cols": 2,
        "buttons": [
            {"id": "go", "row": 0, "col": 0, "label": "Go", "action": {"type": "page", "value": "second"}},
            {"id": "bad", "row": 0, "col": 1, "label": "Bad", "action": {"type": "page", "value": "nope"}},
            {"id": "wait", "row": 1, "col": 0, "label": "Wait", "action": {"type": "delay", "value": 1}},
        ],
    },
    {"id": "second", "name": "Second", "rows": 1, "cols": 1, "buttons": []},
]


class WsTestClient:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader, self.writer = reader, writer

    @classmethod
    async def connect(cls, port: int, headers: str = "") -> "tuple[WsTestClient | None, str]":
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        key = base64.b64encode(os.urandom(16)).decode()
        writer.write(
            (
                f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                f"{headers}\r\n"
            ).encode()
        )
        await writer.drain()
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        if " 101 " not in head.split("\r\n")[0]:
            writer.close()
            return None, head
        accept = [l.split(":", 1)[1].strip() for l in head.split("\r\n") if l.lower().startswith("sec-websocket-accept")]
        assert accept == [srv.ws_accept_key(key)], head
        return cls(reader, writer), head

    async def send(self, obj: dict) -> None:
        payload = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(payload)
        head = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack("!H", n))
        self.writer.write(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
        await self.writer.drain()

    async def recv(self, timeout: float = 3) -> "dict | tuple":
        async def _read():
            h = await self.reader.readexactly(2)
            n = h[1] & 0x7F
            if n == 126:
                n = struct.unpack("!H", await self.reader.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", await self.reader.readexactly(8))[0]
            data = await self.reader.readexactly(n)
            if h[0] & 0x0F == 0x8:
                return ("close", struct.unpack("!H", data[:2])[0])
            return json.loads(data)

        return await asyncio.wait_for(_read(), timeout)

    def close(self) -> None:
        self.writer.close()


class ServerTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "profiles.json"
        path.write_text(json.dumps(PROFILES))
        self.limiter = srv.AuthRateLimiter(free_attempts=3, base_lockout=60)
        self.app = srv.DummyDeckServer(
            host="127.0.0.1",
            port=0,
            config={"pin": PIN, "server_name": "Test-PC"},
            store=ProfileStore(path),
            static_dir=Path(srv.__file__).resolve().parent / "static",
            limiter=self.limiter,
        )
        self.server = await asyncio.start_server(self.app.handle_connection, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.clients: list = []

    async def asyncTearDown(self) -> None:
        for c in self.clients:
            c.close()
        self.server.close()
        await self.server.wait_closed()
        self.tmp.cleanup()

    async def ws(self, headers: str = "") -> WsTestClient:
        c, head = await WsTestClient.connect(self.port, headers)
        self.assertIsNotNone(c, head)
        self.clients.append(c)
        return c

    async def authed(self, **extra) -> WsTestClient:
        c = await self.ws()
        await c.send({"type": "auth", "pin": PIN, "device_name": "Test", **extra})
        msg = await c.recv()
        self.assertEqual(msg["type"], "auth_ok", msg)
        return c

    async def http(self, method: str, path: str, headers: "dict | None" = None, body: bytes = b"") -> "tuple[int, dict]":
        hdrs = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        if body:
            hdrs.setdefault("Content-Length", str(len(body)))
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(
            (f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n").encode()
            + body
        )
        await writer.drain()
        raw = await asyncio.wait_for(reader.read(), 3)
        writer.close()
        head, _, payload = raw.partition(b"\r\n\r\n")
        status = int(head.split(b" ")[1])
        try:
            return status, json.loads(payload)
        except ValueError:
            return status, {"_raw": payload[:80]}


class HandshakeAndProtocolTests(ServerTestCase):
    def test_accept_key_matches_rfc6455_example(self) -> None:
        self.assertEqual(srv.ws_accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    async def test_auth_ok_and_ping(self) -> None:
        c = await self.authed()
        await c.send({"type": "ping", "ts": 42})
        self.assertEqual(await c.recv(), {"type": "pong", "ts": 42})

    async def test_wrong_pin_closes_4001(self) -> None:
        c = await self.ws()
        await c.send({"type": "auth", "pin": "000000"})
        msg = await c.recv()
        self.assertEqual((msg["type"], msg["code"]), ("auth_error", "invalid_pin"))
        self.assertEqual(await c.recv(), ("close", 4001))

    async def test_unauthenticated_press_is_refused(self) -> None:
        c = await self.ws()
        await c.send({"type": "press", "profile_id": "default", "button_id": "go"})
        self.assertEqual((await c.recv())["type"], "auth_error")

    async def test_auth_timeout(self) -> None:
        old = srv.AUTH_TIMEOUT_S
        srv.AUTH_TIMEOUT_S = 0.3
        try:
            c = await self.ws()
            self.assertEqual(await c.recv(), ("close", 4001))
        finally:
            srv.AUTH_TIMEOUT_S = old

    async def test_page_switch_is_per_client(self) -> None:
        a = await self.authed()
        b = await self.authed()
        await a.send({"type": "press", "profile_id": "default", "button_id": "go"})
        self.assertEqual(await a.recv(), {"type": "set_profile", "profile_id": "second"})
        self.assertTrue((await a.recv())["ok"])
        with self.assertRaises(asyncio.TimeoutError):
            await b.recv(timeout=0.3)

    async def test_page_to_missing_profile_fails(self) -> None:
        c = await self.authed()
        await c.send({"type": "press", "profile_id": "default", "button_id": "bad"})
        msg = await c.recv()
        self.assertEqual(msg["type"], "action_result")
        self.assertFalse(msg["ok"])
        self.assertIn("does not exist", msg["message"])

    async def test_unknown_button(self) -> None:
        c = await self.authed()
        await c.send({"type": "press", "profile_id": "default", "button_id": "missing"})
        self.assertEqual((await c.recv())["message"], "Button not found")

    async def test_auth_restores_requested_page(self) -> None:
        c = await self.ws()
        await c.send({"type": "auth", "pin": PIN, "active_profile_id": "second"})
        self.assertEqual((await c.recv())["active_profile_id"], "second")

    async def test_cross_origin_websocket_refused(self) -> None:
        c, head = await WsTestClient.connect(self.port, "Origin: https://evil.example\r\n")
        self.assertIsNone(c)
        self.assertIn(" 403 ", head)


class RateLimitTests(ServerTestCase):
    async def test_lockout_after_repeated_failures(self) -> None:
        for _ in range(3):
            c = await self.ws()
            await c.send({"type": "auth", "pin": "999999"})
            self.assertEqual((await c.recv())["code"], "invalid_pin")
        c = await self.ws()
        await c.send({"type": "auth", "pin": PIN})  # correct PIN, but locked out
        msg = await c.recv()
        self.assertEqual(msg["code"], "rate_limited")
        self.assertGreater(msg["retry_after"], 0)
        status, _ = await self.http("GET", "/api/profiles", {"X-DummyDeck-Pin": PIN})
        self.assertEqual(status, 429)

    def test_lockout_doubles_and_success_resets(self) -> None:
        now = [0.0]
        lim = srv.AuthRateLimiter(free_attempts=2, base_lockout=10, max_lockout=35, clock=lambda: now[0])
        lim.failure("ip")
        self.assertEqual(lim.retry_after("ip"), 0)
        lim.failure("ip")
        self.assertEqual(lim.retry_after("ip"), 10)
        lim.failure("ip")
        self.assertEqual(lim.retry_after("ip"), 20)
        lim.failure("ip")
        self.assertEqual(lim.retry_after("ip"), 35)  # capped
        lim.success("ip")
        self.assertEqual(lim.retry_after("ip"), 0)


class HttpSecurityTests(ServerTestCase):
    async def test_api_requires_pin_even_from_localhost(self) -> None:
        status, _ = await self.http("GET", "/api/profiles")
        self.assertEqual(status, 401)

    async def test_pin_header_and_bearer(self) -> None:
        self.assertEqual((await self.http("GET", "/api/profiles", {"X-DummyDeck-Pin": PIN}))[0], 200)
        self.assertEqual((await self.http("GET", "/api/profiles", {"Authorization": f"Bearer {PIN}"}))[0], 200)

    async def test_cross_site_simple_request_refused(self) -> None:
        body = b'{"action":{"type":"page","value":"second"}}'
        status, _ = await self.http(
            "POST", "/api/test", {"Origin": "https://evil.example", "Content-Type": "text/plain"}, body
        )
        self.assertEqual(status, 403)

    async def test_non_json_content_type_refused(self) -> None:
        body = b'{"action":{"type":"page","value":"second"}}'
        status, _ = await self.http("POST", "/api/test", {"X-DummyDeck-Pin": PIN, "Content-Type": "text/plain"}, body)
        self.assertEqual(status, 415)

    async def test_same_origin_studio_request_allowed(self) -> None:
        body = b'{"action":{"type":"page","value":"second"}}'
        status, data = await self.http(
            "POST",
            "/api/test",
            {"Origin": f"http://127.0.0.1:{self.port}", "X-DummyDeck-Pin": PIN, "Content-Type": "application/json"},
            body,
        )
        self.assertEqual((status, data["ok"]), (200, True))

    async def test_dns_rebinding_host_refused(self) -> None:
        status, _ = await self.http("GET", "/api/info", {"Host": f"attacker.example:{self.port}"})
        self.assertEqual(status, 421)

    async def test_info_reveals_pin_only_locally(self) -> None:
        status, data = await self.http("GET", "/api/info")
        self.assertEqual((status, data["pin"], data["is_local"]), (200, PIN, True))

    async def test_localhost_hostname_allowed(self) -> None:
        status, _ = await self.http("GET", "/", {"Host": f"localhost:{self.port}"})
        self.assertEqual(status, 200)

    async def test_bad_content_length(self) -> None:
        status, _ = await self.http("PUT", "/api/profiles", {"X-DummyDeck-Pin": PIN, "Content-Length": "abc"})
        self.assertEqual(status, 400)

    async def test_put_profiles_validates_and_broadcasts(self) -> None:
        c = await self.authed()
        new = [{"id": "solo", "name": "Solo", "rows": 1, "cols": 1, "buttons": []}]
        status, data = await self.http(
            "PUT",
            "/api/profiles",
            {"X-DummyDeck-Pin": PIN, "Content-Type": "application/json"},
            json.dumps({"profiles": new}).encode(),
        )
        self.assertEqual(status, 200, data)
        msg = await c.recv()
        self.assertEqual((msg["type"], msg["active_profile_id"]), ("profiles_updated", "solo"))

        status, data = await self.http(
            "PUT",
            "/api/profiles",
            {"X-DummyDeck-Pin": PIN, "Content-Type": "application/json"},
            b'{"profiles": []}',
        )
        self.assertEqual(status, 400)

    async def test_static_path_traversal(self) -> None:
        status, _ = await self.http("GET", "/../dummydeck_server.py")
        self.assertEqual(status, 404)

    async def test_frame_protection_headers(self) -> None:
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        raw = (await reader.read()).decode(errors="replace")
        writer.close()
        self.assertIn("X-Frame-Options: DENY", raw)


if __name__ == "__main__":
    unittest.main()
