"""GoXLR: GoXLR Utility (open-source app, documented API) and the official GoXLR App.

GoXLR Utility: ws://<host>:14564/api/websocket. Requests are {id, data}; the
daemon answers {id, data: "Ok" | {"Status": ...} | {"Error": ...}} and pushes
{"data": {"Patch": [JSON-Patch ops]}} when anything changes.

Official GoXLR App: it has no public API. Its Stream Deck support works the
other way round: the app connects *out* to ws://<pc>:6805/?GOXLRApp, where the
Elgato plugin normally listens, and takes plugin-style "keyUp" messages. Only
profile changes and routing-table changes are known (community projects
goxlr-bridge and GoXLR-TouchPortal-Plugin). Port 6805 cannot be changed in the
GoXLR App, so this cannot run while the Elgato Stream Deck software is open.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

import wsproto
from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, WsRequester, mode_target

FADERS = ["A", "B", "C", "D"]
CHANNELS = ["Mic", "LineIn", "Console", "System", "Game", "Chat", "Sample", "Music", "Headphones", "MicMonitor", "LineOut"]
MUTE_BEHAVIOURS = ["MutedToX", "MutedToAll"]
EFFECTS = {"fx": "SetFXEnabled", "megaphone": "SetMegaphoneEnabled", "robot": "SetRobotEnabled", "hard_tune": "SetHardTuneEnabled"}


def apply_patch(doc: Any, ops: List[Dict[str, Any]]) -> None:
    """Apply RFC 6902 add/replace/remove operations in place."""
    for op in ops:
        parts = [p.replace("~1", "/").replace("~0", "~") for p in str(op.get("path", "")).split("/")[1:]]
        if not parts:
            continue
        parent = doc
        for key in parts[:-1]:
            parent = parent[int(key)] if isinstance(parent, list) else parent.setdefault(key, {})
        last = parts[-1]
        kind = op.get("op")
        if isinstance(parent, list):
            idx = len(parent) if last == "-" else int(last)
            if kind == "add":
                parent.insert(idx, op.get("value"))
            elif kind == "replace":
                parent[idx] = op.get("value")
            elif kind == "remove":
                del parent[idx]
        else:
            if kind in {"add", "replace"}:
                parent[last] = op.get("value")
            elif kind == "remove":
                parent.pop(last, None)


class GoXLRUtilityIntegration(Integration):
    name = "goxlr"
    title = "GoXLR Utility"
    description = "Fader/cough mute, effects, profiles and volume through GoXLR Utility (github.com/GoXLR-on-Linux/goxlr-utility)."
    fields = [
        Field("host", "Host", "127.0.0.1"),
        Field("port", "Port", 14564, "number"),
        Field("serial", "Device serial", "", help="Leave empty to use the first GoXLR found"),
    ]
    ops = {
        "fader_mute": Op("Mute fader", [Param("fader", "Fader", choices=FADERS, default="A"),
                                        Param("behaviour", "Mute to", choices=MUTE_BEHAVIOURS, default="MutedToX"), MODE_PARAM], stateful=True),
        "cough_mute": Op("Mute mic (cough button)", [Param("behaviour", "Mute to", choices=MUTE_BEHAVIOURS, default="MutedToX"), MODE_PARAM], stateful=True),
        "effect": Op("Effect on/off", [Param("effect", "Effect", choices=list(EFFECTS), default="fx"), MODE_PARAM], stateful=True),
        "profile": Op("Load profile", [Param("profile", "Profile", options="profiles")], stateful=True),
        "mic_profile": Op("Load mic profile", [Param("profile", "Mic profile", options="mic_profiles")], stateful=True),
        "volume": Op("Set volume", [Param("channel", "Channel", choices=CHANNELS, default="Music"), Param("percent", "Volume %", kind="number", default="50")]),
    }

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.ws: Optional[wsproto.WebSocketConnection] = None
        self.req = WsRequester()
        self.status_doc: Dict[str, Any] = {}

    async def cleanup(self) -> None:
        self.req.fail_all(ConnectionError("GoXLR Utility disconnected"))
        self.status_doc = {}
        if self.ws is not None:
            await self.ws.close()
            self.ws = None

    async def request(self, data: Any) -> Any:
        if self.ws is None:
            raise IntegrationError("not connected")
        rid = next(self._ids)
        fut = self.req.expect(str(rid))
        await self.ws.send_json({"id": rid, "data": data})
        resp = await asyncio.wait_for(fut, 5)
        if isinstance(resp, dict) and "Error" in resp:
            raise IntegrationError(str(resp["Error"]))
        return resp

    async def command(self, command: Dict[str, Any]) -> None:
        await self.request({"Command": [self.serial(), command]})

    def serial(self) -> str:
        mixers = self.status_doc.get("mixers") or {}
        wanted = str(self.settings.get("serial") or "")
        if wanted:
            if wanted not in mixers:
                raise IntegrationError(f"no GoXLR with serial {wanted}")
            return wanted
        if not mixers:
            raise IntegrationError("no GoXLR device is connected to GoXLR Utility")
        return next(iter(mixers))

    def mixer(self) -> Dict[str, Any]:
        try:
            return (self.status_doc.get("mixers") or {}).get(self.serial(), {})
        except IntegrationError:
            return {}

    async def session(self) -> None:
        self.ws = await wsproto.connect(f"ws://{self.settings['host']}:{int(self.settings['port'])}/api/websocket")
        reader = asyncio.get_running_loop().create_task(self._read_loop())
        try:
            status = await self.request("GetStatus")
            self.status_doc = (status or {}).get("Status") or {}
            self.set_status("connected")
            self.changed()
            await reader
        finally:
            reader.cancel()

    async def _read_loop(self) -> None:
        assert self.ws is not None
        while True:
            msg = await self.ws.recv_json()
            if not isinstance(msg, dict):
                continue
            data = msg.get("data")
            if isinstance(data, dict) and "Patch" in data:
                try:
                    apply_patch(self.status_doc, data["Patch"])
                except (KeyError, IndexError, ValueError, TypeError):
                    status = await self.request("GetStatus")  # resync
                    self.status_doc = (status or {}).get("Status") or {}
                self.changed()
            elif "id" in msg:
                self.req.resolve(msg["id"], data)

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        m = self.mixer()
        if not m:
            return None
        op = action.get("op")
        if op == "fader_mute":
            state = ((m.get("fader_status") or {}).get(action.get("fader", "A")) or {}).get("mute_state")
            return None if state is None else state != "Unmuted"
        if op == "cough_mute":
            state = (m.get("cough_button") or {}).get("state")
            return None if state is None else state != "Unmuted"
        if op == "effect":
            fx = m.get("effects")
            if not fx:
                return None
            key = action.get("effect", "fx")
            return bool(fx.get("is_enabled")) if key == "fx" else bool(((fx.get("current") or {}).get(key) or {}).get("is_enabled"))
        if op == "profile":
            return m.get("profile_name") == action.get("profile")
        if op == "mic_profile":
            return m.get("mic_profile_name") == action.get("profile")
        return None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        mode = str(a.get("mode", "toggle"))
        behaviour = a.get("behaviour", "MutedToX")
        if behaviour not in MUTE_BEHAVIOURS:
            raise IntegrationError(f"unknown mute behaviour '{behaviour}'")
        if op == "fader_mute":
            fader = a.get("fader", "A")
            if fader not in FADERS:
                raise IntegrationError(f"unknown fader '{fader}'")
            target = mode_target(mode, self.is_active(a))
            current = ((self.mixer().get("fader_status") or {}).get(fader) or {}).get("mute_state")
            if target and current == "MutedToAll" and behaviour != "MutedToAll":
                await self.command({"SetFaderMuteState": [fader, "Unmuted"]})  # can't go MutedToAll -> MutedToX directly
            await self.command({"SetFaderMuteState": [fader, behaviour if target else "Unmuted"]})
            return ActionResult(True, f"Fader {fader} {'muted' if target else 'unmuted'}")
        if op == "cough_mute":
            target = mode_target(mode, self.is_active(a))
            await self.command({"SetCoughMuteState": behaviour if target else "Unmuted"})
            return ActionResult(True, f"Mic {'muted' if target else 'unmuted'}")
        if op == "effect":
            key = a.get("effect", "fx")
            if key not in EFFECTS:
                raise IntegrationError(f"unknown effect '{key}'")
            target = mode_target(mode, self.is_active(a))
            await self.command({EFFECTS[key]: target})
            return ActionResult(True, f"{key.replace('_', ' ').title()} {'on' if target else 'off'}")
        if op == "profile":
            await self.command({"LoadProfile": [a["profile"], True]})
            return ActionResult(True, f"Profile: {a['profile']}")
        if op == "mic_profile":
            await self.command({"LoadMicProfile": [a["profile"], True]})
            return ActionResult(True, f"Mic profile: {a['profile']}")
        if op == "volume":
            channel = a.get("channel", "Music")
            if channel not in CHANNELS:
                raise IntegrationError(f"unknown channel '{channel}'")
            pct = max(0, min(100, float(a.get("percent", 50))))
            await self.command({"SetVolume": [channel, round(pct * 255 / 100)]})
            return ActionResult(True, f"{channel} volume {pct:.0f}%")
        return ActionResult(False, f"Unsupported GoXLR action {op}")

    async def options(self) -> Dict[str, List[str]]:
        files = self.status_doc.get("files") or {}
        return {"profiles": list(files.get("profiles") or []), "mic_profiles": list(files.get("mic_profiles") or [])}


ROUTING_INPUTS = ["Mic", "Chat", "Music", "Game", "Console", "Line In", "System", "Samples"]
ROUTING_OUTPUTS = ["Headphones", "Broadcast Mix", "Line Out", "Chat Mic", "Sampler"]
ROUTING_ACTIONS = {"toggle": "Toggle", "on": "Turn On", "off": "Turn Off"}


class GoXLRAppIntegration(Integration):
    name = "goxlr_app"
    title = "GoXLR App (official)"
    description = ("Profile and routing changes for TC-Helicon's own GoXLR App. In the GoXLR App, click "
                   "'Connect to Stream Deck'. Can't run while Elgato's Stream Deck software is open (both use port 6805).")
    fields = [
        Field("bind", "Listen on", "127.0.0.1", help="Use 0.0.0.0 if the GoXLR App runs on another PC ('Stream Deck on Non-GoXLR PC')"),
        Field("port", "Port", 6805, "number", "The GoXLR App always uses 6805"),
    ]
    ops = {
        "profile": Op("Load profile", [Param("profile", "Profile", options="profiles")]),
        "routing": Op(
            "Routing",
            [Param("input", "Input", choices=ROUTING_INPUTS, default="Music"),
             Param("output", "Output", choices=ROUTING_OUTPUTS, default="Headphones"),
             MODE_PARAM],
        ),
    }

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.server: Optional[asyncio.AbstractServer] = None
        self.conn: Optional[wsproto.WebSocketConnection] = None
        self.profiles: List[str] = []

    async def cleanup(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None
        if self.server is not None:
            self.server.close()
            self.server = None

    async def session(self) -> None:
        try:
            self.server = await asyncio.start_server(self._on_client, self.settings.get("bind") or "127.0.0.1", int(self.settings["port"]))
        except OSError as exc:
            raise IntegrationError(f"Port {self.settings['port']} is busy (is Elgato's Stream Deck software running?): {exc}") from None
        self.set_status("waiting", "Waiting for the GoXLR App: click 'Connect to Stream Deck' in it")
        await self.server.serve_forever()

    async def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        conn, target, _headers = await wsproto.server_handshake(reader, writer)
        if conn is None:
            return
        if "GOXLRApp" not in target:
            await conn.close(1008)
            return
        if self.conn is not None:
            await self.conn.close()
        self.conn = conn
        self.set_status("connected", "GoXLR App connected")
        try:
            await conn.send_json({"action": "com.tchelicon.goxlr.profilechange", "context": "dummydeck", "event": "propertyInspectorDidAppear"})
            while True:
                msg = await conn.recv_json()
                if not isinstance(msg, dict):
                    continue
                if msg.get("event") == "sendToPropertyInspector":
                    profiles = (msg.get("payload") or {}).get("Profiles")
                    if isinstance(profiles, list):
                        self.profiles = [str(p) for p in profiles]
        except wsproto.WebSocketClosed:
            pass
        finally:
            if self.conn is conn:
                self.conn = None
                self.set_status("waiting", "GoXLR App disconnected; click 'Connect to Stream Deck' in it")

    @property
    def connected(self) -> bool:
        return self.conn is not None and not self.conn.closed

    async def _send(self, action: str, settings: Dict[str, Any]) -> None:
        if not self.connected:
            raise IntegrationError("the GoXLR App is not connected")
        assert self.conn is not None
        await self.conn.send_json({"action": action, "event": "keyUp", "payload": {"settings": settings}})

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op == "profile":
            await self._send("com.tchelicon.goxlr.profilechange", {"SelectedProfile": a["profile"]})
            return ActionResult(True, f"GoXLR profile: {a['profile']}")
        if op == "routing":
            if a.get("input") not in ROUTING_INPUTS or a.get("output") not in ROUTING_OUTPUTS:
                raise IntegrationError("unknown routing input or output")
            action = ROUTING_ACTIONS.get(str(a.get("mode", "toggle")), "Toggle")
            await self._send(
                "com.tchelicon.goxlr.routingtable",
                {"RoutingInput": a["input"], "RoutingOutput": a["output"], "RoutingAction": action},
            )
            return ActionResult(True, f"Routing {a['input']} → {a['output']}: {action}")
        return ActionResult(False, f"Unsupported GoXLR App action {op}")

    async def options(self) -> Dict[str, List[str]]:
        return {"profiles": self.profiles}
