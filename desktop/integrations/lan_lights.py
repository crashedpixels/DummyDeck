"""More lights on the home network: Nanoleaf, Govee and LIFX, each in its own language."""

from __future__ import annotations

import asyncio
import colorsys
import json
import socket
import struct
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from actions import ActionResult

from .base import MODE_PARAM, Field, IntegrationError, Op, Param, http_json
from .lights import BRIGHTNESS, LIGHT, LocalLights, number

PAIR_SECONDS = 60
ANSWER_SECONDS = 0.8
COLOR = Param("color", "Color, e.g. #ff8800 (empty: keep)", optional=True)
SWITCH = Op("Light on/off", [LIGHT, MODE_PARAM], stateful=True)
SET = Op("Set light", [LIGHT, COLOR, BRIGHTNESS])
ADDRESSES = Field("addresses", "Addresses", "", "text", "Leave empty to find them. Several: separate with commas")


def parse_rgb(value: Any) -> Optional[Tuple[int, int, int]]:
    text = str(value or "").strip().lstrip("#")
    if not text:
        return None
    try:
        if len(text) != 6:
            raise ValueError
        r, g, b = bytes.fromhex(text)
    except ValueError:
        raise ValueError("the color must look like #ff8800") from None
    return r, g, b


class ColorLights(LocalLights):
    """write() gets on, color (r, g, b) and brightness (1-100), each only when it should change."""

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op == "set":
            change: Dict[str, Any] = {"on": True}
            color, brightness = parse_rgb(a.get("color")), number(a.get("brightness"), 1, 100)
            if color is not None:
                change["color"] = color
            if brightness is not None:
                change["brightness"] = brightness
            return await self.change(a, "Light set", **change)
        return await super().execute_op(op, a)


class NanoleafIntegration(ColorLights):
    name = "nanoleaf"
    title = "Nanoleaf"
    description = "Nanoleaf light panels (Shapes, Canvas, Lines, Elements, Light Panels): on/off, color, brightness and your saved effects."
    service = "_nanoleafapi._tcp"
    default_port = 16021
    fields = [ADDRESSES]
    ops = {"switch": SWITCH, "set": SET, "effect": Op("Show effect", [LIGHT, Param("effect", "Effect (name)", options="effects")], stateful=True)}

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._pairing: Optional[asyncio.Task] = None

    @property
    def _tokens(self) -> Dict[str, str]:
        return dict(self.settings.get("tokens") or {})  # address -> key

    async def login(self) -> Dict[str, Any]:
        addresses = await self._find()
        if not addresses:
            raise IntegrationError("No Nanoleaf found on your network. Enter its address")
        if self._pairing is not None:
            self._pairing.cancel()
        await self.stop()
        self._pairing = asyncio.get_running_loop().create_task(self._pair(addresses))
        self.set_status("waiting", "Hold your Nanoleaf's power button for 5-7 seconds, until its lights flash")
        return {}

    async def _pair(self, addresses: List[str]) -> None:
        until = time.monotonic() + PAIR_SECONDS
        try:
            while time.monotonic() < until:
                for address in addresses:
                    host = address if ":" in address else f"{address}:{self.default_port}"
                    try:
                        status, data = await asyncio.to_thread(http_json, "POST", f"http://{host}/api/v1/new", None, None, None, 3)
                    except OSError:
                        continue
                    if status == 200 and isinstance(data, dict) and data.get("auth_token"):
                        self.save_settings(tokens={**self._tokens, address: str(data["auth_token"])})
                        self.start()
                        return
                await asyncio.sleep(1)
            self.set_status("needs setup", "No Nanoleaf answered in time; press Sign in again")
        except IntegrationError as exc:
            self.set_status("error", f"Pairing failed: {exc}")

    async def logout(self) -> None:
        self.save_settings(tokens={})
        await self.stop()
        self.start()

    def describe_extra(self) -> Dict[str, Any]:
        # With one still to pair, Sign in stays available
        return {"signed_in_as": "Nanoleaf" if self._tokens and all(a in self._tokens for a in self._addresses) else ""}

    async def stop(self) -> None:
        if self._pairing is not None and self._pairing is not asyncio.current_task():
            self._pairing.cancel()
        self._pairing = None
        await super().stop()

    def _path(self, address: str, path: str) -> str:
        return f"/api/v1/{self._tokens[address]}/{path}"

    async def _known(self, address: str) -> None:
        """The router may have given it another address: then one of the keys still fits."""
        if address in self._tokens:
            return
        for token in dict.fromkeys(self._tokens.values()):
            host = address if ":" in address else f"{address}:{self.default_port}"
            status, _ = await asyncio.to_thread(http_json, "GET", f"http://{host}/api/v1/{token}/state", None, None, None, 3)
            if status == 200:
                self.save_settings(tokens={**self._tokens, address: token})
                return
        raise IntegrationError("Press Sign in to connect your Nanoleaf")

    async def read(self, address: str) -> Dict[str, Any]:
        await self._known(address)
        data = await self.http("GET", address, self._path(address, ""))
        state, effects = data.get("state") or {}, data.get("effects") or {}
        return {"name": str(data.get("name") or address), "on": bool((state.get("on") or {}).get("value")),
                "effect": effects.get("select"), "effects": sorted(map(str, effects.get("effectsList") or []))}

    async def write(self, address: str, on: Optional[bool] = None, color: Any = None, brightness: Optional[int] = None, effect: str = "") -> None:
        if effect:
            await self.http("PUT", address, self._path(address, "effects"), {"select": effect})
            return
        body: Dict[str, Any] = {}
        if color is not None:
            hue, saturation, value = colorsys.rgb_to_hsv(*(c / 255 for c in color))
            body.update(hue={"value": round(hue * 360) % 360}, sat={"value": round(saturation * 100)})
            if brightness is None and value < 1:
                brightness = max(1, round(value * 100))
        if brightness is not None:
            body["brightness"] = {"value": brightness}
        if on is not None:
            body["on"] = {"value": on}  # it wants this one last
        await self.http("PUT", address, self._path(address, "state"), body)

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if action.get("op") != "effect":
            return super().is_active(action)
        lights = [self.state[a] for a in self._chosen(action) if action.get("effect") in self.state[a]["effects"]]
        return all(s["on"] and s["effect"] == action["effect"] for s in lights) if lights else None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op != "effect":
            return await super().execute_op(op, a)
        effect = str(a["effect"]).strip()
        have = [address for address in self._chosen(a) if effect in self.state[address]["effects"]]
        if not have:
            return ActionResult(False, f"No Nanoleaf has an effect called '{effect}'")
        results = [await self.change({"light": address}, f"Effect: {effect}", effect=effect) for address in have]
        return next((r for r in results if not r.ok), results[0])

    async def options(self) -> Dict[str, List[str]]:
        return {**await super().options(), "effects": sorted({e for s in self.state.values() for e in s["effects"]})}


class UdpLights(ColorLights):
    """Lights that talk in single packets, over one socket that stays open."""

    listen_port = 0

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._socket: Optional[asyncio.DatagramTransport] = None
        self._waiting: Dict[Tuple[str, str], asyncio.Future] = {}  # (address, kind of answer)

    def received(self, data: bytes, address: str) -> None:
        raise NotImplementedError

    async def cleanup(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    async def session(self) -> None:
        light = self

        class Answers(asyncio.DatagramProtocol):
            def datagram_received(self, data: bytes, addr: Any) -> None:
                try:
                    light.received(data, addr[0])
                except (ValueError, KeyError, TypeError, struct.error):
                    pass  # not from a light

            def error_received(self, exc: Exception) -> None:
                pass

        try:
            self._socket, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                Answers, ("0.0.0.0", self.listen_port), family=socket.AF_INET, allow_broadcast=True)
        except OSError as exc:
            raise IntegrationError(f"Another program uses port {self.listen_port} already: {exc.strerror}") from None
        await super().session()

    def send(self, data: bytes, address: str, port: int) -> None:
        if self._socket is None:
            raise ConnectionError("not connected")
        self._socket.sendto(data, (address, port))

    def answered(self, address: str, kind: str, value: Any) -> None:
        waiting = self._waiting.get((address, kind))
        if waiting is not None and not waiting.done():
            waiting.set_result(value)

    async def ask(self, address: str, kind: str, send: Callable[[], None]) -> Any:
        """Send, and wait for the answer. Packets can get lost, so try again."""
        for _ in range(3):
            future = self._waiting[(address, kind)] = asyncio.get_running_loop().create_future()
            try:
                send()
                return await asyncio.wait_for(future, ANSWER_SECONDS)
            except asyncio.TimeoutError:
                pass
            finally:
                self._waiting.pop((address, kind), None)
        raise ConnectionError("no answer")

    async def _find(self) -> List[str]:
        typed = str(self.settings.get("addresses") or "").replace(",", " ").split()
        return [a.partition("//")[2] or a for a in typed] or await self.search()

    async def search(self) -> List[str]:
        raise NotImplementedError


class GoveeIntegration(UdpLights):
    name = "govee"
    title = "Govee"
    description = "Govee lights with LAN Control: on/off, color and brightness. Switch on LAN Control for each light in the Govee Home app first."
    fields = [ADDRESSES]
    ops = {"switch": SWITCH, "set": SET}
    listen_port = 4002  # where the lights send their answers
    scan_target = ("239.255.255.250", 4001)
    control_port = 4003

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._seen: Dict[str, str] = {}  # address -> name

    @staticmethod
    def _message(cmd: str, **data: Any) -> bytes:
        return json.dumps({"msg": {"cmd": cmd, "data": data}}).encode()

    def received(self, data: bytes, address: str) -> None:
        msg = json.loads(data)["msg"]
        if msg["cmd"] == "scan":
            info = msg["data"]
            # Govee doesn't tell the name from its app: the model and the end of its hardware address tell them apart
            self._seen[str(info.get("ip") or address)] = f"{info.get('sku') or 'Govee'} {str(info.get('device') or '').replace(':', '')[-4:]}".strip()
        elif msg["cmd"] == "devStatus":
            self.answered(address, "status", msg["data"])

    async def search(self) -> List[str]:
        for _ in range(2):
            self.send(self._message("scan", account_topic="reserve"), *self.scan_target)
            await asyncio.sleep(ANSWER_SECONDS)
        return list(self._seen)

    async def session(self) -> None:
        self._seen = {}
        try:
            await super().session()
        except IntegrationError as exc:
            if "No light" in str(exc):
                raise IntegrationError("No Govee light answered. Switch on LAN Control in the Govee Home app (the light's settings), or enter its address") from None
            raise

    async def read(self, address: str) -> Dict[str, Any]:
        status = await self.ask(address, "status", lambda: self.send(self._message("devStatus"), address, self.control_port))
        return {"name": self._seen.get(address, address), "on": bool(status["onOff"])}

    async def write(self, address: str, on: Optional[bool] = None, color: Any = None, brightness: Optional[int] = None) -> None:
        messages = []
        if on is not None:
            messages.append(self._message("turn", value=int(on)))
        if color is not None:
            messages.append(self._message("colorwc", color=dict(zip("rgb", color)), colorTemInKelvin=0))
        if brightness is not None:
            messages.append(self._message("brightness", value=brightness))
        for message in messages:
            self.send(message, address, self.control_port)
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.2)  # or it still reports how it was


class LIFXIntegration(UdpLights):
    name = "lifx"
    title = "LIFX"
    description = "LIFX bulbs and strips: on/off, color and brightness."
    fields = [ADDRESSES]
    ops = {"switch": SWITCH, "set": SET}
    port = 56700
    scan_address = "255.255.255.255"
    FADE_MS = 300
    SOURCE = 0x44444B31  # any number but 0: the lights then answer only us

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._seen: List[str] = []

    def _packet(self, kind: int, payload: bytes = b"") -> bytes:
        # size, protocol 1024 + addressable + "for whoever gets this", source; target; no confirmation; message type
        return struct.pack("<HHI8s6sBBQHH", 36 + len(payload), 0x3400, self.SOURCE, bytes(8), bytes(6), 0, 0, 0, kind, 0) + payload

    def received(self, data: bytes, address: str) -> None:
        size, _, source = struct.unpack_from("<HHI", data)
        if size != len(data) or source != self.SOURCE:
            return
        kind = struct.unpack_from("<H", data, 32)[0]
        if kind == 3 and address not in self._seen:
            self._seen.append(address)
        elif kind == 107:
            hue, saturation, brightness, kelvin, _, power, label = struct.unpack_from("<HHHHHH32s", data, 36)
            self.answered(address, "light", {"color": (hue, saturation, brightness, kelvin), "on": power > 0,
                                             "name": label.split(b"\0")[0].decode("utf-8", "replace") or address})

    async def search(self) -> List[str]:
        for _ in range(2):
            self.send(self._packet(2), self.scan_address, self.port)
            await asyncio.sleep(ANSWER_SECONDS)
        return list(self._seen)

    async def read(self, address: str) -> Dict[str, Any]:
        return await self.ask(address, "light", lambda: self.send(self._packet(101), address, self.port))

    async def write(self, address: str, on: Optional[bool] = None, color: Any = None, brightness: Optional[int] = None) -> None:
        if color is not None or brightness is not None:
            hue, saturation, value, kelvin = self.state[address]["color"]
            if color is not None:
                h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in color))
                hue, saturation = round(h * 65535), round(s * 65535)
                if brightness is None and v < 1:
                    value = round(v * 65535)
            if brightness is not None:
                value = round(brightness * 655.35)
            self.send(self._packet(102, struct.pack("<BHHHHI", 0, hue, saturation, value, kelvin or 3500, self.FADE_MS)), address, self.port)
            await asyncio.sleep(0.05)
        if on is not None:
            self.send(self._packet(117, struct.pack("<HI", 65535 if on else 0, self.FADE_MS)), address, self.port)
        await asyncio.sleep(0.1)
