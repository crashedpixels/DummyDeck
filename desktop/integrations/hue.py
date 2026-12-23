"""Philips Hue lights, straight through the Hue Bridge on the home network (its "CLIP v2" interface).

The bridge gives out a key after someone presses its button. Its certificate isn't signed by a public authority,
so the certificate seen while pairing is remembered, and nothing is sent to a device that shows another one.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import ssl
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, mode_target
from .lights import BRIGHTNESS, find_devices, number

PAIR_SECONDS = 60
ALL = "All lights"
LIGHT = Param("light", "Room, zone or light (empty: all)", options="lights", optional=True)
COLOR = Param("color", "Color, e.g. #ff8800 (empty: keep)", optional=True)


def to_xy(color: str) -> Dict[str, Any]:
    """#rrggbb in the color space Hue uses"""
    text = color.strip().lstrip("#")
    try:
        if len(text) != 6:
            raise ValueError
        rgb = [c / 255 for c in bytes.fromhex(text)]
    except ValueError:
        raise ValueError("the color must look like #ff8800") from None
    r, g, b = [((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in rgb]
    x, y, z = r * 0.4124 + g * 0.3576 + b * 0.1805, r * 0.2126 + g * 0.7152 + b * 0.0722, r * 0.0193 + g * 0.1192 + b * 0.9505
    total = x + y + z
    return {"xy": {"x": round(x / total, 4), "y": round(y / total, 4)} if total else {"x": 0.3127, "y": 0.329}}


class WrongBridge(IntegrationError):
    pass


class Bridge:
    """HTTPS requests to one bridge."""

    def __init__(self, address: str, key: str = "", certificate: str = "") -> None:
        self.host, _, port = address.partition(":")
        self.port = int(port or 443)
        self.key, self.certificate = key, certificate

    async def _open(self, method: str, path: str, body: Any = None, accept: str = "application/json") -> Tuple[int, Dict[str, str], asyncio.StreamReader, asyncio.StreamWriter]:
        context = ssl.create_default_context()
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE  # checked below instead
        reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port, ssl=context), 5)
        try:
            seen = hashlib.sha256(writer.get_extra_info("ssl_object").getpeercert(True)).hexdigest()
            if self.certificate and seen != self.certificate:
                raise WrongBridge("this isn't the Hue Bridge you paired. If you replaced it, press Sign out, then pair again")
            self.certificate = seen
            data = json.dumps(body).encode() if body is not None else b""
            lines = [f"{method} {path} HTTP/1.1", f"Host: {self.host}", f"Accept: {accept}", "Connection: close"]
            if self.key:
                lines.append(f"hue-application-key: {self.key}")
            if data:
                lines += ["Content-Type: application/json", f"Content-Length: {len(data)}"]
            writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + data)
            head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 8)).decode("latin-1").split("\r\n")
            headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in head[1:])}
            return int(head[0].split()[1]), headers, reader, writer
        except BaseException:
            writer.close()
            raise

    @staticmethod
    async def _body(headers: Dict[str, str], reader: asyncio.StreamReader) -> AsyncIterator[bytes]:
        if headers.get("transfer-encoding", "").lower() == "chunked":
            while True:
                size = int((await reader.readline()).split(b";")[0] or b"0", 16)
                if not size:
                    return
                yield await reader.readexactly(size)
                await reader.readline()
        elif "content-length" in headers:
            yield await reader.readexactly(int(headers["content-length"]))
        else:
            while True:
                data = await reader.read(65536)
                if not data:
                    return
                yield data

    async def request(self, method: str, path: str, body: Any = None) -> Any:
        status, headers, reader, writer = await self._open(method, path, body)

        async def everything() -> bytes:
            return b"".join([part async for part in self._body(headers, reader)])

        try:
            raw = await asyncio.wait_for(everything(), 10)
        finally:
            writer.close()
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if status == 403:
            raise IntegrationError("the bridge no longer knows DummyDeck. Press Sign out, then pair again")
        errors = data.get("errors") if isinstance(data, dict) else None
        if status >= 400 or errors:
            raise IntegrationError(str(errors[0].get("description")) if errors else f"the bridge answered HTTP {status}")
        return data

    async def get(self, kind: str = "") -> List[Dict[str, Any]]:
        return (await self.request("GET", "/clip/v2/resource" + (f"/{kind}" if kind else "")))["data"]

    async def put(self, kind: str, rid: str, change: Dict[str, Any]) -> None:
        await self.request("PUT", f"/clip/v2/resource/{kind}/{rid}", change)

    async def events(self) -> AsyncIterator[Dict[str, Any]]:
        """Changes, as they happen."""
        status, headers, reader, writer = await self._open("GET", "/eventstream/clip/v2", accept="text/event-stream")
        try:
            if status != 200:
                raise IntegrationError(f"the bridge's event stream answered HTTP {status}")
            rest = b""
            async for part in self._body(headers, reader):
                *lines, rest = (rest + part).split(b"\n")
                for line in lines:
                    if line.startswith(b"data:"):
                        for event in json.loads(line[5:]):
                            yield event
        finally:
            writer.close()


class HueIntegration(Integration):
    name = "hue"
    title = "Philips Hue"
    description = "Rooms, zones, lights and scenes on your Hue Bridge, without an online account. Press Sign in, then the button on the bridge."
    fields = [Field("address", "Bridge address", "", "text", "Leave empty to find it")]
    ops = {
        "switch": Op("Lights on/off", [LIGHT, MODE_PARAM], stateful=True),
        "set": Op("Set lights", [LIGHT, COLOR, BRIGHTNESS, Param("kelvin", "Warmth 2000 (warm) - 6500 (cool), empty: keep", kind="number", optional=True)]),
        "step": Op("Brighter/dimmer", [LIGHT, Param("percent", "Change in percent, e.g. 10 or -10", kind="number", default=10)]),
        "scene": Op("Hue scene", [Param("scene", "Scene", options="scenes")], stateful=True),
        "flash": Op("Flash, then back to how it was", [
            LIGHT, Param("color", "Color", default="#ff0000"), Param("seconds", "Seconds (1-60)", kind="number", default=3)]),
    }

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.bridge: Optional[Bridge] = None
        self._pairing: Optional[asyncio.Task] = None

    def missing_settings(self) -> List[str]:
        return [] if self.settings.get("key") else ["pairing (press Sign in, then the button on the Hue Bridge)"]

    # ------------------------------------------------------------------ pairing

    async def _find(self) -> str:
        typed = str(self.settings.get("address") or "").strip()
        if typed:
            return typed.partition("//")[2].strip("/") if "//" in typed else typed
        found = await find_devices("_hue._tcp")
        if not found:
            raise IntegrationError("No Hue Bridge found on your network. Enter its address (Hue app: Settings, Hue Bridges)")
        return found[0]

    async def login(self) -> Dict[str, Any]:
        bridge = Bridge(await self._find())
        if self._pairing is not None:
            self._pairing.cancel()
        self._pairing = asyncio.get_running_loop().create_task(self._pair(bridge))
        self.set_status("waiting", "Now press the round button on your Hue Bridge")
        return {}

    async def _pair(self, bridge: Bridge) -> None:
        until = time.monotonic() + PAIR_SECONDS
        try:
            while time.monotonic() < until:
                answer = await bridge.request("POST", "/api", {"devicetype": "dummydeck#pc", "generateclientkey": True})
                first = answer[0] if isinstance(answer, list) and answer else {}
                key = (first.get("success") or {}).get("username")
                if key:
                    self.save_settings(key=key, certificate=bridge.certificate, paired_address=f"{bridge.host}:{bridge.port}")
                    await self.stop()
                    self.start()
                    return
                if (first.get("error") or {}).get("type") != 101:  # 101: the button wasn't pressed
                    raise IntegrationError(str((first.get("error") or {}).get("description") or "the bridge gave no key"))
                await asyncio.sleep(1.5)
            self.set_status("needs setup", "The button wasn't pressed in time; press Sign in again")
        except (IntegrationError, OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as exc:
            self.set_status("error", f"Pairing failed: {self._describe(exc)}")

    async def logout(self) -> None:
        self.save_settings(key="", certificate="", paired_address="")
        await self.stop()
        self.start()

    def describe_extra(self) -> Dict[str, Any]:
        return {"signed_in_as": "Hue Bridge" if self.settings.get("key") else ""}

    # ------------------------------------------------------------------ session

    async def cleanup(self) -> None:
        self.bridge = None

    async def session(self) -> None:
        address = str(self.settings.get("address") or "").strip() and await self._find() or self.settings.get("paired_address", "")
        bridge = Bridge(address, self.settings["key"], self.settings.get("certificate", ""))
        try:
            await self._load(bridge)
        except (OSError, asyncio.TimeoutError, WrongBridge):
            if self.settings.get("address"):
                raise
            bridge = Bridge(await self._find(), bridge.key, bridge.certificate)  # the router gave it another address
            await self._load(bridge)
            self.save_settings(paired_address=f"{bridge.host}:{bridge.port}")
        self.bridge = bridge
        self.set_status("connected")
        async for event in bridge.events():
            if event.get("type") in ("add", "delete") or any(d.get("type") in ("room", "zone") or "metadata" in d for d in event.get("data", [])):
                await self._load(bridge)
            else:
                for item in event.get("data", []):
                    self._merge(item)
                self.changed()
        raise ConnectionError("the bridge closed the connection")

    async def _load(self, bridge: Bridge) -> None:
        targets: Dict[str, Tuple[str, str]] = {}  # name -> (kind, id)
        on: Dict[str, bool] = {}
        scenes: Dict[str, str] = {}
        active: Dict[str, bool] = {}
        items = await bridge.get()
        rooms = {i["id"]: i["metadata"]["name"] for i in items if i["type"] in ("room", "zone")}
        for item in items:
            if item["type"] in ("light", "grouped_light"):
                on[item["id"]] = bool((item.get("on") or {}).get("on"))
            if item["type"] in ("room", "zone", "bridge_home"):
                group = next((s["rid"] for s in item.get("services", []) if s["rtype"] == "grouped_light"), None)
                if group:
                    self._name(targets, ALL if item["type"] == "bridge_home" else rooms[item["id"]], "grouped_light", group)
        for item in items:  # after the rooms: a room keeps the plain name when a light has the same one
            if item["type"] == "light":
                self._name(targets, item["metadata"]["name"], "light", item["id"])
            elif item["type"] == "scene":
                scenes[f"{rooms.get(item['group']['rid'], 'Home')}: {item['metadata']['name']}"] = item["id"]
                active[item["id"]] = (item.get("status") or {}).get("active", "inactive") != "inactive"
        self.state = {"targets": targets, "on": on, "scenes": scenes, "active": active}
        self.changed()

    @staticmethod
    def _name(targets: Dict[str, Tuple[str, str]], name: str, kind: str, rid: str) -> None:
        unique, n = name, 2
        while unique in targets:
            unique, n = f"{name} ({n})", n + 1
        targets[unique] = (kind, rid)

    def _merge(self, item: Dict[str, Any]) -> None:
        if item["id"] in self.state["on"] and "on" in item:
            self.state["on"][item["id"]] = bool(item["on"].get("on"))
        if item["id"] in self.state["active"] and "status" in item:
            self.state["active"][item["id"]] = item["status"].get("active", "inactive") != "inactive"

    def _target(self, action: Dict[str, Any]) -> Optional[Tuple[str, str]]:
        wanted = str(action.get("light") or "").strip().casefold() or ALL.casefold()
        return next((t for name, t in self.state.get("targets", {}).items() if name.casefold() == wanted), None)

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if action.get("op") == "scene":
            return self.state["active"].get(self.state["scenes"].get(action.get("scene"), ""))
        target = self._target(action)
        return self.state["on"].get(target[1]) if target else None

    async def options(self) -> Dict[str, List[str]]:
        return {"lights": list(self.state.get("targets", {})), "scenes": sorted(self.state.get("scenes", {}))}

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if self.bridge is None:
            raise IntegrationError("not connected")
        if op == "scene":
            scene = self.state["scenes"].get(a["scene"])
            if scene is None:
                return ActionResult(False, f"No scene called '{a['scene']}'")
            await self.bridge.put("scene", scene, {"recall": {"action": "active"}})
            return ActionResult(True, f"Scene: {a['scene']}")
        target = self._target(a)
        if target is None:
            return ActionResult(False, f"No light or room called '{a.get('light') or ALL}'")
        if op == "switch":
            on = mode_target(str(a.get("mode", "toggle")), self.is_active(a))
            await self.bridge.put(*target, {"on": {"on": on}})
            return ActionResult(True, f"Lights {'on' if on else 'off'}")
        if op == "set":
            change: Dict[str, Any] = {"on": {"on": True}}
            brightness, kelvin = number(a.get("brightness"), 1, 100), number(a.get("kelvin"), 2000, 6500)
            if brightness is not None:
                change["dimming"] = {"brightness": brightness}
            if str(a.get("color") or "").strip():
                change["color"] = to_xy(a["color"])
            elif kelvin is not None:
                change["color_temperature"] = {"mirek": max(153, min(500, round(1_000_000 / kelvin)))}
            await self.bridge.put(*target, change)
            return ActionResult(True, "Lights set")
        if op == "step":
            step = number(a.get("percent", 10), -100, 100) or 10
            await self.bridge.put(*target, {"dimming_delta": {"action": "up" if step > 0 else "down", "brightness_delta": abs(step)}})
            return ActionResult(True, f"Lights {'brighter' if step > 0 else 'dimmer'}")
        if op == "flash":
            seconds, color = number(a.get("seconds"), 1, 60) or 3, to_xy(str(a.get("color") or "#ff0000"))
            try:  # the bridge puts the lights back itself
                await self.bridge.put(*target, {"signaling": {"signal": "on_off_color", "duration": seconds * 1000, "colors": [color]}})
            except IntegrationError as exc:  # an older bridge, or a light without colors
                self.log.debug("signaling: %s", exc)
                await self.bridge.put(*target, {"alert": {"action": "breathe"}})
            return ActionResult(True, "Lights flashed")
        raise IntegrationError(f"unknown action {op}")
