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
        self.assertEqual(await a.recv(), {"type": "set_profile", "profile_id": "second", "can_go_back": False})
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

    async def test_browser_deck_routes(self) -> None:
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(f"GET /deck HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        raw = (await reader.read()).decode(errors="replace")
        writer.close()
        self.assertIn("200 OK", raw.split("\r\n")[0])
        self.assertIn('<link rel="manifest"', raw)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(f"GET /manifest.webmanifest HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        raw = (await reader.read()).decode(errors="replace")
        writer.close()
        self.assertIn("Content-Type: application/manifest+json", raw)
        self.assertIn('"start_url": "/deck"', raw)

    async def test_frame_protection_headers(self) -> None:
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        raw = (await reader.read()).decode(errors="replace")
        writer.close()
        self.assertIn("X-Frame-Options: DENY", raw)


NAV_PROFILES = [
    {"id": "one", "name": "One", "rows": 2, "cols": 3, "buttons": [
        {"id": "fold", "row": 0, "col": 0, "action": {"type": "folder", "value": "f1"}},
        {"id": "next", "row": 0, "col": 1, "action": {"type": "page", "to": "next"}},
        {"id": "prev", "row": 0, "col": 2, "action": {"type": "page", "to": "prev"}},
        {"id": "cyc", "row": 1, "col": 0, "label": "Scene", "action": {"type": "cycle", "steps": [
            {"label": "A", "action": {"type": "delay", "value": 1}},
            {"label": "B", "icon": "🅱️", "action": {"type": "delay", "value": 1}},
            {"label": "Bad", "action": {"type": "none"}},
        ]}},
    ]},
    {"id": "two", "name": "Two", "rows": 1, "cols": 1, "buttons": [
        {"id": "home", "row": 0, "col": 0, "action": {"type": "page", "to": "home"}}]},
    {"id": "f1", "name": "Folder", "folder": True, "rows": 1, "cols": 2, "buttons": [
        {"id": "deeper", "row": 0, "col": 0, "action": {"type": "folder", "value": "f2"}},
        {"id": "up", "row": 0, "col": 1, "action": {"type": "page", "to": "back"}}]},
    {"id": "f2", "name": "Inner", "folder": True, "rows": 1, "cols": 1, "buttons": []},
]


class NavigationAndCycleTests(ServerTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.app.store.replace_all(NAV_PROFILES)

    async def press(self, c, page, button):
        await c.send({"type": "press", "profile_id": page, "button_id": button})
        msgs = []
        while True:
            m = await c.recv()
            msgs.append(m)
            if m["type"] == "action_result":
                return msgs

    async def test_folders_back_and_tabs(self) -> None:
        c = await self.authed()
        msgs = await self.press(c, "one", "fold")
        self.assertIn({"type": "set_profile", "profile_id": "f1", "can_go_back": True}, msgs)
        msgs = await self.press(c, "f1", "deeper")  # nested folder
        self.assertIn({"type": "set_profile", "profile_id": "f2", "can_go_back": True}, msgs)
        await c.send({"type": "back"})  # the phone's Back button
        self.assertEqual(await c.recv(), {"type": "set_profile", "profile_id": "f1", "can_go_back": True})
        msgs = await self.press(c, "f1", "up")  # a Back pad
        self.assertIn({"type": "set_profile", "profile_id": "one", "can_go_back": False}, msgs)
        msgs = await self.press(c, "one", "fold")
        await c.send({"type": "set_profile", "profile_id": "two"})  # tapping a tab clears the trail
        await c.send({"type": "back"})
        with self.assertRaises(asyncio.TimeoutError):
            await c.recv(timeout=0.3)

    async def test_back_after_reconnecting_inside_a_folder(self) -> None:
        c = await self.ws()
        await c.send({"type": "auth", "pin": PIN, "active_profile_id": "f1"})  # restored into a folder, no trail
        self.assertEqual((await c.recv())["active_profile_id"], "f1")
        await c.recv()  # button_steps
        await c.send({"type": "back"})
        self.assertEqual(await c.recv(), {"type": "set_profile", "profile_id": "one", "can_go_back": False})

    async def test_next_prev_home_skip_folders(self) -> None:
        c = await self.authed()
        self.assertIn({"type": "set_profile", "profile_id": "two", "can_go_back": False}, await self.press(c, "one", "next"))
        self.assertIn({"type": "set_profile", "profile_id": "one", "can_go_back": False}, await self.press(c, "two", "home"))
        # prev from the first page wraps to the last normal page (folders are skipped)
        self.assertIn({"type": "set_profile", "profile_id": "two", "can_go_back": False}, await self.press(c, "one", "prev"))

    async def test_cycle_steps_advance_and_sync(self) -> None:
        a = await self.ws()
        await a.send({"type": "auth", "pin": PIN})
        self.assertEqual((await a.recv())["type"], "auth_ok")
        self.assertEqual(await a.recv(), {"type": "button_steps", "steps": {"one/cyc": 0}})
        b = await self.authed()
        await b.recv()  # its initial button_steps

        msgs = await self.press(a, "one", "cyc")
        self.assertEqual(msgs[-1]["message"], "Waited 1ms")
        self.assertEqual(await a.recv(), {"type": "button_steps", "steps": {"one/cyc": 1}})
        self.assertEqual(await b.recv(), {"type": "button_steps", "steps": {"one/cyc": 1}})  # other phones follow
        await self.press(a, "one", "cyc")
        self.assertEqual((await a.recv())["steps"], {"one/cyc": 2})
        # step 3 fails (it has no action yet): it stays on step 3 so the next press retries it
        msgs = await self.press(a, "one", "cyc")
        self.assertFalse(msgs[-1]["ok"])
        with self.assertRaises(asyncio.TimeoutError):
            await a.recv(timeout=0.3)
        self.assertEqual(self.app.compute_button_steps(), {"one/cyc": 2})


    async def api_press(self, page, button):
        body = json.dumps({"profile_id": page, "button_id": button}).encode()
        return await self.http("POST", "/api/press", {"X-DummyDeck-Pin": PIN, "Content-Type": "application/json"}, body)

    async def test_press_from_another_app(self) -> None:
        self.assertEqual((await self.http("POST", "/api/press", {"Content-Type": "application/json"}, b"{}"))[0], 401)
        phone = await self.ws()
        await phone.send({"type": "auth", "pin": PIN})
        await phone.recv()
        await phone.recv()  # button_steps
        # cycles move on, and phones see it
        self.assertEqual(await self.api_press("one", "cyc"), (200, {"ok": True, "message": "Waited 1ms"}))
        self.assertEqual(await phone.recv(), {"type": "button_steps", "steps": {"one/cyc": 1}})
        # page and folder pads move the phone
        self.assertTrue((await self.api_press("one", "fold"))[1]["ok"])
        self.assertEqual(await phone.recv(), {"type": "set_profile", "profile_id": "f1", "can_go_back": True})
        self.assertFalse((await self.api_press("one", "nope"))[1]["ok"])
        self.assertEqual((await self.http("POST", "/api/press", {"X-DummyDeck-Pin": PIN, "Content-Type": "application/json"}, b"[]"))[0], 400)
        # a pad that runs a DummyTuber rule could loop, however deep it is
        rule = {"type": "dummytuber", "op": "rule", "name": "Raid!"}
        self.app.store.replace_all([{"id": "p", "name": "P", "rows": 1, "cols": 2, "buttons": [
            {"id": "m", "row": 0, "col": 0, "action": {"type": "multi", "steps": [rule]}},
            {"id": "c", "row": 0, "col": 1, "action": {"type": "cycle", "steps": [{"action": rule}]}}]}])
        for button in ("m", "c"):
            self.assertIn("without end", (await self.api_press("p", button))[1]["message"])


class GameRuleTests(ServerTestCase):
    RULES = [{"game": "Portal", "start": {"page": "second"}, "stop": {"back": True}},
             {"game": "*", "start": {"page": "default", "button": "go"}, "stop": None}]

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.launcher = self.app.integrations.instances["dummylauncher"]
        self.launcher.state = {"games": {"gog:p": "Portal", "gog:q": "Quake"}, "running": []}

    async def put(self, rules):
        return await self.http("PUT", "/api/game-rules", {"X-DummyDeck-Pin": PIN, "Content-Type": "application/json"},
                               json.dumps({"rules": rules}).encode())

    async def test_start_and_stop_move_phones(self) -> None:
        self.assertEqual(await self.put(self.RULES), (200, {"rules": self.RULES}))
        phone = await self.authed()

        async def page():
            return (await phone.recv())["profile_id"]

        self.app.game_changed("gog:p", True)
        self.assertEqual(await page(), "second")
        self.app.game_changed("gog:p", False)
        self.assertEqual(await page(), "default")
        # any other game presses a pad
        self.app.game_changed("gog:q", True)
        self.assertEqual(await page(), "second")
        # it doesn't end with a page change, and Portal ending meanwhile doesn't take the page away
        self.launcher.state["running"] = ["gog:q"]
        self.app.game_changed("gog:p", False)
        with self.assertRaises(asyncio.TimeoutError):
            await phone.recv(timeout=0.3)
        # someone who picked another page themselves stays there
        self.launcher.state["running"] = []
        await phone.send({"type": "set_profile", "profile_id": "default"})
        await phone.send({"type": "ping"})
        await phone.recv()
        self.app.game_changed("gog:p", False)
        with self.assertRaises(asyncio.TimeoutError):
            await phone.recv(timeout=0.3)

    async def test_steam_games_count_too(self) -> None:
        self.app.integrations.instances["steam"].state = {"games": {"steam:620": "Portal"}, "running": []}
        await self.put(self.RULES)
        phone = await self.authed()
        self.app.game_changed("steam:620", True)
        self.assertEqual((await phone.recv())["profile_id"], "second")

    async def test_bad_rules_are_refused(self) -> None:
        for bad in ("x", [1], [{"game": ""}], [{"game": "a", "start": {"back": True}}], [{"game": "a", "stop": {}}]):
            self.assertEqual((await self.put(bad))[0], 400, bad)
        self.assertEqual((await self.http("GET", "/api/game-rules"))[0], 401)


class TriggerAndLiveTests(ServerTestCase):
    MUTE = {"type": "discord", "op": "mute"}

    async def test_removed_apps_are_forgotten(self):
        mute = {"when": {"type": "discord", "op": "mute"}, "start": None, "stop": None}
        self.app.config["integrations"] = {"youtube": {"enabled": True, "refresh_token": "secret"}, "obs": {"enabled": False}}
        self.app.config["triggers"] = [{"when": {"type": "youtube", "op": "superchat"}, "start": None, "stop": None}, mute]
        saved = []
        self.app.save_config = lambda config: saved.append(json.dumps(config))
        self.app._forget_removed_apps()
        self.assertEqual((self.app.config["integrations"], self.app.config["triggers"]), ({"obs": {"enabled": False}}, [mute]))
        self.app._forget_removed_apps()  # nothing left to do
        self.assertEqual(len(saved), 1)
        self.assertNotIn("secret", saved[0])

    async def put(self, triggers):
        return await self.http("PUT", "/api/triggers", {"X-DummyDeck-Pin": PIN, "Content-Type": "application/json"},
                               json.dumps({"triggers": triggers}).encode())

    def app_state(self, name, **state):
        inst = self.app.integrations.instances[name]
        inst.status = "connected"
        inst.state.update(state)
        inst.changed()

    async def test_changes_and_combos_run_targets(self) -> None:
        combo = {"type": "dummypsc", "op": "combo", "combo": "ps+triangle"}
        status, _ = await self.put([{"when": self.MUTE, "start": {"page": "second"}, "stop": {"page": "default"}},
                                    {"when": combo, "start": {"page": "second"}, "stop": None}])
        self.assertEqual(status, 200)
        self.assertEqual((await self.put([{"when": {"type": "discord"}}]))[0], 400)
        phone = await self.authed()
        self.app_state("discord", mute=False)  # the first report only tells how things are
        with self.assertRaises(asyncio.TimeoutError):
            await phone.recv(timeout=0.2)
        self.app_state("discord", mute=True)
        self.assertEqual((await phone.recv())["profile_id"], "second")
        self.app_state("discord", mute=False)
        self.assertEqual((await phone.recv())["profile_id"], "default")
        self.app.combo_pressed("ps+cross")
        self.app.combo_pressed("ps+triangle")
        self.assertEqual((await phone.recv())["profile_id"], "second")

    async def test_midi_keys_and_knobs(self) -> None:
        key, knob = ({"type": "midi", "op": op, "combo": "1/7"} for op in ("key", "knob"))
        for bad in ({"when": {**key, "combo": ""}}, {"when": knob, "start": {"page": "second"}}):
            self.assertEqual((await self.put([bad]))[0], 400)
        self.assertEqual((await self.put([{"when": key, "start": {"page": "second"}}, {"when": knob, "start": {"volume": ""}},
                                          {"when": knob, "start": {"volume": "Firefox"}}]))[0], 200)
        phone = await self.authed()
        self.app.combo_pressed("1/7", "midi", "key")
        self.assertEqual((await phone.recv())["profile_id"], "second")
        done = []

        async def execute(action):
            done.append((action["op"], action["percent"]))
            await asyncio.sleep(0.01)
            return srv.ActionResult(True, "")

        self.app.integrations.execute = execute
        for percent in range(0, 101, 5):  # faster than the sound system
            self.app.knob_turned("1/7", percent)
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.05)
        self.assertEqual({d for d in done if d[1] == 100}, {("volume_set", 100), ("app_set", 100)})
        self.assertLess(len(done), 20)

    async def test_a_trigger_that_sets_itself_off_is_stopped(self) -> None:
        await self.put([{"when": self.MUTE, "start": {"page": "second"}, "stop": {"page": "default"}}])
        runs = []

        async def run(target):  # each run flips the mute again
            runs.append(target)
            discord = self.app.integrations.instances["discord"]
            self.app_state("discord", mute=not discord.state["mute"])
            return srv.ActionResult(True, "")

        self.app._run_target = run
        self.app_state("discord", mute=False)
        await asyncio.sleep(0.05)
        self.app_state("discord", mute=True)
        await asyncio.sleep(0.3)
        self.assertEqual(len(runs), srv.TRIGGER_LIMIT)

    async def test_live_text_and_covers(self) -> None:
        profiles = json.loads(json.dumps(PROFILES))
        profiles[0]["buttons"] = [
            {"id": "a", "row": 0, "col": 0, "label": "Pad {battery} {nope}", "action": {"type": "dummypsc", "op": "battery"}},
            {"id": "b", "row": 0, "col": 1, "label": "{song}", "action": {"type": "music", "op": "play"}}]
        self.app.store.replace_all(profiles)
        phone = await self.authed()
        self.assertEqual(await phone.recv(), {"type": "live", "text": {"battery": "–", "song": "–"}, "images": {}})
        png = b"\x89PNG\r\n\x1a\ncover"
        self.app.integrations.instances["music"].cover = png
        self.app_state("music", title="x" * 100, status="Playing")
        while (msg := await phone.recv())["type"] != "live":
            pass
        self.assertEqual(len(msg["text"]["song"]), srv.MAX_LIVE_TEXT)
        image = msg["images"]["default/b"]
        self.assertEqual(await self.http("GET", f"/images/{image}"), (200, {"_raw": png}))
        self.assertFalse((self.app.images_dir / image).exists())


class ImageTests(ServerTestCase):
    PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.app.images_dir = Path(self.tmp.name) / "images"

    async def upload(self, data: bytes, pin: str = PIN):
        body = json.dumps({"data": base64.b64encode(data).decode()}).encode()
        return await self.http("POST", "/api/images", {"X-DummyDeck-Pin": pin, "Content-Type": "application/json"}, body)

    async def test_upload_and_serve(self) -> None:
        status, data = await self.upload(self.PNG)
        self.assertEqual(status, 200, data)
        self.assertRegex(data["id"], r"^[0-9a-f]{16}\.png$")
        self.assertEqual((await self.upload(self.PNG))[1]["id"], data["id"])  # same bytes, same id
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(f"GET /images/{data['id']} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        raw = await reader.read()
        writer.close()
        self.assertIn(b"Content-Type: image/png", raw)
        self.assertIn(b"immutable", raw)
        self.assertTrue(raw.endswith(self.PNG))

    async def test_avatar_picture_lands_on_the_pad(self) -> None:
        shot = {"type": "dummytuber", "op": "snapshot"}
        pictures = [self.PNG, self.PNG + b"2"]

        async def execute(action):
            return srv.ActionResult(True, "Picture updated", image=pictures[0])

        self.app.integrations.execute = execute
        self.app.store.replace_all([{"id": "p", "rows": 1, "cols": 1, "buttons": [
            {"id": "b", "action": {"type": "multi", "steps": [shot, {"type": "delay", "value": 1}]}}]}])
        phone = await self.authed()

        async def press():
            await phone.send({"type": "press", "profile_id": "p", "button_id": "b"})
            msg = await phone.recv()
            self.assertEqual(msg["type"], "profiles_updated")
            self.assertTrue((await phone.recv())["ok"])
            return msg["profiles"][0]["buttons"][0]

        btn = await press()
        self.assertEqual((self.app.images_dir / btn["image"]).read_bytes(), self.PNG)
        self.assertEqual(ProfileStore(self.app.store.path).profiles[0]["buttons"][0]["image"], btn["image"])
        del pictures[0]
        new = await press()
        self.assertEqual([f.name for f in self.app.images_dir.iterdir()], [new["image"]])  # the old one is cleaned up
        # Config Studio gets the id, to put on the pad being edited
        body = json.dumps({"action": shot}).encode()
        _, res = await self.http("POST", "/api/test", {"X-DummyDeck-Pin": PIN, "Content-Type": "application/json"}, body)
        self.assertEqual(res["image"], new["image"])

    async def test_rejects_bad_uploads(self) -> None:
        self.assertEqual((await self.upload(b"<svg onload=alert(1)>"))[0], 400)
        self.assertEqual((await self.upload(self.PNG, pin="000000"))[0], 401)
        status, _ = await self.http("GET", "/images/../profiles.json")
        self.assertEqual(status, 404)
        status, _ = await self.http("GET", "/images/0123456789abcdef.png")
        self.assertEqual(status, 404)


class SchemaTests(unittest.TestCase):
    def page(self, **btn):
        return [{"id": "p", "rows": 1, "cols": 1, "buttons": [dict({"id": "b", "action": {"type": "delay", "value": 1}}, **btn)]}]

    def test_image_and_on_look(self) -> None:
        out = ProfileStore.validate_profiles(self.page(image="0123456789abcdef.png", image_mode="icon",
                                                       on={"label": "Muted", "color": "#ff0000", "bogus": 1}))
        b = out[0]["buttons"][0]
        self.assertEqual((b["image"], b["image_mode"]), ("0123456789abcdef.png", "icon"))
        self.assertEqual(b["on"], {"label": "Muted", "color": "#ff0000"})
        with self.assertRaises(ValueError):
            ProfileStore.validate_profiles(self.page(image="../../etc/passwd"))

    def test_cycle_and_page_rules(self) -> None:
        with self.assertRaises(ValueError):
            ProfileStore.validate_profiles(self.page(action={"type": "cycle", "steps": []}))
        with self.assertRaises(ValueError):
            ProfileStore.validate_profiles(self.page(action={"type": "page", "to": "sideways"}))
        nested = {"type": "cycle", "steps": [{"action": {"type": "cycle", "steps": [{"action": {"type": "delay"}}]}}]}
        with self.assertRaises(ValueError):
            ProfileStore.validate_profiles(self.page(action=nested))
        with self.assertRaises(ValueError):  # a deck can't be all folders
            ProfileStore.validate_profiles([{"id": "f", "folder": True, "rows": 1, "cols": 1, "buttons": []}])


if __name__ == "__main__":
    unittest.main()


class CastKeyTests(ServerTestCase):
    """The Nest Hub's cast link carries a deck-only key, never the PIN."""

    KEY = "cast-key-0123456789abcdef"

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.app.config["cast_key"] = self.KEY

    async def test_cast_key_opens_the_deck(self) -> None:
        c = await self.ws()
        await c.send({"type": "auth", "cast_key": self.KEY, "device_name": "Office display"})
        msg = await c.recv()
        self.assertEqual(msg["type"], "auth_ok", msg)
        self.assertEqual(self.app.phones()[0]["device_name"], "Office display")
        await c.send({"type": "press", "button_id": "bad"})
        self.assertEqual((await c.recv())["type"], "action_result")

    async def test_cast_key_is_refused_for_studio_and_wrong_keys(self) -> None:
        c = await self.ws()
        await c.send({"type": "auth", "cast_key": self.KEY, "client": "studio"})
        msg = await c.recv()
        self.assertEqual(msg["code"], "invalid_pin")
        c = await self.ws()
        await c.send({"type": "auth", "cast_key": "stale"})
        msg = await c.recv()
        self.assertIn("cast link is out of date", msg["message"])
        # Nor does it work as a PIN, on the WebSocket or the REST API.
        c = await self.ws()
        await c.send({"type": "auth", "pin": self.KEY})
        self.assertEqual((await c.recv())["code"], "invalid_pin")
        status, _ = await self.http("GET", "/api/profiles", {"X-DummyDeck-Pin": self.KEY})
        self.assertIn(status, (401, 429))  # refused (by now also rate-limited: 3 wrong tries)

    async def test_cast_url_and_key_generation(self) -> None:
        self.app.port = 8790
        url = self.app.cast_deck_url("Office display", "10.0.0.9")
        self.assertEqual(url, f"http://10.0.0.9:8790/deck#cast={self.KEY}&name=Office%20display")
        self.assertEqual(self.app.cast_deck_url("Hub", "fe80::1").split("/deck")[0], "http://[fe80::1]:8790")
        path = Path(self.tmp.name) / "config.json"
        first = srv.load_or_create_config(path)
        self.assertGreaterEqual(len(first["cast_key"]), 16)
        self.assertNotEqual(first["cast_key"], first["pin"])
        self.assertEqual(srv.load_or_create_config(path)["cast_key"], first["cast_key"])
        self.assertNotEqual(srv.load_or_create_config(path, reset_pin=True)["cast_key"], first["cast_key"])

    def test_only_this_user_can_read_the_settings(self) -> None:
        path = Path(self.tmp.name) / "config.json"
        mode = lambda: path.stat().st_mode & 0o777  # noqa: E731
        config = srv.load_or_create_config(path)
        self.assertEqual(mode(), 0o600)
        path.chmod(0o644)  # as versions up to 1.12.0 left it
        self.assertEqual(srv.load_or_create_config(path), config)
        self.assertEqual(mode(), 0o600)
        path.with_suffix(".tmp").write_text("left by a crash")
        path.with_suffix(".tmp").chmod(0o644)
        srv.write_private(path, {**config, "server_name": "Desk"})
        self.assertEqual(mode(), 0o600)
        self.assertEqual(srv.load_or_create_config(path)["server_name"], "Desk")


class PairingAndBackupTests(ServerTestCase):
    AUTH = {"X-DummyDeck-Pin": PIN, "Content-Type": "application/json"}

    async def test_pairing_codes(self) -> None:
        self.assertEqual((await self.http("GET", "/api/pair"))[0], 401)
        status, reply = await self.http("GET", "/api/pair", self.AUTH)
        self.assertEqual(status, 200)
        self.assertTrue(reply["codes"][0]["url"].endswith(f"/pair#pin={PIN}"))
        self.assertTrue(reply["codes"][0]["svg"].startswith("<svg"))
        self.assertEqual((await self.http("GET", "/pair"))[0], 200)

    async def load(self, data) -> "tuple[int, dict]":
        return await self.http("POST", "/api/backup", self.AUTH, json.dumps(data).encode())

    async def test_backup_there_and_back(self) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"x" * 40
        image = self.app.save_image(png)
        self.app.save_image(png + b"unused")
        pages = [{"id": "p", "name": "P", "rows": 1, "cols": 1, "buttons": [
            {"id": "a", "row": 0, "col": 0, "image": image, "action": {"type": "discord", "op": "mute"}}]}]
        self.app.store.replace_all(pages)
        self.app.config["triggers"] = [{"when": {"type": "discord", "op": "mute"}, "start": {"page": "p"}, "stop": None}]
        await self.app.integrations.update("discord", False, {"client_id": "77", "client_secret": "topsecret"})
        self.app.integrations.instances["discord"].settings["access_token"] = "tokentoken"
        self.assertEqual((await self.http("GET", "/api/backup"))[0], 401)
        status, saved = await self.http("GET", "/api/backup", self.AUTH)
        self.assertEqual((status, list(saved["images"])), (200, [image]))
        for secret in ("topsecret", "tokentoken", PIN):
            self.assertNotIn(secret, json.dumps(saved))

        before = self.app.store.profiles
        self.app.store.replace_all([{"id": "q", "name": "Q", "rows": 1, "cols": 1, "buttons": []}])
        self.app.config["triggers"] = []
        (self.app.images_dir / image).unlink()
        await self.app.integrations.update("discord", False, {"client_id": "other"})
        self.assertEqual(await self.load(saved), (200, {"ok": True}))
        self.assertEqual(self.app.store.profiles, before)
        self.assertEqual((self.app.images_dir / image).read_bytes(), png)
        self.assertEqual(len(self.app.config["triggers"]), 1)
        settings = self.app.integrations.instances["discord"].settings
        self.assertEqual((settings["client_id"], settings["client_secret"]), ("77", "topsecret"))

    async def test_a_bad_backup_changes_nothing(self) -> None:
        before = json.dumps(self.app.store.profiles)
        good = {"app": "DummyDeck", "pages": [{"id": "z", "rows": 1, "cols": 1}]}
        for bad in ([], {"app": "Other"}, {"app": "DummyDeck"}, {**good, "images": {"a": "%%"}}, {**good, "images": {"a": "aGk="}}, {**good, "images": [1]},
                    {**good, "game_rules": [1]}, {**good, "triggers": 5}, {**good, "apps": {"obs": 1}}, {**good, "apps": {"obs": {"settings": {"port": "x"}}}}):
            self.assertEqual((await self.load(bad))[0], 400, bad)
        self.assertEqual(json.dumps(self.app.store.profiles), before)
        self.assertEqual((await self.load({**good, "apps": {"gone": {"enabled": True}}}))[0], 200)

    async def test_only_a_backup_with_the_pin_may_be_large(self) -> None:
        big = {"Content-Length": str(3 * 1024 * 1024), "Content-Type": "application/json"}
        self.assertEqual((await self.http("POST", "/api/backup", big))[0], 413)
        self.assertEqual((await self.http("POST", "/api/test", {**big, "X-DummyDeck-Pin": PIN}))[0], 413)


class QrTests(unittest.TestCase):
    def test_known_code(self) -> None:
        """Compared once with two QR readers. A change here has to be checked with one again."""
        import hashlib

        import qr

        found = {}
        for text in ("A", "http://192.168.1.42:8790/pair#pin=123456", "x" * 106):
            rows = qr.matrix(text)
            found[len(rows)] = hashlib.sha256("".join("01"[v] for row in rows for v in row).encode()).hexdigest()[:12]
        self.assertEqual(found, {21: "2092585037e9", 29: "e83185e74e02", 41: "7c10b09ae528"})
        with self.assertRaises(ValueError):
            qr.matrix("x" * 107)


class DataDirTests(unittest.TestCase):
    """--data-dir (used by the AppImage) keeps settings out of the app folder and seeds the sample deck."""

    def test_fresh_data_dir_is_seeded(self) -> None:
        import socket as _socket
        import subprocess
        import time as _time
        import urllib.request

        with _socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            proc = subprocess.Popen(
                [sys.executable, srv.__file__, "--host", "127.0.0.1", "--port", str(port), "--discovery-port", "0", "--data-dir", str(data)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                info = None
                for _ in range(100):
                    try:
                        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/info", headers={"Host": f"127.0.0.1:{port}"})
                        info = json.loads(urllib.request.urlopen(req, timeout=1).read())
                        break
                    except OSError:
                        _time.sleep(0.1)
                self.assertIsNotNone(info, "server did not start")
                config = json.loads((data / "config.json").read_text())
                self.assertEqual(info["pin"], config["pin"])
                sample = json.loads((Path(srv.__file__).parent / "profiles.json").read_text())
                self.assertEqual(json.loads((data / "profiles.json").read_text()), sample)
            finally:
                proc.terminate()
                proc.wait(5)
