"""Integration tests against simulated apps that speak each app's real protocol.

Run from the repository root:  python3 -m unittest discover -s desktop/tests
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.server
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import dbusproto  # noqa: E402
import wsproto  # noqa: E402
from actions import ActionResult  # noqa: E402
from fake_hue import FakeBridge  # noqa: E402
from integrations import IntegrationManager  # noqa: E402
from integrations import discord as discord_mod  # noqa: E402
from integrations import midi, sensors  # noqa: E402
from integrations.dummylauncher import process_start  # noqa: E402
from integrations.goxlr import apply_patch  # noqa: E402


async def wait_until(cond: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


async def ws_server(handler) -> "tuple[asyncio.AbstractServer, int]":
    async def on_client(reader, writer):
        conn, target, _ = await wsproto.server_handshake(reader, writer)
        if conn is None:
            return
        try:
            await handler(conn, target)
        except wsproto.WebSocketClosed:
            pass

    server = await asyncio.start_server(on_client, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


def sha_auth(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.saved: Dict[str, Any] = {}
        self.changes = 0
        self.servers: List[Any] = []

        async def on_change():
            self.changes += 1

        self.mgr = IntegrationManager({}, save=lambda d: self.saved.update(d), on_change=on_change)

    async def asyncTearDown(self) -> None:
        await self.mgr.stop_all()
        for s in self.servers:
            if isinstance(s, http.server.HTTPServer):
                await asyncio.to_thread(s.shutdown)
                s.server_close()
            else:
                s.close()

    async def enable(self, name: str, **settings):
        inst = await self.mgr.update(name, True, settings)
        return inst


# --------------------------------------------------------------------------- OBS


class FakeOBS:
    def __init__(self, password: str = "") -> None:
        self.password = password
        self.scene = "Main"
        self.muted = {"Mic": False}
        self.recording = False
        self.blur = False
        self.requests: List[Any] = []
        self.items = {("Main", "Camera"): [7, True]}
        self.conns: List[wsproto.WebSocketConnection] = []

    async def handler(self, conn, target):
        hello: Dict[str, Any] = {"obsWebSocketVersion": "5.5.0", "rpcVersion": 1}
        if self.password:
            hello["authentication"] = {"salt": "s4lt", "challenge": "ch4ll"}
        await conn.send_json({"op": 0, "d": hello})
        ident = await conn.recv_json()
        if self.password and ident["d"].get("authentication") != sha_auth(self.password, "s4lt", "ch4ll"):
            await conn.close(4009)
            return
        await conn.send_json({"op": 2, "d": {"negotiatedRpcVersion": 1}})
        self.conns.append(conn)
        while True:
            msg = await conn.recv_json()
            d = msg["d"]
            rt, data = d["requestType"], d.get("requestData", {})
            ok, resp = True, {}
            event = None
            if rt == "GetSceneList":
                resp = {"currentProgramSceneName": self.scene, "scenes": [{"sceneName": "BRB"}, {"sceneName": "Main"}]}
            elif rt == "GetInputList":
                resp = {"inputs": [{"inputName": "Mic", "inputKind": "pulse_input_capture"}, {"inputName": "Cam", "inputKind": "v4l2_input"},
                                   {"inputName": "Horn", "inputKind": "ffmpeg_source"}, {"inputName": "Title", "inputKind": "text_ft2_source_v2"}]}
            elif rt == "GetInputMute":
                if data["inputName"] in self.muted:
                    resp = {"inputMuted": self.muted[data["inputName"]]}
                else:
                    ok = False
            elif rt == "GetSceneItemList":
                resp = {"sceneItems": [{"sourceName": src, "sceneItemId": v[0], "sceneItemEnabled": v[1]}
                                       for (sc, src), v in self.items.items() if sc == data["sceneName"]]}
            elif rt == "GetRecordStatus":
                resp = {"outputActive": self.recording, "outputPaused": False}
            elif rt in {"GetStreamStatus", "GetVirtualCamStatus"}:
                resp = {"outputActive": False}
            elif rt == "GetReplayBufferStatus":
                ok = False  # replay buffer not enabled
            elif rt == "SetCurrentProgramScene":
                self.scene = data["sceneName"]
                event = ("CurrentProgramSceneChanged", {"sceneName": self.scene})
            elif rt == "SetInputMute":
                self.muted[data["inputName"]] = data["inputMuted"]
                event = ("InputMuteStateChanged", {"inputName": data["inputName"], "inputMuted": data["inputMuted"]})
            elif rt == "SetSceneItemEnabled":
                self.items[(data["sceneName"], "Camera")][1] = data["sceneItemEnabled"]
                event = ("SceneItemEnableStateChanged", {"sceneName": data["sceneName"], "sceneItemId": data["sceneItemId"], "sceneItemEnabled": data["sceneItemEnabled"]})
            elif rt == "GetSourceFilterList":
                resp = {"filters": [{"filterName": "Blur", "filterEnabled": self.blur}] if data["sourceName"] == "Cam" else []}
            elif rt == "SetSourceFilterEnabled":
                self.blur = data["filterEnabled"]
                event = ("SourceFilterEnableStateChanged", data)
            elif rt == "GetRecordDirectory":
                resp = {"recordDirectory": "/home/me/Videos"}
            elif rt in {"SaveSourceScreenshot", "SetInputVolume", "TriggerMediaInputAction", "SetInputSettings", "CreateRecordChapter"}:
                self.requests.append((rt, data))
            elif rt == "StartRecord":
                self.recording = True
                event = ("RecordStateChanged", {"outputActive": True, "outputState": "OBS_WEBSOCKET_OUTPUT_STARTED"})
            else:
                ok = False
            await conn.send_json({"op": 7, "d": {"requestType": rt, "requestId": d["requestId"],
                                                 "requestStatus": {"result": ok, "code": 100 if ok else 600},
                                                 "responseData": resp}})
            if event:
                await conn.send_json({"op": 5, "d": {"eventType": event[0], "eventIntent": 4, "eventData": event[1]}})


class OBSTests(Base):
    async def test_connect_state_and_actions(self) -> None:
        fake = FakeOBS(password="hunter2")
        server, port = await ws_server(fake.handler)
        self.servers.append(server)
        obs = await self.enable("obs", port=port, password="hunter2")
        await wait_until(lambda: obs.connected)

        scene_main = {"type": "obs", "op": "scene", "scene": "Main"}
        scene_brb = {"type": "obs", "op": "scene", "scene": "BRB"}
        self.assertTrue(self.mgr.button_state(scene_main))
        self.assertFalse(self.mgr.button_state(scene_brb))
        self.assertEqual((await obs.options())["scenes"], ["Main", "BRB"])
        self.assertEqual((await obs.options())["inputs"], ["Mic"])  # Cam has no audio

        res = await self.mgr.execute(scene_brb)
        self.assertTrue(res.ok, res.message)
        await wait_until(lambda: self.mgr.button_state(scene_brb) is True)
        self.assertFalse(self.mgr.button_state(scene_main))

        mic = {"type": "obs", "op": "mute", "input": "Mic", "mode": "toggle"}
        self.assertFalse(self.mgr.button_state(mic))
        self.assertTrue((await self.mgr.execute(mic)).ok)
        await wait_until(lambda: self.mgr.button_state(mic) is True)
        self.assertTrue(fake.muted["Mic"])

        cam = {"type": "obs", "op": "source", "scene": "Main", "source": "Camera", "mode": "off"}
        self.assertTrue((await self.mgr.execute(cam)).ok)
        await wait_until(lambda: self.mgr.button_state(cam) is False)

        rec = {"type": "obs", "op": "record", "mode": "toggle"}
        self.assertTrue((await self.mgr.execute(rec)).ok)
        await wait_until(lambda: self.mgr.button_state(rec) is True)
        self.assertIsNone(self.mgr.button_state({"type": "obs", "op": "replay"}))  # replay buffer off in OBS

        self.assertEqual({k: v for k, v in (await obs.options()).items() if k in {"media", "texts", "filtered", "filters"}},
                         {"media": ["Horn"], "texts": ["Title"], "filtered": ["Cam"], "filters": ["Blur"]})
        blur = {"type": "obs", "op": "filter", "source": "Cam", "filter": "Blur", "mode": "toggle"}
        self.assertFalse(self.mgr.button_state(blur))
        self.assertTrue((await self.mgr.execute(blur)).ok)
        await wait_until(lambda: self.mgr.button_state(blur) is True)
        self.assertFalse((await self.mgr.execute({**blur, "filter": "Gone"})).ok)
        for action in ({"op": "screenshot"}, {"op": "volume", "input": "Mic", "db": "-6"}, {"op": "media", "input": "Horn"},
                       {"op": "text", "input": "Title", "text": "BRB"}, {"op": "chapter"}):
            res = await self.mgr.execute({"type": "obs", **action})
            self.assertTrue(res.ok, res.message)
        shot, *rest = fake.requests
        self.assertRegex(shot[1].pop("imageFilePath"), r"^/home/me/Videos/Screenshot [-\d]+ [-\d]+\.png$")
        self.assertEqual(shot, ("SaveSourceScreenshot", {"sourceName": "BRB", "imageFormat": "png"}))
        self.assertEqual(rest, [
            ("SetInputVolume", {"inputName": "Mic", "inputVolumeDb": -6.0}),
            ("TriggerMediaInputAction", {"inputName": "Horn", "mediaAction": "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_RESTART"}),
            ("SetInputSettings", {"inputName": "Title", "inputSettings": {"text": "BRB"}, "overlay": True}),
            ("CreateRecordChapter", {})])

        bad = await self.mgr.execute({"type": "obs", "op": "nope"})
        self.assertFalse(bad.ok)

    async def test_wrong_password(self) -> None:
        server, port = await ws_server(FakeOBS(password="right").handler)
        self.servers.append(server)
        obs = await self.enable("obs", port=port, password="wrong")
        await wait_until(lambda: obs.status == "error")
        self.assertIn("password", obs.status_message)
        res = await self.mgr.execute({"type": "obs", "op": "scene", "scene": "Main"})
        self.assertFalse(res.ok)
        self.assertIn("not connected", res.message)

    async def test_not_running(self) -> None:
        obs = await self.enable("obs", port=1)
        await wait_until(lambda: obs.status == "disconnected")
        self.assertIn("refused", obs.status_message)

    async def test_disabled_integration(self) -> None:
        res = await self.mgr.execute({"type": "obs", "op": "scene", "scene": "Main"})
        self.assertFalse(res.ok)
        self.assertIn("turned off", res.message)


# --------------------------------------------------------------------------- VTube Studio


class VTSTests(Base):
    async def test_token_flow_expressions_and_hotkeys(self) -> None:
        triggered = []
        active = {"Smile.exp3.json": False, "Angry.exp3.json": True}
        scene: Dict[str, Any] = {"items": [], "on": False, "preset": ""}
        changes: List[Any] = []

        async def handler(conn, target):
            while True:
                msg = await conn.recv_json()
                mt, d = msg["messageType"], msg.get("data", {})
                out: Dict[str, Any] = {}
                if mt == "AuthenticationTokenRequest":
                    out = {"authenticationToken": "tok123"}
                elif mt == "AuthenticationRequest":
                    out = {"authenticated": d.get("authenticationToken") == "tok123"}
                elif mt == "CurrentModelRequest":
                    out = {"modelName": "Dummy", "modelID": "m1"}
                elif mt == "ExpressionStateRequest":
                    out = {"expressions": [{"file": k, "active": v} for k, v in active.items()]}
                elif mt == "ExpressionActivationRequest":
                    active[d["expressionFile"]] = d["active"]
                elif mt == "ItemListRequest":
                    out = {"itemInstancesInScene": [{"fileName": f} for f in scene["items"]],
                           "availableItemFiles": [{"fileName": "hat.png"}] if d.get("includeAvailableItemFiles") else []}
                elif mt == "PostProcessingListRequest":
                    out = {"postProcessingActive": scene["on"], "presetIsActive": bool(scene["preset"]), "activePreset": scene["preset"],
                           "postProcessingPresets": ["Rain"] if d.get("fillPostProcessingPresetsArray") else []}
                elif mt in {"ItemLoadRequest", "ItemUnloadRequest", "PostProcessingUpdateRequest", "ColorTintRequest", "MoveModelRequest"}:
                    changes.append((mt, d))
                    if mt == "ItemLoadRequest":
                        scene["items"].append(d["fileName"])
                    elif mt == "ItemUnloadRequest":
                        scene["items"] = [f for f in scene["items"] if f not in d["fileNames"]]
                    elif mt == "PostProcessingUpdateRequest":
                        scene.update(on=d["postProcessingOn"], preset=d.get("presetToSet", scene["preset"]))
                    elif mt == "ColorTintRequest":
                        out = {"matchedArtMeshes": 0 if d["artMeshMatcher"].get("nameContains") == ["wing"] else 3}
                elif mt == "HotkeysInCurrentModelRequest":
                    out = {"availableHotkeys": [{"name": "Wave", "hotkeyID": "hk1"}]}
                elif mt == "HotkeyTriggerRequest":
                    triggered.append(d["hotkeyID"])
                elif mt == "AvailableModelsRequest":
                    out = {"availableModels": [{"modelName": "Dummy", "modelID": "m1"}]}
                await conn.send_json({"apiName": "VTubeStudioPublicAPI", "requestID": msg["requestID"],
                                      "messageType": mt.replace("Request", "Response"), "data": out})

        server, port = await ws_server(handler)
        self.servers.append(server)
        vts = await self.enable("vts", port=port)
        await wait_until(lambda: vts.connected)
        self.assertEqual(self.saved["vts"]["token"], "tok123")  # token persisted after Allow

        smile = {"type": "vts", "op": "expression", "expression": "Smile.exp3.json", "mode": "toggle"}
        self.assertFalse(self.mgr.button_state(smile))
        self.assertTrue((await self.mgr.execute(smile)).ok)
        self.assertTrue(active["Smile.exp3.json"])
        self.assertTrue(self.mgr.button_state(smile))

        self.assertTrue((await self.mgr.execute({"type": "vts", "op": "hotkey", "hotkey": "Wave"})).ok)
        self.assertEqual(triggered, ["hk1"])  # resolved by name
        self.assertTrue(self.mgr.button_state({"type": "vts", "op": "model", "model": "Dummy"}))
        opts = await vts.options()
        self.assertEqual(opts["hotkeys"], ["Wave"])
        self.assertIn("Angry.exp3.json", opts["expressions"])

        options = await vts.options()
        self.assertEqual((options["items"], options["effects"]), (["hat.png"], ["Rain"]))
        hat = {"type": "vts", "op": "item", "item": "hat.png", "size": 50, "y": 60}
        self.assertFalse(self.mgr.button_state(hat))
        self.assertTrue((await self.mgr.execute(hat)).ok)
        self.assertTrue(self.mgr.button_state(hat))
        self.assertEqual(changes.pop()[1], {"fileName": "hat.png", "size": 0.5, "fadeTime": 0.3, "positionX": 0.0, "positionY": 0.6})
        self.assertTrue((await self.mgr.execute(hat)).ok)
        self.assertFalse(self.mgr.button_state(hat))
        rain = {"type": "vts", "op": "effects", "preset": "Rain"}
        self.assertTrue((await self.mgr.execute(rain)).ok)
        self.assertTrue(self.mgr.button_state(rain))
        await self.mgr.execute(rain)
        self.assertFalse(scene["on"])
        changes.clear()
        self.assertTrue((await self.mgr.execute({"type": "vts", "op": "tint", "color": "#ff8000", "seconds": 0.1})).ok)
        await wait_until(lambda: len(changes) == 2)
        self.assertEqual([tuple(c["colorTint"].values()) for _, c in changes], [(255, 128, 0, 255), (255, 255, 255, 255)])
        self.assertFalse((await self.mgr.execute({"type": "vts", "op": "tint", "color": "#ff8000", "part": "wing"})).ok)
        self.assertTrue((await self.mgr.execute({"type": "vts", "op": "move", "x": -50, "size": "", "rotation": 0})).ok)
        self.assertEqual(changes[-1][1], {"timeInSeconds": 0.5, "valuesAreRelativeToModel": False, "positionX": -0.5, "rotation": 0.0})
        self.assertFalse((await self.mgr.execute({"type": "vts", "op": "move"})).ok)


# --------------------------------------------------------------------------- HTTP-based fakes


class _JsonHandler(http.server.BaseHTTPRequestHandler):
    routes: Dict[str, Callable] = {}

    def _go(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        ctype = self.headers.get("Content-Type", "")
        if "json" in ctype and raw:
            body = json.loads(raw)
        elif raw:
            body = dict(urllib.parse.parse_qsl(raw.decode()))
        else:
            body = None
        parsed = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        fn = self.server.routes.get((self.command, parsed.path))  # type: ignore[attr-defined]
        if fn is None:
            status, out = 404, {"message": "not found"}
        else:
            status, out = fn(self, body, query)
        data = json.dumps(out).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PATCH = do_PUT = _go

    def log_message(self, *a):
        pass


def http_fake(routes) -> "tuple[http.server.ThreadingHTTPServer, str]":
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _JsonHandler)
    srv.routes = routes  # type: ignore[attr-defined]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class EventStream:
    """GET /api/events of DummyController and DummyTuber: what answer() returns now, and again after it changed."""

    def __init__(self, answer, *first: Any) -> None:
        self.answer, self.first = answer, first

    def __call__(self, h, body, q):
        status, last = self.answer(h, body, q)
        if status != 200:
            return status, last
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.end_headers()
        try:
            for said in (last, *self.first):
                h.wfile.write(b"data: " + json.dumps(said).encode() + b"\n\n")
            last = json.dumps(last)
            while True:
                time.sleep(0.02)
                now = json.dumps(self.answer(h, body, q)[1])
                h.wfile.write(f"data: {now}\n\n".encode() if now != last else b": \n\n")
                last = now
        except OSError:
            return None  # the listener left


class DummyTuberTests(Base):
    async def test_state_actions_and_token(self) -> None:
        active: List[str] = []
        calls = []
        held: Dict[str, Any] = {}

        def state(h, body, q):
            if h.headers.get("X-DummyTuber-Token") != "sekrit":
                return 401, {"ok": False, "error": "Token required"}
            return 200, {"ok": True, "expressions": ["happy", "sad"], "active": active, "reactions": ["bonk"],
                         "motions": ["sway", "stop"], "params": ["ParamAngleX"], "backgrounds": ["green"], "rules": ["Raid!"], **held}

        def action(h, body, q):
            if h.headers.get("X-DummyTuber-Token") != "sekrit":
                return 401, {"ok": False, "error": "Token required"}
            calls.append(body)
            if body["type"] == "expression":
                if body["name"] in active:
                    active.remove(body["name"])
                else:
                    active.append(body["name"])
            elif body["type"] == "clear_expressions":
                active.clear()
            elif body["type"] == "controller":
                held["controller"] = True
            return 200, {"ok": True, "message": f"did {body['type']}"}

        srv, url = http_fake({("GET", "/api/events"): EventStream(state), ("POST", "/api/action"): action})
        self.servers.append(srv)
        port = srv.server_address[1]

        dt = await self.enable("dummytuber", port=port, token="wrong")
        await wait_until(lambda: dt.status == "error")
        self.assertIn("token", dt.status_message.lower())

        dt = await self.enable("dummytuber", token="sekrit")
        await wait_until(lambda: dt.connected)
        happy = {"type": "dummytuber", "op": "expression", "name": "happy", "mode": "toggle"}
        self.assertFalse(self.mgr.button_state(happy))
        res = await self.mgr.execute(happy)
        self.assertTrue(res.ok, res.message)
        await wait_until(lambda: self.mgr.button_state(happy))
        self.assertTrue(self.mgr.button_state(dict(happy, name="Happy")))  # DummyTuber ignores case, so do we
        self.assertFalse(self.mgr.button_state(dict(happy, name="sad")))
        await self.mgr.execute({"type": "dummytuber", "op": "reaction", "name": "bonk"})
        await self.mgr.execute({"type": "dummytuber", "op": "discord_post", "text": "hi", "snapshot": "yes"})
        self.assertEqual(calls[1], {"type": "reaction", "name": "bonk"})
        self.assertEqual(calls[2], {"type": "discord_post", "text": "hi", "snapshot": True})
        await self.mgr.execute({"type": "dummytuber", "op": "param", "id": "ParamAngleX", "value": 10, "seconds": 2})
        self.assertEqual(calls[3], {"type": "param", "id": "ParamAngleX", "value": 10.0, "seconds": 2.0})
        options = await dt.options()
        self.assertEqual((options["reactions"], options["rules"], options["lighting"]), (["bonk"], ["Raid!"], []))
        hold = {"type": "dummytuber", "op": "controller"}
        self.assertIsNone(self.mgr.button_state(hold))  # a DummyTuber that can't do it yet
        await self.mgr.execute(hold)
        self.assertEqual(calls[4], {"type": "controller", "mode": "toggle"})
        await wait_until(lambda: self.mgr.button_state(hold))
        await self.mgr.execute({"type": "dummytuber", "op": "clear_expressions"})
        await wait_until(lambda: not self.mgr.button_state(happy))
        held["looks"] = {"skin": "alien green"}
        green = {"type": "dummytuber", "op": "look", "what": "skin", "to": "Alien green", "seconds": 60}
        await self.mgr.execute(green)
        self.assertEqual(calls[-1], {"type": "look", "what": "skin", "to": "Alien green", "seconds": 60.0})
        await wait_until(lambda: self.mgr.button_state(green))
        self.assertEqual([self.mgr.button_state({**green, **more}) for more in ({}, {"to": "random"}, {"to": "blue"}, {"what": "size"})], [True, True, False, False])


class DummyPSCTests(Base):
    async def test_state_switches_and_flash(self) -> None:
        config = {"output_mode": "sony", "lightbar_color": "#112233", "suppress_rumble": False, "low_battery_threshold_pct": 20}
        telemetry = {"battery_pct": 15, "charging": False}
        extra: Dict[str, Any] = {"hide_error": None}
        effects: List[Any] = []

        def status(h, body, q):
            return 200, {"controller": {"name": "DualSense"}, "telemetry": telemetry, "config": dict(config), **extra}

        def update(h, body, q):
            if body.get("output_mode") == "bad":
                return 400, {"error": "output_mode must be 'sony' or 'xbox'"}
            config.update(body)
            return status(h, body, q)

        srv, _ = http_fake({("GET", "/api/events"): EventStream(lambda h, b, q: (200, {"status": status(h, b, q)[1]}), {"combo": "ps+triangle"}), ("POST", "/api/config"): update,
                            ("POST", "/api/effect"): lambda h, b, q: (effects.append(b), (200, {"ok": True, "message": "Rumbling"}))[1]})
        self.servers.append(srv)
        pressed: List[str] = []
        self.mgr.on_combo = pressed.append
        psc = await self.enable("dummypsc", port=srv.server_address[1])
        await wait_until(lambda: psc.connected)

        def pad(op, **kw):
            return {"type": "dummypsc", "op": op, **kw}

        await wait_until(lambda: pressed == ["ps+triangle"])
        self.assertEqual(self.mgr.live_text("battery"), "15%")

        self.assertTrue(self.mgr.button_state(pad("battery")))  # 15% is low
        self.assertEqual((await self.mgr.execute(pad("battery"))).message, "DualSense: 15%")
        await self.mgr.execute(pad("hide", mode="on"))
        self.assertTrue(self.mgr.button_state(pad("hide")))
        extra["hide_error"] = "steam still has it open"  # on, but it doesn't work
        await wait_until(lambda: not self.mgr.button_state(pad("hide")))
        self.assertTrue(self.mgr.button_state(pad("rumble")))
        await self.mgr.execute(pad("rumble", mode="toggle"))
        self.assertTrue(config["suppress_rumble"])
        self.assertFalse(self.mgr.button_state(pad("rumble")))
        self.assertTrue(self.mgr.button_state(pad("lightbar", color="112233")))
        self.assertFalse((await self.mgr.execute(pad("lightbar", color="red"))).ok)
        res = await self.mgr.execute(pad("output_mode", target="bad"))
        self.assertIn("must be", res.message)

        self.assertEqual((await self.mgr.execute(pad("buzz", strength=500, seconds=1))).message, "Rumbling")
        self.assertEqual(effects, [{"rumble": 100, "seconds": 1.0}])

        # Two overlapping flashes still end on the color from before the first.
        await self.mgr.execute(pad("flash", color="#ff0000", seconds=5))
        await self.mgr.execute(pad("flash", color="#00ff00", seconds=0.2))
        self.assertEqual(config["lightbar_color"], "#00ff00")
        await wait_until(lambda: config["lightbar_color"] == "#112233")
        # Turning the integration off mid-flash puts the color back too.
        await self.mgr.execute(pad("flash", color="#ff0000", seconds=30))
        await psc.stop()
        self.assertEqual(config["lightbar_color"], "#112233")


class HomeAssistantTests(Base):
    async def test_switches_scenes_and_live_text(self) -> None:
        states = {"light.studio": "off", "sensor.temp": "21.5", "scene.live": "unknown"}
        calls: List[Dict[str, Any]] = []
        conns: List[wsproto.WebSocketConnection] = []

        def described(entity):
            unit = {"unit_of_measurement": "°C"} if entity == "sensor.temp" else {}
            return {"entity_id": entity, "state": states[entity], "attributes": {"friendly_name": entity.split(".")[1].title(), **unit}}

        async def handler(conn, target):
            self.assertEqual(target, "/api/websocket")
            await conn.send_json({"type": "auth_required"})
            if (await conn.recv_json())["access_token"] != "tok":
                await conn.send_json({"type": "auth_invalid"})
                return
            await conn.send_json({"type": "auth_ok"})
            conns.append(conn)
            last = 0
            while True:
                msg = await conn.recv_json()
                self.assertGreater(msg["id"], last)
                last = msg["id"]
                result = [described(e) for e in states] if msg["type"] == "get_states" else None
                if msg["type"] == "call_service":
                    calls.append(msg)
                await conn.send_json({"id": msg["id"], "type": "result", "success": True, "result": result})
                if msg["type"] == "call_service" and msg["domain"] == "homeassistant":
                    states["light.studio"] = "on" if msg["service"] == "turn_on" else "off"
                    await conn.send_json({"id": 1, "type": "event", "event": {"data": {"entity_id": "light.studio", "new_state": described("light.studio")}}})

        server, port = await ws_server(handler)
        self.servers.append(server)
        ha = await self.enable("homeassistant", url=f"http://127.0.0.1:{port}/", token="wrong")
        await wait_until(lambda: ha.status == "error")
        ha = await self.enable("homeassistant", token="tok")
        await wait_until(lambda: ha.connected)
        light = {"type": "homeassistant", "op": "switch", "entity": "light.studio", "mode": "toggle"}
        self.assertFalse(self.mgr.button_state(light))
        self.assertEqual((await self.mgr.execute(light)).message, "Studio on")
        await wait_until(lambda: self.mgr.button_state(light) is True)
        await self.mgr.execute({"type": "homeassistant", "op": "light", "entity": "light.studio", "color": "#ff8000", "brightness": 150})
        self.assertEqual(calls[-1]["service_data"], {"rgb_color": [255, 128, 0], "brightness_pct": 100})
        self.assertTrue((await self.mgr.execute({"type": "homeassistant", "op": "run", "entity": "scene.live"})).ok)
        self.assertEqual((calls[-1]["domain"], calls[-1]["target"]), ("scene", {"entity_id": "scene.live"}))
        self.assertFalse((await self.mgr.execute({"type": "homeassistant", "op": "run", "entity": "light.studio"})).ok)
        self.assertEqual(self.mgr.live_text("ha:sensor.temp"), "21.5°C")
        self.assertEqual(self.mgr.live_text("ha:sensor.gone"), "–")
        self.assertIsNone(self.mgr.live_text("nonsense"))

    def test_addresses(self) -> None:
        from integrations.homeassistant import websocket_url
        self.assertEqual(websocket_url("homeassistant.local"), "ws://homeassistant.local:8123/api/websocket")
        self.assertEqual(websocket_url("http://10.0.0.5:8123/"), "ws://10.0.0.5:8123/api/websocket")
        self.assertEqual(websocket_url("https://ha.example.com"), "wss://ha.example.com/api/websocket")


class FakeBus:
    """The desktop's message bus, with music players on it."""

    def __init__(self) -> None:
        self.players: Dict[str, Dict[str, Any]] = {}  # name -> {"owner", "status", "title", ...}
        self.calls: List[Any] = []
        self.writer: Any = None
        self.server: Any = None

    async def start(self, path: Path) -> None:
        self.server = await asyncio.start_unix_server(self.on_client, str(path))

    async def on_client(self, reader, writer) -> None:
        try:
            assert (await reader.readline()).startswith(b"\0AUTH EXTERNAL ")
            writer.write(b"OK 0123\r\n")
            assert await reader.readline() == b"BEGIN\r\n"
            self.writer = writer
            while True:
                msg = await dbusproto.read_message(reader)
                member, answer = msg.fields["member"], ("", ())
                if member == "Hello":
                    answer = ("s", (":1.4",))
                elif member == "ListNames":
                    answer = ("as", (["org.freedesktop.DBus", *self.players],))
                elif member == "GetNameOwner":
                    answer = ("s", (self.players[msg.body[0]]["owner"],))
                elif member == "GetAll":
                    p = next(p for p in self.players.values() if p["owner"] == msg.fields["destination"])
                    meta = {"mpris:length": ("x", 1), "xesam:title": ("s", p["title"]), "xesam:artist": ("as", p["artists"]), "mpris:artUrl": ("s", p.get("cover", ""))}
                    answer = ("a{sv}", ({"CanPlay": ("b", True), "Volume": ("d", 0.5), "PlaybackStatus": ("s", p["status"]), "Metadata": ("a{sv}", meta)},))
                elif member != "AddMatch":
                    self.calls.append((msg.fields["destination"], member))
                    if member == "Previous":
                        writer.write(dbusproto.encode(dbusproto.ERROR, 1, "s", ("no such song",), reply_to=msg.serial, error="org.x.Failed"))
                        continue
                writer.write(dbusproto.encode(dbusproto.REPLY, 1, answer[0], answer[1], reply_to=msg.serial))
        except (EOFError, ConnectionError):
            pass
        finally:
            writer.close()

    def signal(self, sender: str, member: str, signature: str, *body: Any) -> None:
        self.writer.write(dbusproto.encode(dbusproto.SIGNAL, 2, signature, body, sender=sender, path="/x", interface="i", member=member))

    def player(self, name: str, **state: Any) -> None:
        """Start a player or change it."""
        name = "org.mpris.MediaPlayer2." + name
        new = name not in self.players
        p = self.players.setdefault(name, {"owner": f":1.{len(self.players) + 5}"})
        p.update(state)
        if new:
            self.signal("org.freedesktop.DBus", "NameOwnerChanged", "sss", name, "", p["owner"])
        else:
            self.signal(p["owner"], "PropertiesChanged", "sa{sv}as", "org.mpris.MediaPlayer2.Player", {}, ["Metadata"])

    def quit(self, name: str) -> None:
        p = self.players.pop("org.mpris.MediaPlayer2." + name)
        self.signal("org.freedesktop.DBus", "NameOwnerChanged", "sss", "org.mpris.MediaPlayer2." + name, p["owner"], "")


class DBusProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_messages(self) -> None:
        # A signal as libdbus, the reference library, writes it
        raw = bytes.fromhex(
            "6c040101e9000000010000007600000001016f00170000002f6f72672f6d707269732f4d65646961506c617965723200020173001f0000006f72672e"
            "667265656465736b746f702e444275732e50726f7065727469657300030173001100000050726f706572746965734368616e67656400000000000000"
            "080167000873617b73767d61730000001d0000006f72672e6d707269732e4d65646961506c61796572322e506c61796572000000b400000008000000"
            "4d657461646174610005617b73767d00700000000b000000786573616d3a7469746c6500017300000500000054c3a973740000000c00000078657361"
            "6d3a61727469737400026173000000000e00000001000000410000000100000042000000000000000c0000006d707269733a6c656e67746800017800"
            "00000000050000000000000006000000566f6c756d65000164000000000000000000e03f0700000043616e506c617900016200000100000009000000"
            "040000005261746500"
        )
        reader = asyncio.StreamReader()
        reader.feed_data(raw)
        msg = await dbusproto.read_message(reader)
        self.assertEqual(msg.fields["member"], "PropertiesChanged")
        self.assertEqual(msg.body, ["org.mpris.MediaPlayer2.Player", {
            "Metadata": {"xesam:title": "Tést", "xesam:artist": ["A", "B"], "mpris:length": 5}, "Volume": 0.5, "CanPlay": True}, ["Rate"]])
        # The same body, written by us
        values = ("org.mpris.MediaPlayer2.Player", {
            "Metadata": ("a{sv}", {"xesam:title": ("s", "Tést"), "xesam:artist": ("as", ["A", "B"]), "mpris:length": ("x", 5)}),
            "Volume": ("d", 0.5), "CanPlay": ("b", True)}, ["Rate"])
        self.assertTrue(raw.endswith(dbusproto.pack("sa{sv}as", values)))

        body = {"a": ("a{sv}", {}), "b": ("(yx)", (7, -1)), "c": ("ab", [True, False]), "d": ("d", 0.5), "e": ("as", ["é", ""])}
        reader = asyncio.StreamReader()
        reader.feed_data(dbusproto.encode(dbusproto.SIGNAL, 9, "a{sv}u", (body, 3), member="M"))
        msg = await dbusproto.read_message(reader)
        self.assertEqual((msg.kind, msg.serial, msg.fields["member"]), (dbusproto.SIGNAL, 9, "M"))
        self.assertEqual(msg.body, [{"a": {}, "b": (7, -1), "c": [True, False], "d": 0.5, "e": ["é", ""]}, 3])


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only")
class MusicTests(Base):
    async def test_follows_the_player(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        cover = tmp / "a cover.png"
        cover.write_bytes(b"\x89PNG\r\n\x1a\nx")
        bus = FakeBus()
        await bus.start(tmp / "a bus")
        self.servers.append(bus.server)
        env = mock.patch.dict(os.environ, {"DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp}/a%20bus,guid=12"})
        env.start()
        self.addCleanup(env.stop)
        bus.players["org.mpris.MediaPlayer2.spotify"] = {"owner": ":1.5", "status": "Playing", "title": "Song: A | B",
                                                         "artists": ["Band", "Guest"], "cover": cover.as_uri()}
        music = await self.enable("music")
        play = {"type": "music", "op": "play"}
        await wait_until(lambda: self.mgr.live_picture(play) is not None)
        self.assertEqual(self.mgr.live_picture(play), cover.read_bytes())
        self.assertIsNone(self.mgr.live_picture({"type": "music", "op": "next"}))
        self.assertEqual((self.mgr.live_text("song"), self.mgr.live_text("artist")), ("Song: A | B", "Band, Guest"))
        self.assertTrue(self.mgr.button_state(play))
        self.assertTrue((await self.mgr.execute({"type": "music", "op": "next"})).ok)
        self.assertEqual(bus.calls, [(":1.5", "Next")])
        self.assertEqual((await self.mgr.execute({"type": "music", "op": "previous"})).message, "spotify: no such song")

        # The volume, with a stand-in for the sound system's own tool
        tool = tmp / "wpctl"
        # get-volume answers muted while the file "muted" says 1
        tool.write_text(f'#!/bin/sh\necho "$@" >> "{tmp}/volume"\n[ "$1" = set-mute ] && echo "$3" > "{tmp}/muted"\n'
                        f'[ "$1" = get-volume ] && echo "Volume: 0.40$(grep -q 1 "{tmp}/muted" 2>/dev/null && echo " [MUTED]")"\ntrue\n')
        tool.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{tmp}:{os.environ['PATH']}"}):
            self.assertTrue((await self.mgr.execute({"type": "music", "op": "volume_down"})).ok)
            self.assertTrue((tmp / "volume").read_text().startswith("set-volume @DEFAULT_AUDIO_SINK@ 5%-\n"))
            mic = {"type": "music", "op": "mic_mute", "mode": "toggle"}
            self.assertEqual((await self.mgr.execute(mic)).message, "Microphone muted")
            self.assertTrue(self.mgr.button_state(mic))
            self.assertIn("set-mute @DEFAULT_AUDIO_SOURCE@ 1\n", (tmp / "volume").read_text())
            self.assertEqual((await self.mgr.execute(mic)).message, "Microphone on")
            self.assertFalse(self.mgr.button_state(mic))

        # The soundboard, with a stand-in player that keeps playing
        (tmp / "sounds").mkdir()
        (tmp / "sounds" / "horn.wav").write_bytes(b"x")
        (tmp / "secret.wav").write_bytes(b"x")
        music.settings["sounds"] = str(tmp / "sounds")
        player = tmp / "pw-play"
        player.write_text(f'#!/bin/sh\necho "$@" > "{tmp}/played"\nexec sleep 20\n')
        player.chmod(0o755)
        horn = {"type": "music", "op": "sound", "file": "horn.wav", "volume": 50}
        with mock.patch.dict(os.environ, {"PATH": f"{tmp}:{os.environ['PATH']}"}):
            self.assertEqual(await music.options(), {"sounds": ["horn.wav"], "apps": ["Running game"]})
            self.assertEqual((await self.mgr.execute(horn)).message, "Playing horn")
            self.assertFalse((await self.mgr.execute({**horn, "file": "../secret.wav"})).ok)
        self.assertEqual((tmp / "played").read_text(), f"--volume=0.50 {(tmp / 'sounds' / 'horn.wav').resolve()}\n")
        self.assertTrue(self.mgr.button_state(horn))
        await self.mgr.execute({"type": "music", "op": "sound_stop"})
        await wait_until(lambda: self.mgr.button_state(horn) is False)

        # Another player that's paused doesn't take over, one that plays does once Spotify is paused.
        bus.player("firefox.instance_1", status="Paused", title="Video", artists=[])
        bus.player("spotify", status="Paused", cover="")
        await wait_until(lambda: self.mgr.button_state(play) is False)
        self.assertEqual(self.mgr.live_text("song"), "Song: A | B")
        self.assertIsNone(self.mgr.live_picture(play))
        bus.player("firefox.instance_1", status="Playing")
        await wait_until(lambda: self.mgr.live_text("song") == "Video")
        bus.quit("firefox.instance_1")
        await wait_until(lambda: self.mgr.live_text("song") == "Song: A | B")
        bus.quit("spotify")
        await wait_until(lambda: self.mgr.live_text("song") == "–")
        self.assertFalse((await self.mgr.execute(play)).ok)
        self.assertTrue(music.connected)
        bus.writer.close()
        await wait_until(lambda: not music.connected)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only")
class PCTests(Base):
    async def test_over_dbus(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        calls: List[Any] = []
        conns: List[Any] = []
        level = [54.6]
        mouse, charger = "/org/freedesktop/UPower/devices/mouse_1", "/org/freedesktop/UPower/devices/line"

        async def on_client(reader, writer):
            try:
                await reader.readline()
                writer.write(b"OK 0123\r\n")
                await reader.readline()
                conns.append(writer)
                while True:
                    msg = await dbusproto.read_message(reader)
                    member, answer = msg.fields["member"], ("", ())
                    if member == "Hello":
                        answer = ("s", (":1.4",))
                    elif member == "Get" and msg.fields["destination"].startswith("org.freedesktop.UPower"):
                        writer.write(dbusproto.encode(dbusproto.ERROR, 1, "s", ("not provided",), reply_to=msg.serial, error="x.ServiceUnknown"))
                        continue
                    elif member == "Get":
                        answer = ("v", (("s", "balanced"),))
                    elif member == "EnumerateDevices":
                        answer = ("ao", ([mouse, charger],))
                    elif member == "GetAll":
                        answer = ("a{sv}", ({"Type": ("u", 5), "Model": ("s", "G Pro (X)"), "Percentage": ("d", level[0]), "State": ("u", 2)}
                                            if msg.fields["path"] == mouse else {"Type": ("u", 1)},))
                    elif member == "Inhibit":
                        answer = ("u", (7,))
                    if member not in {"Hello", "AddMatch", "Get", "EnumerateDevices", "GetAll"}:
                        calls.append((msg.fields["path"], member, msg.body))
                    writer.write(dbusproto.encode(dbusproto.REPLY, 1, answer[0], answer[1], reply_to=msg.serial))
            except (EOFError, ConnectionError):
                calls.append("closed")
            finally:
                writer.close()

        self.servers.append(await asyncio.start_unix_server(on_client, str(tmp / "bus")))
        address = f"unix:path={tmp}/bus"
        with mock.patch.dict(os.environ, {"DBUS_SESSION_BUS_ADDRESS": address, "DBUS_SYSTEM_BUS_ADDRESS": address}):
            pc = await self.enable("pc")
            await wait_until(lambda: pc.connected)
            fast = {"type": "pc", "op": "power", "profile": "performance"}
            self.assertFalse(self.mgr.button_state(fast))
            self.assertTrue((await self.mgr.execute(fast)).ok)
            self.assertTrue(self.mgr.button_state(fast))
            self.assertEqual(calls.pop(), ("/net/hadess/PowerProfiles", "Set", ["net.hadess.PowerProfiles", "ActiveProfile", "performance"]))
            conns[0].write(dbusproto.encode(dbusproto.SIGNAL, 2, "sa{sv}as", ("net.hadess.PowerProfiles", {"ActiveProfile": ("s", "balanced")}, []),
                                            path="/net/hadess/PowerProfiles", interface="i", member="PropertiesChanged"))
            await wait_until(lambda: self.mgr.button_state(fast) is False)  # changed in the desktop's own menu
            pad = {"type": "pc", "op": "battery", "device": "G Pro (X)"}
            self.assertEqual(await pc.options(), {"devices": ["G Pro (X)"]})
            self.assertEqual((self.mgr.live_text("battery:G_Pro_X"), self.mgr.button_state(pad)), ("55%", False))
            self.assertEqual((await self.mgr.execute(pad)).message, "G Pro (X): 55%")
            level[0] = 15.0
            conns[0].write(dbusproto.encode(dbusproto.SIGNAL, 3, "sa{sv}as", ("org.freedesktop.UPower.Device", {}, []),
                                            path=mouse, interface="i", member="PropertiesChanged"))
            await wait_until(lambda: self.mgr.button_state(pad) is True)
            self.assertIsNone(self.mgr.button_state({**pad, "device": "Headset"}))
            await self.mgr.execute({"type": "pc", "op": "lock"})
            await self.mgr.execute({"type": "pc", "op": "sleep"})
            self.assertEqual([c[1:] for c in calls], [("Lock", []), ("Suspend", [False])])
            awake = {"type": "pc", "op": "awake", "mode": "toggle"}
            self.assertTrue((await self.mgr.execute(awake)).ok)
            self.assertTrue(self.mgr.button_state(awake))
            self.assertTrue((await self.mgr.execute(awake)).ok)
            self.assertFalse(self.mgr.button_state(awake))
            await wait_until(lambda: calls[-1] == "closed")  # which ends it

            dnd = {"type": "pc", "op": "dnd", "mode": "toggle"}
            calls.clear()
            self.assertTrue((await self.mgr.execute(dnd)).ok)
            self.assertEqual(calls, [("/org/freedesktop/Notifications", "Inhibit", ["dummydeck", "Switched on in DummyDeck", {}])])
            self.assertTrue(self.mgr.button_state(dnd))
            self.assertTrue((await self.mgr.execute(dnd)).ok)
            self.assertFalse(self.mgr.button_state(dnd))
            await wait_until(lambda: calls[-1] == "closed")
            for wanted, start in ((False, True), (True, True)):  # by itself while live, if that's switched on
                pc.settings["dnd_live"], self.mgr.is_live = wanted, lambda: start
                pc._was_live = False
                await pc._follow_stream()
                self.assertEqual(self.mgr.button_state(dnd), wanted)
            self.mgr.is_live = lambda: False
            await pc._follow_stream()
            self.assertFalse(self.mgr.button_state(dnd))
            pc.state["load"] = {"cpu": 12, "cpu:temp": 71}
            self.assertEqual([self.mgr.live_text(t) for t in ("cpu", "cpu:temp", "gpu:temp", "battery:G_Pro_X")], ["12%", "71°", "–", "15%"])
            hot = {"type": "pc", "op": "heat", "part": "Processor", "limit": 70}
            self.assertEqual([self.mgr.button_state({**hot, **more}) for more in ({}, {"limit": 90}, {"part": "Graphics card"})], [True, False, None])
            self.assertEqual((await self.mgr.execute(hot)).message, "Processor: 71 °C")

    async def test_do_not_disturb_in_gnome_is_put_back(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        (tmp / "value").write_text("true\n")
        (tmp / "gsettings").write_text(f'#!/bin/sh\n[ "$1" = get ] && exec cat {tmp}/value\necho "$4" > {tmp}/value\n')
        (tmp / "gsettings").chmod(0o755)
        pc = self.mgr.instances["pc"]
        pc.state["dnd"] = False
        bus = mock.AsyncMock()
        bus.call.side_effect = dbusproto.DBusError("no such method")
        env = {"PATH": f"{tmp}:{os.environ['PATH']}", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}
        with mock.patch.dict(os.environ, env), mock.patch.object(dbusproto.Bus, "connect", mock.AsyncMock(return_value=bus)):
            self.assertTrue((await pc._do_not_disturb(True)).ok)
            self.assertEqual((tmp / "value").read_text(), "false\n")
            await pc.cleanup()
            self.assertEqual((tmp / "value").read_text(), "true\n")
            pc.state["dnd"] = False
            os.environ["XDG_CURRENT_DESKTOP"] = "sway"
            self.assertIn("KDE Plasma and GNOME", (await pc._do_not_disturb(True)).message)

    def test_sensors(self) -> None:
        tmp = Path(tempfile.mkdtemp())

        def put(path: str, value: Any) -> None:
            (tmp / path).parent.mkdir(parents=True, exist_ok=True)
            (tmp / path).write_text(f"{value}\n")

        put("class/hwmon/hwmon0/name", "nvme")
        put("class/hwmon/hwmon0/temp1_input", 40000)
        put("class/hwmon/hwmon1/name", "k10temp")
        put("class/hwmon/hwmon1/temp1_input", 71600)
        put("class/hwmon/hwmon1/temp1_label", "Tctl")
        for card, memory, load in ((0, 512, 1), (1, 16000, 93)):  # the one in the processor, and the real one
            put(f"class/drm/card{card}/device/mem_info_vram_total", memory)
            put(f"class/drm/card{card}/device/gpu_busy_percent", load)
            put(f"class/drm/card{card}/device/hwmon/hwmon9/name", "amdgpu")
            put(f"class/drm/card{card}/device/hwmon/hwmon9/temp1_input", 60000 + card * 1000)
        put("class/drm/card1-DP-1/status", "connected")
        put("meminfo", "MemTotal:  1000 kB\nMemFree: 1 kB\nMemAvailable: 250 kB")
        put("stat", "cpu 100 0 100 800 0 0 0 0 0 0\ncpu0 1 1 1 1")
        with mock.patch.multiple(sensors, SYS=tmp, PROC=tmp):
            s = sensors.Sensors()
            self.assertNotIn("cpu", s.read())  # needs two looks
            put("stat", "cpu 130 0 100 870 0 0 0 0 0 0")
            self.assertEqual(s.read(), {"cpu": 30, "cpu:temp": 72, "gpu": 93, "gpu:temp": 61, "ram": 75})


class MIDITests(Base):
    async def test_keys_and_knobs(self) -> None:
        self.assertEqual(midi.Parser().feed(b"\x01\x90\x24\x7f\xf8\x24\x00\xf0\x01\x02\xf7\xb1\x07\x40\xc0\x05"),
                         [(0x90, 0x24, 0x7F), (0x90, 0x24, 0), (0xB1, 7, 0x40), (0xC0, 5)])
        tmp = Path(tempfile.mkdtemp())
        os.mkfifo(tmp / "midiC2D0")
        cable = os.open(tmp / "midiC2D0", os.O_RDWR)
        (tmp / "card2").mkdir()
        (tmp / "card2" / "id").write_text("nanoKONTROL2\n")
        keys, knobs = [], []
        self.mgr.on_combo, self.mgr.on_knob = lambda *a: keys.append(a), lambda *a: knobs.append(a)
        with mock.patch.multiple(midi, SND=tmp, CARDS=tmp, LOOK_SECONDS=0.02):
            inst = await self.enable("midi")
            await wait_until(lambda: inst.status_message == "nanoKONTROL2")
            os.write(cable, b"\x90\x24\x7f\x80\x24\x00\xb0\x07\x01\x07\x40\x07\x7f")
            await wait_until(lambda: knobs)
            self.assertEqual((keys, knobs), ([("1/36", "midi", "key")], [("1/7", 100)]))
            self.assertEqual(inst.describe()["extra"]["last"], {"op": "knob", "combo": "1/7"})
            (tmp / "midiC2D0").unlink()
            os.close(cable)
            await wait_until(lambda: "No MIDI" in inst.status_message)


class LightTests(Base):
    async def test_key_light(self) -> None:
        light = {"on": 0, "brightness": 20, "temperature": 213}
        srv, url = http_fake({
            ("GET", "/elgato/accessory-info"): lambda h, b, q: (200, {"productName": "Elgato Key Light", "displayName": "Left"}),
            ("GET", "/elgato/lights"): lambda h, b, q: (200, {"numberOfLights": 1, "lights": [dict(light)]}),
            ("PUT", "/elgato/lights"): lambda h, b, q: (light.update(b["lights"][0]), (200, {"lights": [light]}))[1],
        })
        self.servers.append(srv)
        kl = await self.enable("keylight", addresses=url[7:] + ", 127.0.0.1:1")
        await wait_until(lambda: kl.connected)
        self.assertIn("No answer from 127.0.0.1:1", kl.status_message)
        self.assertEqual(await kl.options(), {"lights": ["Left"]})
        pad = {"type": "keylight", "op": "switch"}
        self.assertFalse(self.mgr.button_state(pad))
        self.assertEqual((await self.mgr.execute(pad)).message, "Light on")
        self.assertTrue(self.mgr.button_state(pad))
        self.assertEqual(light["on"], 1)
        self.assertTrue((await self.mgr.execute({"type": "keylight", "op": "set", "light": "left", "kelvin": 2900, "brightness": ""})).ok)
        self.assertEqual(light, {"on": 1, "brightness": 20, "temperature": 344})
        await self.mgr.execute({"type": "keylight", "op": "step", "percent": -50})
        self.assertEqual(light["brightness"], 3)
        self.assertFalse((await self.mgr.execute({**pad, "light": "Right"})).ok)
        self.assertIsNone(self.mgr.button_state({**pad, "light": "Right"}))

    async def test_wled(self) -> None:
        state: Dict[str, Any] = {"on": True, "bri": 128, "ps": -1}
        posts = []

        def post(h, body, q):
            posts.append(body)
            state.update({k: v for k, v in body.items() if k != "seg"})
            return 200, {"success": True}

        srv, url = http_fake({
            ("GET", "/json/si"): lambda h, b, q: (200, {"state": state, "info": {"name": "Desk", "fs": {"pmt": 5}}}),
            ("GET", "/presets.json"): lambda h, b, q: (200, {"0": {}, "1": {"n": "Raid", "on": True}, "4": {"n": "Calm"}}),
            ("POST", "/json/state"): post,
        })
        self.servers.append(srv)
        wled = await self.enable("wled", addresses=url + "/")
        await wait_until(lambda: wled.connected)
        self.assertEqual(await wled.options(), {"lights": ["Desk"], "presets": ["Calm", "Raid"]})
        calm = {"type": "wled", "op": "preset", "preset": "Calm"}
        self.assertFalse(self.mgr.button_state(calm))
        self.assertTrue((await self.mgr.execute(calm)).ok)
        self.assertEqual(posts.pop(), {"ps": 4})
        self.assertTrue(self.mgr.button_state(calm))
        self.assertFalse((await self.mgr.execute({**calm, "preset": "Gone"})).ok)
        self.assertTrue((await self.mgr.execute({"type": "wled", "op": "set", "color": "#ff8000", "brightness": 100})).ok)
        self.assertEqual(posts.pop(), {"on": True, "bri": 255, "seg": {"col": [[255, 128, 0]], "fx": 0}})
        self.assertFalse((await self.mgr.execute({"type": "wled", "op": "set", "color": "red"})).ok)

    async def test_finding_lights(self) -> None:
        from integrations.lights import find_devices

        class Light(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.transport = transport

            def datagram_received(self, data, addr):
                if b"\x05_wled\x04_tcp\x05local\0" in data:
                    self.transport.sendto(data[:2] + b"\x84\0" + data[4:], addr)

        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(Light, ("127.0.0.1", 0))
        self.addCleanup(transport.close)
        target = transport.get_extra_info("sockname")
        self.assertEqual(await find_devices("_wled._tcp", 0.2, target), ["127.0.0.1"])
        self.assertEqual(await find_devices("_elg._tcp", 0.2, target), [])


    async def test_nanoleaf(self) -> None:
        state = {"on": {"value": False}}
        effects = {"select": "Calm", "effectsList": ["Calm", "Raid"]}
        presses, puts = [403, 200], []

        def put(h, body, q):
            puts.append(body)
            (effects if "select" in body else state).update(body)
            return 204, None

        srv, url = http_fake({
            ("POST", "/api/v1/new"): lambda h, b, q: (code := presses.pop(0), {"auth_token": "k1"} if code == 200 else None),
            ("GET", "/api/v1/k1/"): lambda h, b, q: (200, {"name": "Wall", "state": state, "effects": effects}),
            ("PUT", "/api/v1/k1/state"): put, ("PUT", "/api/v1/k1/effects"): put,
        })
        self.servers.append(srv)
        nl = await self.enable("nanoleaf", addresses=url[7:])
        await wait_until(lambda: "Sign in" in nl.status_message)
        await nl.login()
        self.assertEqual(nl.status, "waiting")
        await wait_until(lambda: nl.connected)
        self.assertEqual(self.saved["nanoleaf"]["tokens"], {url[7:]: "k1"})
        self.assertNotIn("k1", json.dumps(nl.describe()))
        self.assertEqual(await nl.options(), {"lights": ["Wall"], "effects": ["Calm", "Raid"]})
        self.assertTrue((await self.mgr.execute({"type": "nanoleaf", "op": "set", "color": "#0000ff", "brightness": 40})).ok)
        self.assertEqual(puts.pop(), {"hue": {"value": 240}, "sat": {"value": 100}, "brightness": {"value": 40}, "on": {"value": True}})
        raid = {"type": "nanoleaf", "op": "effect", "effect": "Raid"}
        self.assertFalse(self.mgr.button_state(raid))
        self.assertTrue((await self.mgr.execute(raid)).ok)
        self.assertTrue(self.mgr.button_state(raid))
        self.assertFalse((await self.mgr.execute({**raid, "effect": "Gone"})).ok)

    async def udp_light(self, answer):
        class Light(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.transport = transport

            def datagram_received(self, data, addr):
                for reply in answer(data):
                    self.transport.sendto(reply, (addr[0], addr[1]))

        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(Light, ("127.0.0.1", 0))
        self.addCleanup(transport.close)
        return transport.get_extra_info("sockname")

    async def test_govee(self) -> None:
        light = {"onOff": 0, "brightness": 50, "color": {"r": 1, "g": 2, "b": 3}, "colorTemInKelvin": 0}

        def answer(data):
            msg = json.loads(data)["msg"]
            cmd, body = msg["cmd"], msg["data"]
            if cmd == "scan":
                return [b"junk", json.dumps({"msg": {"cmd": "scan", "data": {"ip": "127.0.0.1", "device": "AA:BB:1F:80", "sku": "H6076"}}}).encode()]
            if cmd == "devStatus":
                return [json.dumps({"msg": {"cmd": cmd, "data": light}}).encode()]
            light.update({"turn": {"onOff": body.get("value")}, "brightness": {"brightness": body.get("value")}, "colorwc": {"color": body.get("color")}}[cmd])
            return []

        where = await self.udp_light(answer)
        govee = self.mgr.instances["govee"]
        govee.listen_port, govee.scan_target, govee.control_port = 0, where, where[1]
        await self.enable("govee")
        await wait_until(lambda: govee.connected)
        self.assertEqual(await govee.options(), {"lights": ["H6076 1F80"]})
        pad = {"type": "govee", "op": "switch"}
        self.assertFalse(self.mgr.button_state(pad))
        self.assertTrue((await self.mgr.execute(pad)).ok)
        self.assertTrue(self.mgr.button_state(pad))
        self.assertTrue((await self.mgr.execute({"type": "govee", "op": "set", "color": "ff8000", "brightness": 100})).ok)
        self.assertEqual((light["color"], light["brightness"]), ({"r": 255, "g": 128, "b": 0}, 100))
        self.assertFalse((await self.mgr.execute({"type": "govee", "op": "set", "color": "red"})).ok)

    async def test_lifx(self) -> None:
        light = {"color": (100, 200, 30000, 3500), "power": 0}

        def answer(data):
            size, flags, source = struct.unpack_from("<HHI", data)
            self.assertEqual((size, flags & 0xFFF, len(data[36:]) + 36), (len(data), 1024, size))
            kind, body = struct.unpack_from("<H", data, 32)[0], data[36:]

            def reply(kind, body):
                return struct.pack("<HHI24xH2x", 36 + len(body), 0x1400, source, kind) + body

            if kind == 2:
                return [reply(3, struct.pack("<BI", 1, 56700))]
            if kind == 101:
                return [reply(107, struct.pack("<HHHHhH32sQ", *light["color"], 0, light["power"], b"Lamp", 0))]
            if kind == 102:
                light["color"] = struct.unpack("<xHHHHI", body)[:4]
            elif kind == 117:
                light["power"] = struct.unpack("<HI", body)[0]
            return []

        where = await self.udp_light(answer)
        lifx = self.mgr.instances["lifx"]
        lifx.port, lifx.scan_address = where[1], "127.0.0.1"
        await self.enable("lifx")
        await wait_until(lambda: lifx.connected)
        self.assertEqual(await lifx.options(), {"lights": ["Lamp"]})
        self.assertTrue((await self.mgr.execute({"type": "lifx", "op": "switch", "light": "lamp"})).ok)
        self.assertTrue(self.mgr.button_state({"type": "lifx", "op": "switch"}))
        await self.mgr.execute({"type": "lifx", "op": "set", "brightness": 100})
        self.assertEqual(light["color"], (100, 200, 65535, 3500))  # keeps its color
        await self.mgr.execute({"type": "lifx", "op": "set", "color": "#00ff00"})
        self.assertEqual(light["color"], (21845, 65535, 65535, 3500))


class SteamTests(Base):
    async def test_library_and_running_games(self) -> None:
        from integrations import steam as steam_mod

        with tempfile.TemporaryDirectory() as tmp:
            home, proc, extra = Path(tmp) / "home", Path(tmp) / "proc", Path(tmp) / "Games 2"
            apps = home / ".local/share/Steam/steamapps"
            for folder in (apps, extra / "steamapps", proc / "1", Path(tmp) / "bin"):
                folder.mkdir(parents=True)
            (apps / "libraryfolders.vdf").write_text(f'"libraryfolders" {{ "0" {{ "path" "{apps.parent}" }} "1" {{ "path" "{extra}" }} }}')
            manifest = '"AppState"\n{{\n\t"appid"\t\t"{}"\n\t"name"\t\t"{}"\n}}'
            (apps / "appmanifest_620.acf").write_text(manifest.format(620, "Portal 2"))
            (apps / "appmanifest_1.acf").write_text(manifest.format(1, "Proton 9.0"))
            (extra / "steamapps/appmanifest_7.acf").write_text(manifest.format(7, 'The \\"Best\\" Game'))
            (proc / "1/cmdline").write_bytes(b"/sbin/init\0")
            started = Path(tmp) / "started"
            (Path(tmp) / "bin/steam").write_text(f'#!/bin/sh\necho "$1" > "{started}"\n')
            (Path(tmp) / "bin/steam").chmod(0o755)
            seen: List[Any] = []
            self.mgr.on_game = lambda key, on: seen.append((key, on))

            def run(pid, app):
                (proc / pid).mkdir()
                (proc / pid / "cmdline").write_bytes(f"/x/ubuntu12_32/reaper\0SteamLaunch\0AppId={app}\0--\0/x/game\0".encode())

            with mock.patch.dict(os.environ, {"HOME": str(home), "PATH": f"{tmp}/bin:{os.environ['PATH']}"}), \
                    mock.patch.object(steam_mod, "PROC", proc), mock.patch.object(steam_mod, "POLL_SECONDS", 0.05):
                steam = await self.enable("steam")
                await wait_until(lambda: steam.connected)
                self.assertEqual(await steam.options(), {"games": ["Portal 2", 'The "Best" Game']})
                pad = {"type": "steam", "op": "launch", "game": "portal 2"}
                self.assertFalse(self.mgr.button_state(pad))
                self.assertTrue((await self.mgr.execute(pad)).ok)
                await wait_until(lambda: started.exists() and started.read_text() == "steam://rungameid/620\n")
                run("50", 620)
                run("60", 3000000000)  # DummyLauncher's, added to Steam as a shortcut
                await wait_until(lambda: seen == [("steam:620", True)])
                self.assertTrue(self.mgr.button_state(pad))
                self.assertEqual((self.mgr.running_game(), self.mgr.live_text("game")), ("Portal 2", "Portal 2"))
                self.assertFalse((await self.mgr.execute(pad)).ok)
                (proc / "50/cmdline").unlink()
                await wait_until(lambda: seen[-1] == ("steam:620", False))
                self.assertIsNone(self.mgr.running_game())
                self.assertFalse((await self.mgr.execute({**pad, "game": "Nope"})).ok)


class AppVolumeTests(Base):
    async def test_apps_with_either_tool(self) -> None:
        from integrations import music as music_mod

        streams = [
            {"index": 5, "mute": False, "volume": {"front-left": {"value_percent": "50%"}, "front-right": {"value_percent": "40%"}},
             "properties": {"application.name": "WEBRTC VoiceEngine", "application.process.binary": "Discord"}},
            {"index": 9, "mute": True, "volume": {"mono": {"value_percent": "95%"}}, "properties": {"application.name": "game.exe", "application.process.id": "77"}},
        ]
        nodes = [{"id": 31, "info": {"props": {"media.class": "Stream/Output/Audio", "application.name": "Firefox"},
                                     "params": {"Props": [{"mute": False, "channelVolumes": [0.125, 0.125]}]}}},
                 {"id": 32, "info": {"props": {"media.class": "Audio/Sink"}}}, {"id": 33}]
        ran = []
        tools = {"pactl", "wpctl", "pw-dump"}

        async def tool(name, args):
            if name == "pactl" and args[0] == "-f":
                return json.dumps(streams)
            if name == "pw-dump":
                return json.dumps(nodes)
            ran.append((name, *args))
            return ""

        music = self.mgr.instances["music"]
        music.enabled, music.status = True, "connected"
        with mock.patch.object(music_mod, "sound_tool", tool), mock.patch.object(music_mod.shutil, "which", lambda t: t if t in tools else None), \
                mock.patch.object(music_mod, "is_game", lambda pid: pid == "77"):
            up = {"type": "music", "op": "app_volume", "app": "discord", "percent": 10}
            self.assertEqual((await self.mgr.execute(up)).message, "Discord: 60%")
            self.assertEqual(ran.pop(), ("pactl", "set-sink-input-volume", "5", "60%"))
            game = {"type": "music", "op": "app_volume", "app": "Running game", "percent": 20}
            await self.mgr.execute(game)
            self.assertEqual(ran.pop(), ("pactl", "set-sink-input-volume", "9", "100%"))
            mute = {"type": "music", "op": "app_mute", "app": "Running game"}
            self.assertTrue(self.mgr.button_state(mute))
            await self.mgr.execute(mute)
            self.assertEqual(ran.pop(), ("pactl", "set-sink-input-mute", "9", "0"))
            self.assertEqual((await music.options())["apps"], ["Running game", "Discord", "game.exe"])
            self.assertFalse((await self.mgr.execute({**up, "app": "Spotify"})).ok)
            tools.discard("pactl")
            self.assertTrue((await self.mgr.execute({"type": "music", "op": "app_set", "app": "Firefox", "percent": 0})).ok)
            self.assertEqual(ran.pop(), ("wpctl", "set-volume", "31", "0.00"))
            self.assertEqual(music.apps[0]["percent"], 50)


class DummyLauncherTests(Base):
    async def test_launch_from_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "dummylauncher"
            home.mkdir()
            old = os.environ.get("XDG_CONFIG_HOME")
            os.environ["XDG_CONFIG_HOME"] = tmp
            try:
                dl = await self.enable("dummylauncher")
                await wait_until(lambda: dl.status == "error")
                self.assertIn("Open DummyLauncher once", dl.status_message)

                script = home / "cli.py"
                script.write_text(
                    "import sys, time, pathlib\n"
                    "assert sys.argv[1] == 'launch'\n"
                    "if sys.argv[2] == 'gog:bad': sys.exit('Proton not found')\n"
                    "stop = pathlib.Path(__file__).with_name('stop')\n"
                    "while not stop.exists(): time.sleep(0.05)\n"
                )
                (home / "cli.json").write_text(json.dumps({"command": [sys.executable, str(script)]}))
                (home / "library.json").write_text(json.dumps({
                    "egs:portal": {"title": "Portal"}, "gog:portal": {"title": "Portal"}, "gog:bad": {"title": "Broken"}}))
                dl = await self.enable("dummylauncher")
                await wait_until(lambda: dl.connected)
                self.assertEqual((await dl.options())["games"], ["Broken", "Portal (egs:portal)", "Portal (gog:portal)"])
                pad = {"type": "dummylauncher", "op": "launch", "game": "Portal (gog:portal)"}
                self.assertFalse(self.mgr.button_state(pad))
                res = await self.mgr.execute(pad)
                self.assertTrue(res.ok, res.message)
                self.assertTrue(self.mgr.button_state(pad))
                self.assertIn("already running", (await self.mgr.execute(pad)).message)
                res = await self.mgr.execute(dict(pad, game="broken"))
                self.assertFalse(res.ok)
                self.assertIn("Proton not found", res.message)
                self.assertFalse((await self.mgr.execute(dict(pad, game="Nope"))).ok)
                (home / "stop").touch()
                await wait_until(lambda: not self.mgr.button_state(pad))

                # a game DummyLauncher started itself, and one whose launcher was killed
                events = []
                self.mgr.on_game = lambda key, started: events.append((key, started))
                (home / "running").mkdir()
                mark = home / "running" / "1.json"
                (home / "running" / "2.json").write_text(json.dumps({"key": "gog:bad", "pid": os.getpid(), "started": 1}))
                mark.write_text(json.dumps({"key": "gog:portal", "pid": os.getpid(), "started": process_start(os.getpid())}))
                await wait_until(lambda: events, timeout=8)
                self.assertTrue(self.mgr.button_state(pad))
                self.assertIn("already running", (await self.mgr.execute(pad)).message)
                mark.unlink()
                await wait_until(lambda: len(events) > 1, timeout=8)
                self.assertEqual(events, [("gog:portal", True), ("gog:portal", False)])
            finally:
                if old is None:
                    del os.environ["XDG_CONFIG_HOME"]
                else:
                    os.environ["XDG_CONFIG_HOME"] = old


class TwitchTests(Base):
    async def test_device_login_and_actions(self) -> None:
        polls = {"n": 0}
        seen: Dict[str, Any] = {}
        chat = {"emote_mode": False}

        def device(h, body, q):
            seen["scopes"] = body["scopes"]
            return 200, {"device_code": "dev1", "user_code": "ABCD-EFGH", "verification_uri": "https://www.twitch.tv/activate?x",
                         "interval": 0, "expires_in": 60}

        def token(h, body, q):
            if body.get("grant_type") == "refresh_token":
                return 200, {"access_token": "acc2", "refresh_token": "ref2"}
            polls["n"] += 1
            if polls["n"] < 2:
                return 400, {"status": 400, "message": "authorization_pending"}
            return 200, {"access_token": "acc1", "refresh_token": "ref1"}

        def validate(h, body, q):
            if h.headers.get("Authorization") == "OAuth acc1":
                return 401, {"message": "invalid access token"}  # forces one refresh
            return 200, {"user_id": "42", "login": "crashdummy", "expires_in": 9000, "scopes": seen["scopes"].split()}

        def auth_ok(h):
            return h.headers.get("Authorization") == "Bearer acc2" and h.headers.get("Client-Id") == "cid"

        def streams(h, body, q):
            return 200, {"data": [{"id": "s1", "viewer_count": 12, "started_at": "2026-01-01T10:00:00Z"}] if auth_ok(h) else []}

        def chat_get(h, body, q):
            return 200, {"data": [dict(chat)]}

        def chat_patch(h, body, q):
            chat.update(body)
            return 200, {"data": [dict(chat)]}

        def clips(h, body, q):
            seen["clip_for"] = q.get("broadcaster_id")
            return 202, {"data": [{"id": "Clip1", "edit_url": "x"}]}

        def users(h, body, q):
            return 200, {"data": [{"id": "77", "login": q["login"]}]} if q["login"] == "friend" else {"data": []}

        def raids(h, body, q):
            seen["raid"] = q
            return 200, {"data": [{}]}

        def chat_msg(h, body, q):
            seen["chat"] = body
            return 200, {"data": [{"is_sent": True}]}

        def games(h, body, q):
            return 200, {"data": [{"id": "g1", "name": "Portal 2"}] if q["name"] == "Portal 2" else []}

        def search(h, body, q):
            return 200, {"data": [{"id": "g9", "name": "Hades II"}, {"id": "g2", "name": "Hades"}]}

        def channels(h, body, q):
            seen["category"] = body["game_id"]
            return 200, None

        votes = []

        def vote(h, body, q):
            votes.append(body)
            return 200, {"data": [body]}

        def shield(h, body, q):
            seen["shield"] = body["is_active"] if body else seen.get("shield", False)
            return 200, {"data": [{"is_active": seen["shield"]}]}

        srv, url = http_fake({
            ("POST", "/helix/polls"): vote, ("PATCH", "/helix/polls"): vote, ("POST", "/helix/predictions"): vote, ("PATCH", "/helix/predictions"): vote,
            ("GET", "/helix/polls"): lambda h, b, q: (200, {"data": [{"id": "old", "status": "COMPLETED"}]}),
            ("GET", "/helix/predictions"): lambda h, b, q: (200, {"data": [{"id": "p1", "status": "LOCKED", "outcomes": [
                {"id": "o1", "title": "Win"}, {"id": "o2", "title": "Lose"}]}]}),
            ("GET", "/helix/moderation/shield_mode"): shield, ("PUT", "/helix/moderation/shield_mode"): shield,
            ("POST", "/helix/chat/announcements"): lambda h, b, q: (votes.append((q, b)), (204, None))[1],
            ("GET", "/helix/games"): games, ("GET", "/helix/search/categories"): search, ("PATCH", "/helix/channels"): channels,
            ("POST", "/oauth2/device"): device, ("POST", "/oauth2/token"): token, ("GET", "/oauth2/validate"): validate,
            ("GET", "/helix/streams"): streams, ("GET", "/helix/chat/settings"): chat_get,
            ("PATCH", "/helix/chat/settings"): chat_patch, ("POST", "/helix/clips"): clips,
            ("GET", "/helix/users"): users, ("POST", "/helix/raids"): raids, ("POST", "/helix/chat/messages"): chat_msg,
        })
        self.servers.append(srv)
        tw = self.mgr.instances["twitch"]
        tw.AUTH_URL, tw.API_URL = url + "/oauth2", url + "/helix"
        tw.DEVICE_URL, tw.TOKEN_URL = url + "/oauth2/device", url + "/oauth2/token"

        await self.enable("twitch", client_id="cid")
        await wait_until(lambda: tw.status == "needs setup")
        info = await tw.login()
        self.assertEqual(info["user_code"], "ABCD-EFGH")
        self.assertIn("clips:edit", seen["scopes"])
        await wait_until(lambda: tw.connected, timeout=8)
        self.assertEqual(tw.settings["access_token"], "acc2")  # refreshed after validate said 401
        self.assertIn("crashdummy", tw.status_message)

        live = {"type": "twitch", "op": "live"}
        await wait_until(lambda: self.mgr.button_state(live))  # known a moment after connecting
        self.assertTrue((await self.mgr.execute({"type": "twitch", "op": "clip"})).ok)
        self.assertEqual(seen["clip_for"], "42")
        self.assertTrue((await self.mgr.execute({"type": "twitch", "op": "raid", "channel": "@Friend"})).ok)
        self.assertEqual(seen["raid"], {"from_broadcaster_id": "42", "to_broadcaster_id": "77"})

        async def do(**action):
            return await self.mgr.execute({"type": "twitch", **action})

        self.assertTrue((await do(op="poll", title="Next game?", choices="Hades / Portal 2 /")).ok)
        self.assertEqual(votes.pop(), {"broadcaster_id": "42", "title": "Next game?", "choices": [{"title": "Hades"}, {"title": "Portal 2"}], "duration": 60})
        self.assertFalse((await do(op="poll", title="Next game?", choices="Hades")).ok)
        self.assertIn("no poll is running", (await do(op="poll_end")).message)
        self.assertTrue((await do(op="prediction", title="Boss?", seconds=5)).ok)
        self.assertEqual(votes.pop(), {"broadcaster_id": "42", "title": "Boss?", "outcomes": [{"title": "Win"}, {"title": "Lose"}], "prediction_window": 30})
        self.assertEqual((await do(op="prediction_end", result="outcome 2")).message, "Prediction result: Lose")
        self.assertEqual(votes.pop(), {"broadcaster_id": "42", "id": "p1", "status": "RESOLVED", "winning_outcome_id": "o2"})
        self.assertTrue((await do(op="announce", message="Hi", color="blue")).ok)
        self.assertEqual(votes.pop(), ({"broadcaster_id": "42", "moderator_id": "42"}, {"message": "Hi", "color": "blue"}))
        self.assertFalse(self.mgr.button_state({"type": "twitch", "op": "shield"}))
        self.assertTrue((await do(op="shield")).ok)
        self.assertTrue(seen["shield"] and self.mgr.button_state({"type": "twitch", "op": "shield"}))
        self.assertEqual(self.mgr.live_text("viewers"), "12")
        self.assertRegex(self.mgr.live_text("uptime"), r"^\d+:\d\d$")
        scopes, tw.scopes = tw.scopes, ["clips:edit"]  # signed in with an earlier version
        self.assertIn("press Sign out, then Sign in", (await do(op="poll", title="x")).message)
        tw.scopes = scopes

        missing = await self.mgr.execute({"type": "twitch", "op": "raid", "channel": "nobody"})
        self.assertFalse(missing.ok)
        self.assertIn("no Twitch channel", missing.message)
        await self.mgr.execute({"type": "twitch", "op": "chat", "message": "hello chat"})
        self.assertEqual(seen["chat"], {"broadcaster_id": "42", "sender_id": "42", "message": "hello chat"})

        self.assertEqual(self.mgr.live_text("viewers"), "12")
        launcher = self.mgr.instances["dummylauncher"]
        category = {"type": "twitch", "op": "category_game", "fallback": ""}
        self.assertIn("unchanged", (await self.mgr.execute(category)).message)
        for title, want in (("Portal 2™", "g1"), ("Hades - Deluxe Edition", "g2")):
            launcher.state = {"games": {"k": title}, "running": ["k"]}
            res = await self.mgr.execute(category)
            self.assertTrue(res.ok, res.message)
            self.assertEqual(seen["category"], want)
        launcher.state = {"games": {"k": "Unheard Of"}, "running": ["k"]}
        self.assertFalse((await self.mgr.execute(category)).ok)

        emote = {"type": "twitch", "op": "chat_mode", "chat_mode": "emote_mode", "mode": "toggle"}
        self.assertFalse(self.mgr.button_state(emote))
        self.assertTrue((await self.mgr.execute(emote)).ok)
        self.assertTrue(chat["emote_mode"])
        self.assertTrue(self.mgr.button_state(emote))


class TwitchAdTests(Base):
    async def test_countdown_and_delay(self) -> None:
        tw = self.mgr.instances["twitch"]
        tw.enabled, tw.status, tw.user_id = True, "connected", "42"
        now = time.time()
        schedule = {"next_ad_at": int(now + 90), "last_ad_at": "", "duration": 60}
        calls = []

        async def api(method, path, query=None, body=None):
            calls.append((method, path))
            if path == "/streams":
                return {"data": [{"viewer_count": 3, "started_at": "2026-01-01T00:00:00Z"}]}
            if path == "/channels/ads":
                return {"data": [schedule]}
            if path == "/channels/ads/schedule/snooze":
                return {"data": [{"snooze_count": 2, "next_ad_at": datetime.fromtimestamp(now + 1500, timezone.utc).isoformat().replace("+00:00", "Z")}]}
            return {"data": []}

        snooze = {"type": "twitch", "op": "ad_snooze"}
        with mock.patch.object(tw, "api", api):
            await tw._poll()
            self.assertNotIn(("GET", "/channels/ads"), calls)  # an earlier sign-in
            self.assertIn("Sign out", (await self.mgr.execute(snooze)).message)
            tw.scopes = ["channel:read:ads", "channel:manage:ads"]
            await tw._poll()
            self.assertRegex(self.mgr.live_text("ad"), r"^1:(30|29|28)$")
            self.assertFalse(self.mgr.button_state(snooze))
            self.assertIn("2 delays left", (await self.mgr.execute(snooze)).message)
            self.assertRegex(self.mgr.live_text("ad"), r"^2[45] min$")
            await self.mgr.execute({"type": "twitch", "op": "ad", "length": "30"})
            await tw._poll()  # Twitch still answers without the new one
            self.assertRegex(self.mgr.live_text("ad"), r"^Ad 0:(30|29)$")
            self.assertTrue(self.mgr.button_state(snooze))


class HeartRateTests(Base):
    async def _obs(self) -> List[str]:
        shown: List[str] = []
        obs = self.mgr.instances["obs"]
        obs.status = "connected"

        async def execute(action):
            self.assertEqual((action["op"], action["input"]), ("text", "Heart"))
            shown.append(action["text"])
            return ActionResult(True, "")

        obs.execute = execute
        return shown

    async def test_pulsoid(self) -> None:
        shown = await self._obs()
        polls = []

        def token(h, body, q):
            polls.append(body)
            if len(polls) < 2:
                return 400, {"error": "authorization_pending"}
            return 200, {"access_token": "tok", "expires_in": 99999, "token_type": "bearer"}

        def check(h, body, q):
            return (200, {"scopes": ["data:heart_rate:read"]}) if h.headers["Authorization"] == "Bearer tok" else (401, {"error_message": "no"})

        srv, url = http_fake({
            ("POST", "/device"): lambda h, b, q: (200, {"device_code": "d", "user_code": "AB-12", "verification_uri": "https://pulsoid.net/x", "interval": 0}),
            ("POST", "/token"): token, ("GET", "/check"): check})
        self.servers.append(srv)
        send: "asyncio.Queue[Any]" = asyncio.Queue()

        async def handler(conn, target):
            while True:
                await conn.send_json(await send.get())

        server, port = await ws_server(handler)
        self.servers.append(server)
        p = self.mgr.instances["pulsoid"]
        p.DEVICE_URL, p.TOKEN_URL, p.CHECK_URL, p.DATA_URL = url + "/device", url + "/token", url + "/check", f"ws://127.0.0.1:{port}/"
        await self.enable("pulsoid", client_id="cid", high=100, obs_source="Heart")
        await wait_until(lambda: p.status == "needs setup")
        self.assertEqual((await p.login())["user_code"], "AB-12")
        await wait_until(lambda: p.connected)
        self.assertEqual(p.describe()["extra"]["signed_in_as"], "Pulsoid")
        light = {"type": "pulsoid", "op": "rate"}
        self.assertEqual(self.mgr.live_text("heart"), "–")
        for rate, high in ((80, False), (100, True), (96, True), (94, False)):
            await send.put({"measured_at": 1, "data": {"heart_rate": rate}})
            await wait_until(lambda: self.mgr.live_text("heart") == str(rate))
            self.assertEqual(self.mgr.button_state(light), high, rate)
        await wait_until(lambda: len(shown) == 4)
        self.assertEqual(shown[0], "♥ 80")
        with mock.patch("integrations.heartrate.QUIET_SECONDS", 0):
            await wait_until(lambda: self.mgr.live_text("heart") == "–")
        await p.logout()
        self.assertEqual(shown[-1], "")
        # A pasted token that stopped working isn't renewed
        await self.enable("pulsoid", token="bad")
        await wait_until(lambda: p.status == "error")
        self.assertIn("Paste a new one", p.status_message)

    async def test_hyperate(self) -> None:
        got = []

        async def handler(conn, target):
            got.append(target)
            join = await conn.recv_json()
            got.append(join)
            if join["topic"] != "hr:ab12":
                await conn.send_json({"event": "phx_reply", "payload": {"status": "error", "response": {"reason": "unknown"}}, "ref": 0, "topic": join["topic"]})
            else:
                await conn.send_json({"event": "phx_reply", "payload": {"status": "ok", "response": {}}, "ref": 0, "topic": "hr:ab12"})
                await conn.send_json({"event": "hr_update", "payload": {"hr": 79}, "ref": None, "topic": "hr:ab12"})
            while True:
                got.append(await conn.recv_json())

        server, port = await ws_server(handler)
        self.servers.append(server)
        h = self.mgr.instances["hyperate"]
        h.DATA_URL, h.KEEP_ALIVE = f"ws://127.0.0.1:{port}/socket/websocket", 0.05
        await self.enable("hyperate", device_id="https://app.hyperate.io/ab12?x=1", api_key="k&y")
        await wait_until(lambda: self.mgr.live_text("heart") == "79")
        await wait_until(lambda: len(got) >= 3)
        self.assertEqual(got[0], "/socket/websocket?token=k%26y")
        self.assertEqual(got[1], {"topic": "hr:ab12", "event": "phx_join", "payload": {}, "ref": 0})
        self.assertEqual(got[2], {"topic": "phoenix", "event": "heartbeat", "payload": {}, "ref": 0})
        await self.enable("hyperate", device_id="nope")
        await wait_until(lambda: h.status == "error")
        self.assertIn("unknown", h.status_message)


@unittest.skipUnless(shutil.which("openssl"), "needs openssl to make a certificate")
class HueTests(Base):
    async def test_pair_and_control(self) -> None:
        bridge = await asyncio.to_thread(FakeBridge)
        self.servers.append(bridge.server)
        hue = await self.enable("hue", address=f"https://{bridge.address}/")
        await wait_until(lambda: hue.status == "needs setup")
        await hue.login()
        self.assertIn("button", hue.status_message)
        await asyncio.sleep(0.2)
        self.assertFalse(hue.connected)
        bridge.pressed = True
        await wait_until(lambda: hue.connected, timeout=8)
        self.assertNotIn("secret-key", json.dumps(hue.describe()))

        async def do(**action):
            return await self.mgr.execute({"type": "hue", **action})

        options = await hue.options()
        self.assertEqual(set(options["lights"]), {"All lights", "Office", "Desk", "Shelf"})
        self.assertEqual(options["scenes"], ["Office: Relax"])
        office, shelf = {"type": "hue", "op": "switch", "light": "office"}, {"type": "hue", "op": "switch", "light": "Shelf"}
        self.assertTrue(self.mgr.button_state(office))
        self.assertTrue((await self.mgr.execute(office)).ok)
        self.assertEqual(bridge.changes.pop(), ("grouped_light", "g1", {"on": {"on": False}}))
        await wait_until(lambda: self.mgr.button_state(office) is False)  # the bridge says so itself
        self.assertFalse(self.mgr.button_state(shelf))
        await wait_until(lambda: bridge.streams)
        bridge.send({"type": "update", "data": [{"id": "l2", "type": "light", "on": {"on": True}}]})
        await wait_until(lambda: self.mgr.button_state(shelf))
        self.assertTrue((await do(op="set", light="", color="#ff0000", brightness=50)).ok)
        self.assertEqual(bridge.changes.pop(), ("grouped_light", "g0", {"on": {"on": True}, "dimming": {"brightness": 50}, "color": {"xy": {"x": 0.6401, "y": 0.33}}}))
        self.assertTrue((await do(op="set", light="Desk", kelvin=2700)).ok)
        self.assertEqual(bridge.changes.pop()[2], {"on": {"on": True}, "color_temperature": {"mirek": 370}})
        self.assertTrue((await do(op="flash", light="Office", color="#ff0000", seconds=2)).ok)
        self.assertEqual(bridge.changes.pop()[2], {"signaling": {"signal": "on_off_color", "duration": 2000, "colors": [{"xy": {"x": 0.6401, "y": 0.33}}]}})
        bridge.old = True
        self.assertTrue((await do(op="flash")).ok)
        self.assertEqual(bridge.changes.pop()[2], {"alert": {"action": "breathe"}})
        self.assertTrue((await do(op="step", percent=-20)).ok)
        self.assertEqual(bridge.changes.pop()[2], {"dimming_delta": {"action": "down", "brightness_delta": 20}})
        scene = {"type": "hue", "op": "scene", "scene": "Office: Relax"}
        self.assertFalse(self.mgr.button_state(scene))
        self.assertTrue((await self.mgr.execute(scene)).ok)
        await wait_until(lambda: self.mgr.button_state(scene))
        self.assertFalse((await do(op="switch", light="Attic")).ok)
        self.assertFalse((await do(op="set", color="red")).ok)

        # Another device at that address gets no key
        other = await asyncio.to_thread(FakeBridge)
        self.servers.append(other.server)
        await self.enable("hue", address=other.address)
        await wait_until(lambda: hue.status == "error")
        self.assertIn("isn't the Hue Bridge", hue.status_message)
        self.assertFalse(other.streams)


class WarudoTests(Base):
    async def test_sends_actions(self) -> None:
        got = []

        async def handler(conn, target):
            while True:
                got.append(await conn.recv_json())

        server, port = await ws_server(handler)
        self.servers.append(server)
        warudo = await self.enable("warudo", port=port)
        await wait_until(lambda: warudo.connected)
        self.assertTrue((await self.mgr.execute({"type": "warudo", "op": "action", "action": "Throw"})).ok)
        self.assertTrue((await self.mgr.execute({"type": "warudo", "op": "action", "action": "Say", "data": "hi"})).ok)
        await wait_until(lambda: len(got) == 2)
        self.assertEqual(got, [{"action": "Throw"}, {"action": "Say", "data": "hi"}])


class TimerTests(Base):
    async def test_countdown(self) -> None:
        timer = await self.enable("timer")
        await wait_until(lambda: timer.connected)
        start = {"type": "timer", "op": "start", "minutes": 5}
        self.assertRegex(self.mgr.live_text("clock"), r"^\d\d:\d\d$")
        self.assertEqual(self.mgr.live_text("timer"), "–")
        self.assertFalse((await self.mgr.execute({"type": "timer", "op": "add"})).ok)
        self.assertTrue((await self.mgr.execute(start)).ok)
        self.assertEqual(self.mgr.live_text("timer"), "5:00")
        await self.mgr.execute({"type": "timer", "op": "add", "minutes": 60})
        self.assertEqual(self.mgr.live_text("timer"), "1:05:00")
        self.assertTrue(self.mgr.button_state(start))
        await self.mgr.execute(start)
        self.assertFalse(self.mgr.button_state(start))
        self.assertTrue((await self.mgr.execute({**start, "minutes": 0.005})).ok)
        await wait_until(lambda: self.mgr.button_state(start) is False)  # ends by itself
        self.assertFalse((await self.mgr.execute({**start, "minutes": -1})).ok)


# --------------------------------------------------------------------------- Streamer.bot


class StreamerBotTests(Base):
    async def test_auth_and_do_action(self) -> None:
        done = []

        async def handler(conn, target):
            await conn.send_json({"request": "Hello", "authentication": {"salt": "na", "challenge": "cl"}})
            while True:
                msg = await conn.recv_json()
                if msg["request"] == "Authenticate":
                    ok = msg["authentication"] == sha_auth("pw", "na", "cl")
                    await conn.send_json({"id": msg["id"], "status": "ok" if ok else "error", "error": None if ok else "bad"})
                elif msg["request"] == "GetActions":
                    await conn.send_json({"id": msg["id"], "status": "ok", "actions": [{"id": "g-1", "name": "Hype", "enabled": True}]})
                elif msg["request"] == "DoAction":
                    done.append(msg["action"])
                    await conn.send_json({"id": msg["id"], "status": "ok"})

        server, port = await ws_server(handler)
        self.servers.append(server)
        sb = await self.enable("streamerbot", port=port, password="pw")
        await wait_until(lambda: sb.connected)
        self.assertEqual((await sb.options())["actions"], ["Hype"])
        self.assertTrue((await self.mgr.execute({"type": "streamerbot", "op": "action", "action": "Hype"})).ok)
        self.assertEqual(done, [{"id": "g-1", "name": "Hype"}])


# --------------------------------------------------------------------------- GoXLR


class GoXLRTests(Base):
    async def test_utility_status_patches_and_commands(self) -> None:
        status = {"mixers": {"S1": {"fader_status": {"A": {"mute_state": "Unmuted"}},
                                    "cough_button": {"state": "Unmuted"},
                                    "effects": {"is_enabled": False, "current": {"robot": {"is_enabled": True}}},
                                    "profile_name": "Default"}},
                  "files": {"profiles": ["Default", "Gaming"], "mic_profiles": ["Mic"]}}
        commands = []

        async def handler(conn, target):
            assert target == "/api/websocket"
            while True:
                msg = await conn.recv_json()
                if msg["data"] == "GetStatus":
                    await conn.send_json({"id": msg["id"], "data": {"Status": status}})
                    continue
                serial, cmd = msg["data"]["Command"]
                commands.append(cmd)
                await conn.send_json({"id": msg["id"], "data": "Ok"})
                if "SetFaderMuteState" in cmd:
                    fader, state = cmd["SetFaderMuteState"]
                    await conn.send_json({"id": 2**32, "data": {"Patch": [
                        {"op": "replace", "path": f"/mixers/{serial}/fader_status/{fader}/mute_state", "value": state}]}})

        server, port = await ws_server(handler)
        self.servers.append(server)
        gx = await self.enable("goxlr", port=port)
        await wait_until(lambda: gx.connected)
        fader = {"type": "goxlr", "op": "fader_mute", "fader": "A", "behaviour": "MutedToX", "mode": "toggle"}
        self.assertFalse(self.mgr.button_state(fader))
        self.assertTrue((await self.mgr.execute(fader)).ok)
        await wait_until(lambda: self.mgr.button_state(fader) is True)
        self.assertEqual(commands[-1], {"SetFaderMuteState": ["A", "MutedToX"]})
        self.assertTrue(self.mgr.button_state({"type": "goxlr", "op": "effect", "effect": "robot"}))
        self.assertTrue(self.mgr.button_state({"type": "goxlr", "op": "profile", "profile": "Default"}))
        await self.mgr.execute({"type": "goxlr", "op": "volume", "channel": "Music", "percent": 100})
        self.assertEqual(commands[-1], {"SetVolume": ["Music", 255]})
        self.assertEqual((await gx.options())["profiles"], ["Default", "Gaming"])

    def test_apply_patch(self) -> None:
        doc = {"a": {"b": [1, 2]}, "c": 1}
        apply_patch(doc, [{"op": "replace", "path": "/a/b/0", "value": 9}, {"op": "add", "path": "/a/b/-", "value": 3},
                          {"op": "remove", "path": "/c"}, {"op": "add", "path": "/d~1e", "value": True}])
        self.assertEqual(doc, {"a": {"b": [9, 2, 3]}, "d/e": True})

    async def test_official_app_bridge(self) -> None:
        gx = await self.enable("goxlr_app", port=0)
        await wait_until(lambda: gx.server is not None)
        port = gx.server.sockets[0].getsockname()[1]
        self.assertEqual(gx.status, "waiting")
        app = await wsproto.connect(f"ws://127.0.0.1:{port}/?GOXLRApp")
        hello = await app.recv_json()
        self.assertEqual(hello["event"], "propertyInspectorDidAppear")
        await app.send_json({"action": hello["action"], "event": "sendToPropertyInspector", "context": "x",
                             "payload": {"Profiles": ["Day", "Night"]}})
        await wait_until(lambda: gx.profiles == ["Day", "Night"])
        self.assertTrue(gx.connected)
        res = await self.mgr.execute({"type": "goxlr_app", "op": "profile", "profile": "Night"})
        self.assertTrue(res.ok, res.message)
        self.assertEqual(await app.recv_json(), {"action": "com.tchelicon.goxlr.profilechange", "event": "keyUp",
                                                 "payload": {"settings": {"SelectedProfile": "Night"}}})
        await self.mgr.execute({"type": "goxlr_app", "op": "routing", "input": "Music", "output": "Headphones", "mode": "off"})
        self.assertEqual((await app.recv_json())["payload"]["settings"],
                         {"RoutingInput": "Music", "RoutingOutput": "Headphones", "RoutingAction": "Turn Off"})
        await app.close()
        await wait_until(lambda: not gx.connected)


# --------------------------------------------------------------------------- Discord


@unittest.skipIf(sys.platform == "win32", "uses a Unix socket")
class DiscordTests(Base):
    async def test_authorize_and_voice_controls(self) -> None:
        tmp = tempfile.mkdtemp()
        sock_path = os.path.join(tmp, "discord-ipc-0")
        voice = {"mute": False, "deaf": False, "mode": {"type": "VOICE_ACTIVITY"}}
        others: List[Dict[str, Any]] = [{"user": {"id": "9"}, "voice_state": {"self_mute": True}}]  # in the voice channel
        writers: List[Any] = []

        async def send(writer, op, payload):
            data = json.dumps(payload).encode()
            writer.write(struct.pack("<II", op, len(data)) + data)
            await writer.drain()

        async def voice_event(evt, person):
            await send(writers[-1], 1, {"cmd": "DISPATCH", "evt": evt, "data": person})

        async def on_client(reader, writer):
            writers.append(writer)
            try:
                _, hs = await discord_mod.read_packet(reader)
                assert hs == {"v": 1, "client_id": "cid"}
                await send(writer, 1, {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1}})
                while True:
                    _, msg = await discord_mod.read_packet(reader)
                    cmd, args, nonce = msg["cmd"], msg.get("args", {}), msg.get("nonce")
                    data: Any = {}
                    if cmd == "AUTHORIZE":
                        assert "rpc.voice.write" in args["scopes"]
                        data = {"code": "authcode"}
                    elif cmd == "AUTHENTICATE":
                        if args["access_token"] != "at1":
                            await send(writer, 1, {"cmd": cmd, "evt": "ERROR", "nonce": nonce, "data": {"code": 4009, "message": "Invalid token"}})
                            continue
                        data = {"user": {"username": "crash", "id": "42"}}
                    elif cmd == "GET_VOICE_SETTINGS":
                        data = voice
                    elif cmd == "SET_VOICE_SETTINGS":
                        voice.update(args)
                        data = voice
                    elif cmd == "GET_SELECTED_VOICE_CHANNEL":
                        data = None
                    elif cmd == "GET_GUILDS":
                        data = {"guilds": [{"id": "g"}]}
                    elif cmd == "GET_CHANNELS":
                        data = {"channels": [{"id": "t", "name": "chat", "type": 0}, {"id": "v", "name": "Lounge", "type": 2}]}
                    elif cmd == "GET_CHANNEL":
                        assert args == {"channel_id": "v"}
                        data = {"voice_states": others}
                    await send(writer, 1, {"cmd": cmd, "nonce": nonce, "data": data, "evt": msg.get("evt")})
            except (asyncio.IncompleteReadError, ConnectionError):
                pass

        server = await asyncio.start_unix_server(on_client, sock_path)
        self.servers.append(server)

        def token(h, body, q):
            if body.get("code") == "authcode" and body.get("client_secret") == "sec" and body.get("redirect_uri") == "http://localhost":
                return 200, {"access_token": "at1", "refresh_token": "rt1"}
            return 400, {"error": "invalid_grant"}

        srv, url = http_fake({("POST", "/token"): token})
        self.servers.append(srv)
        dc = self.mgr.instances["discord"]
        dc.paths = lambda: [sock_path]
        dc.TOKEN_URL = url + "/token"

        await self.enable("discord", client_id="cid", client_secret="sec")
        await wait_until(lambda: dc.status == "waiting")
        result = await dc.login()
        self.assertEqual(result["user"], "crash")
        await wait_until(lambda: dc.connected)
        self.assertEqual(self.saved["discord"]["access_token"], "at1")

        mute = {"type": "discord", "op": "mute", "mode": "toggle"}
        self.assertFalse(self.mgr.button_state(mute))
        res = await self.mgr.execute(mute)
        self.assertTrue(res.ok, res.message)
        self.assertTrue(voice["mute"])
        self.assertTrue(self.mgr.button_state(mute))
        await self.mgr.execute({"type": "discord", "op": "ptt", "mode": "on"})
        self.assertEqual(voice["mode"], {"type": "PUSH_TO_TALK"})
        self.assertTrue(self.mgr.button_state({"type": "discord", "op": "ptt"}))
        await self.mgr.execute({"type": "discord", "op": "input_volume", "value": 250})
        self.assertEqual(voice["input"], {"volume": 100})  # clamped

        # A call on another device (DeckyCord): Discord tells us, and only that device can mute it.
        in_call = {"type": "discord", "op": "in_call"}
        await wait_until(lambda: "v" in dc.watched and not self.mgr.button_state(in_call))
        me = {"user": {"id": "42"}, "voice_state": {"self_mute": False}}
        others.append(me)
        await voice_event("VOICE_STATE_CREATE", me)
        await wait_until(lambda: self.mgr.button_state(in_call) is True)
        self.assertEqual(self.mgr.live_text("voice"), "Lounge")
        self.assertFalse(self.mgr.button_state(mute))  # that device's mic is on, though this PC is muted
        await voice_event("VOICE_STATE_UPDATE", {"user": {"id": "42"}, "voice_state": {"self_mute": True}})
        await wait_until(lambda: self.mgr.button_state(mute) is True)
        res = await self.mgr.execute(mute)
        self.assertFalse(res.ok)
        self.assertIn("another device", res.message)
        await voice_event("VOICE_STATE_UPDATE", {"user": {"id": "9"}, "voice_state": {"self_mute": False}})
        others.remove(me)
        await voice_event("VOICE_STATE_DELETE", me)
        await wait_until(lambda: self.mgr.button_state(in_call) is False)
        self.assertTrue(self.mgr.button_state(mute))  # this PC's own setting again, unchanged


# --------------------------------------------------------------------------- end to end: phone sees state


class ButtonStatePushTests(unittest.IsolatedAsyncioTestCase):
    async def test_phone_receives_button_states(self) -> None:
        import dummydeck_server as srv
        from profiles import ProfileStore
        from test_server import WsTestClient

        fake = FakeOBS()
        obs_server, obs_port = await ws_server(fake.handler)
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "profiles.json"
        path.write_text(json.dumps([{"id": "p", "name": "P", "rows": 1, "cols": 2, "buttons": [
            {"id": "main", "row": 0, "col": 0, "action": {"type": "obs", "op": "scene", "scene": "Main"}},
            {"id": "brb", "row": 0, "col": 1, "action": {"type": "obs", "op": "scene", "scene": "BRB"}}]}]))
        saved = {}
        app = srv.DummyDeckServer("127.0.0.1", 0, {"pin": "111111", "server_name": "T"}, ProfileStore(path),
                                  Path(srv.__file__).parent / "static", save_config=saved.update)
        server = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            await app.integrations.update("obs", True, {"port": obs_port})
            obs = app.integrations.instances["obs"]
            await wait_until(lambda: obs.connected)
            self.assertTrue(saved["integrations"]["obs"]["enabled"])

            phone, _ = await WsTestClient.connect(port)
            await phone.send({"type": "auth", "pin": "111111"})
            self.assertEqual((await phone.recv())["type"], "auth_ok")
            self.assertEqual(await phone.recv(), {"type": "button_states", "states": {"p/main": True, "p/brb": False}})

            await phone.send({"type": "press", "profile_id": "p", "button_id": "brb"})
            seen = [await phone.recv(), await phone.recv()]
            self.assertIn({"type": "button_states", "states": {"p/main": False, "p/brb": True}}, seen)
            self.assertTrue(any(m.get("type") == "action_result" and m["ok"] for m in seen))
            phone.close()
        finally:
            await app.integrations.stop_all()
            server.close()
            obs_server.close()
            tmp.cleanup()


class StudioChannelTests(unittest.IsolatedAsyncioTestCase):
    async def test_studio_gets_live_phones_and_integrations(self) -> None:
        import dummydeck_server as srv
        from profiles import ProfileStore
        from test_server import WsTestClient

        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "profiles.json"
        path.write_text(json.dumps([{"id": "p", "name": "P", "rows": 1, "cols": 1, "buttons": []}]))
        app = srv.DummyDeckServer("127.0.0.1", 0, {"pin": "111111", "server_name": "T"}, ProfileStore(path),
                                  Path(srv.__file__).parent / "static")
        server = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            studio, _ = await WsTestClient.connect(port)
            await studio.send({"type": "auth", "pin": "111111", "client": "studio"})
            self.assertEqual((await studio.recv())["type"], "auth_ok")
            self.assertEqual(await studio.recv(), {"type": "clients", "clients": []})  # the Studio itself isn't a phone
            ints = await studio.recv()
            self.assertEqual(ints["type"], "integrations")
            self.assertIn("obs", [i["name"] for i in ints["integrations"]])

            phone, _ = await WsTestClient.connect(port)
            await phone.send({"type": "auth", "pin": "111111", "device_name": "Pixel 8"})
            await phone.recv()
            msg = await studio.recv()
            self.assertEqual((msg["type"], [c["device_name"] for c in msg["clients"]]), ("clients", ["Pixel 8"]))
            self.assertEqual([c["device_name"] for c in app.phones()], ["Pixel 8"])

            phone.close()
            msg = await studio.recv()
            self.assertEqual(msg, {"type": "clients", "clients": []})

            # Enabling an integration pushes its new status to the Studio.
            await app.integrations.update("obs", True, {"port": 1})
            seen = set()
            for _ in range(6):
                m = await studio.recv()
                if m["type"] == "integrations":
                    seen.add(next(i["status"] for i in m["integrations"] if i["name"] == "obs"))
                if "disconnected" in seen:
                    break
            self.assertIn("disconnected", seen)
            studio.close()
        finally:
            await app.integrations.stop_all()
            server.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------- Nest Hub (Cast)

from unittest import mock  # noqa: E402

import castproto  # noqa: E402
from fake_cast import BACKDROP, FakeDisplay  # noqa: E402
from integrations import nesthub as nesthub_mod  # noqa: E402


CAST_PING = "000000540800120873656e6465722d301a0a72656365697665722d30222775726e3a782d636173743a636f6d2e676f6f676c652e636173742e74702e6865617274626561742800320f7b2274797065223a2250494e47227d"
CAST_ANSWER = "0000840000000001000000030b5f676f6f676c6563617374045f746370056c6f63616c00000c000100000078001613476f6f676c652d4e6573742d4875622d616263c00cc02e001000010000007800120469643d310c666e3d42c3bc726f20487562c02e00210001000000780010000000001f49076162632d313233c01dc07400010001000000780004c0a80128"


class CastProtocolTests(unittest.TestCase):
    def test_messages(self) -> None:
        raw = castproto.encode("sender-0", "receiver-0", castproto.HEARTBEAT, '{"type":"PING"}')
        # As Google's own protobuf library writes it
        self.assertEqual(raw.hex(), CAST_PING)
        self.assertEqual(castproto.decode(raw[4:]), {2: "sender-0", 3: "receiver-0", 4: castproto.HEARTBEAT, 6: '{"type":"PING"}'})
        long = "é" * 300
        self.assertEqual(castproto.decode(castproto.encode("a", "b", "c", long)[4:])[6], long)
        for broken in (b"\x0f", b"\x80", raw[4:9] + b"\xff"):
            with self.assertRaises(castproto.CastError):
                castproto.decode(broken)

    def test_answers_from_displays(self) -> None:
        answer = bytes.fromhex(CAST_ANSWER)  # as the zeroconf library writes it
        self.assertEqual(castproto.read_answer(answer, "10.0.0.9"), [castproto.Display("Büro Hub", "192.168.1.40", 8009)])
        self.assertEqual(castproto.read_answer(castproto.question(), "10.0.0.9"), [])
        for cut in range(len(answer)):
            castproto.read_answer(answer[:cut], "10.0.0.9")  # must not raise
        circle = answer[:12] + b"\xc0\x0c" + answer[14:]
        self.assertEqual(castproto.read_answer(circle, "10.0.0.9"), [])


@unittest.skipUnless(shutil.which("openssl"), "needs openssl to make a certificate")
class NestHubTests(Base):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.mgr.deck_url = lambda name, host="": f"http://{host or '192.168.1.5'}:8790/deck#cast=KEY&name={name}"
        self.hub = FakeDisplay("Office display")
        await self.hub.start()
        self.servers.append(self.hub)

        async def discover(name="", timeout=0):
            return [castproto.Display("Kitchen display", "127.0.0.1", 9), self.hub.display()]

        for p in (
            mock.patch.object(castproto, "discover", discover),
            mock.patch.object(nesthub_mod, "CHIME_SECONDS", 0.05),
            mock.patch.object(nesthub_mod.NestHubIntegration, "min_interval", 0),
            mock.patch.object(nesthub_mod.NestHubIntegration, "retry_min", 0.05),
        ):
            p.start()
            self.addCleanup(p.stop)

    async def test_lists_displays_when_name_empty_or_wrong(self) -> None:
        nh = await self.enable("nesthub")
        await wait_until(lambda: nh.status == "error")
        self.assertIn("Found: Kitchen display, Office display", nh.status_message)
        nh = await self.enable("nesthub", device="Lounge")
        await wait_until(lambda: nh.status == "error" and "Lounge" in nh.status_message)
        self.assertIn("'Lounge' not found. Found: Kitchen display, Office display", nh.status_message)

    async def test_auto_cast_toggle_and_light(self) -> None:
        nh = await self.enable("nesthub", device="office display")
        await wait_until(lambda: nh.connected and nh.state.get("casting") and self.hub.loaded)
        self.assertEqual(self.hub.loaded, ["http://192.168.1.5:8790/deck#cast=KEY&name=office display"])
        self.assertEqual(nh.status_message, "Showing the deck")
        self.assertEqual(self.hub.pongs, 1)
        pad = {"type": "nesthub", "op": "cast", "mode": "toggle"}
        self.assertTrue(self.mgr.button_state(pad))

        res = await self.mgr.execute(pad)
        self.assertTrue(res.ok, res.message)
        self.assertEqual(res.message, "Stopped casting to office display")
        self.assertEqual(self.hub.stops, 1)
        self.assertFalse(self.mgr.button_state(pad))
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.hub.loaded), 1, "re-casting must not undo a deliberate stop")

        res = await self.mgr.execute(dict(pad, mode="on"))
        self.assertEqual(res.message, "Casting the deck to office display")
        await wait_until(lambda: len(self.hub.loaded) == 2)
        self.assertTrue(self.mgr.button_state(pad))

    async def test_recasts_and_address_override(self) -> None:
        nh = await self.enable("nesthub", device="Office display", address="10.0.0.9", interval=1)
        await wait_until(lambda: self.hub.loaded)
        self.assertTrue(self.hub.loaded[0].startswith("http://10.0.0.9:8790/deck#"))
        self.hub.show(BACKDROP)
        await wait_until(lambda: nh.state.get("casting") is False)
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.hub.loaded), 1, "it waits a moment first")
        await wait_until(lambda: len(self.hub.loaded) == 2 and nh.state.get("casting"))
        self.hub.hang_up()  # it restarted, or the Wi-Fi went away
        self.hub.app = dict(BACKDROP)
        await wait_until(lambda: len(self.hub.loaded) == 3 and nh.connected)

    async def test_no_auto_cast_no_watch(self) -> None:
        nh = await self.enable("nesthub", device="Office display", auto_cast=False)
        await wait_until(lambda: nh.connected)
        await asyncio.sleep(0.1)
        self.assertEqual(self.hub.loaded, [])
        self.assertEqual(nh.status_message, "Connected, not casting")
        nh = await self.enable("nesthub", auto_cast=True, watch=False, interval=0)
        await wait_until(lambda: self.hub.loaded)
        self.hub.show(BACKDROP)
        await wait_until(lambda: nh.state.get("casting") is False)
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.hub.loaded), 1)

    async def test_refusal_is_shown(self) -> None:
        self.hub.refuse = True
        nh = await self.enable("nesthub", device="Office display")
        await wait_until(lambda: nh.status == "error")
        self.assertIn("NOT_ALLOWED", nh.status_message)

    async def test_mute_chime_restores_volume(self) -> None:
        await self.enable("nesthub", device="Office display", mute_on_cast=True)
        await wait_until(lambda: len(self.hub.volumes) == 2)
        self.assertEqual(self.hub.volumes, [0.0, 0.6])

    async def test_turning_off_takes_deck_off_display(self) -> None:
        nh = await self.enable("nesthub", device="Office display")
        await wait_until(lambda: nh.state.get("casting"))
        await self.mgr.update("nesthub", False, {})
        self.assertEqual(self.hub.stops, 1)
        await wait_until(lambda: not self.hub.writers)
        self.assertEqual(nh.status, "disabled")

    async def test_checkbox_settings_parse_text(self) -> None:
        nh = await self.enable("nesthub", device="Office display", auto_cast="false", watch="on")
        self.assertIs(nh.settings["auto_cast"], False)
        self.assertIs(nh.settings["watch"], True)
