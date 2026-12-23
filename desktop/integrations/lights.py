"""Lights on the home network that DummyDeck controls directly: Elgato Key Lights and WLED strips.

Both answer plain HTTP on the light itself, without an account. Lights are found with a multicast DNS question.
"""

from __future__ import annotations

import asyncio
import socket
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, http_json, mode_target

MDNS = ("224.0.0.251", 5353)
POLL_SECONDS = 3
SEARCH_EVERY = 20  # polls
LIGHT = Param("light", "Light (empty: all)", options="lights", optional=True)
BRIGHTNESS = Param("brightness", "Brightness 1-100 (empty: keep)", kind="number", optional=True)


async def find_devices(service: str, wait: float = 1.5, target: Tuple[str, int] = MDNS) -> List[str]:
    """Addresses of the devices that offer e.g. "_wled._tcp"."""
    name = b"".join(bytes([len(part)]) + part.encode() for part in (*service.split("."), "local")) + b"\0"
    # One question for PTR records, asking for the answer to be sent straight back to us
    question = bytes([0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0]) + name + bytes([0, 12, 0x80, 1])
    found: List[str] = []

    class Answers(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr: Any) -> None:
            if data[2:3] and data[2] & 0x80 and name[:-1].lower() in data.lower() and addr[0] not in found:
                found.append(addr[0])

        def error_received(self, exc: Exception) -> None:
            pass

    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(Answers, ("0.0.0.0", 0), family=socket.AF_INET)
    try:
        for _ in range(2):  # the first one may get lost
            transport.sendto(question, target)
            await asyncio.sleep(wait / 2)
    finally:
        transport.close()
    return found


def number(value: Any, low: int, high: int) -> Optional[int]:
    """A pad's number within its limits, None when left empty."""
    text = str(value if value is not None else "").strip()
    return max(low, min(high, round(float(text)))) if text else None


class LocalLights(Integration):
    """state: address -> {"name", "on", ...}, holding only the lights that answer."""

    service = ""
    default_port = 80

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._addresses: List[str] = []

    # Per make
    async def read(self, address: str) -> Dict[str, Any]:
        raise NotImplementedError

    async def write(self, address: str, **change: Any) -> None:
        raise NotImplementedError

    async def http(self, method: str, address: str, path: str, body: Any = None) -> Any:
        host = address if ":" in address else f"{address}:{self.default_port}"
        status, data = await asyncio.to_thread(http_json, method, f"http://{host}{path}", body, None, None, 3)
        if status >= 400 or (method == "GET" and not isinstance(data, dict)):
            raise IntegrationError(f"{address} answered unexpectedly (HTTP {status})")
        return data

    async def _find(self) -> List[str]:
        typed = str(self.settings.get("addresses") or "").replace(",", " ").split()
        if typed:
            return [urllib.parse.urlsplit(a if "//" in a else "//" + a).netloc for a in typed]
        return await find_devices(self.service)

    async def session(self) -> None:
        self._addresses = await self._find()
        if not self._addresses:
            raise IntegrationError("No light found on your network. Enter its address")
        polls = 0
        while True:
            errors = await self._refresh()
            if not self.state:
                raise errors[0]
            missing = [a for a in self._addresses if a not in self.state]
            self.set_status("connected", f"No answer from {', '.join(missing)}" if missing else "")
            await asyncio.sleep(POLL_SECONDS)
            polls += 1
            if polls % SEARCH_EVERY == 0 and not self.settings.get("addresses"):
                self._addresses += [a for a in await self._find() if a not in self._addresses]

    async def _refresh(self) -> List[BaseException]:
        """Read every light. Returns what went wrong."""
        results = await asyncio.gather(*(self.read(a) for a in self._addresses), return_exceptions=True)
        new = {a: r for a, r in zip(self._addresses, results) if isinstance(r, dict)}
        if new != self.state:
            self.state = new
            self.changed()
        return [r for r in results if isinstance(r, BaseException)]

    def _chosen(self, action: Dict[str, Any]) -> List[str]:
        wanted = str(action.get("light") or "").strip().casefold()
        return [a for a, s in self.state.items() if not wanted or wanted in (a.casefold(), s["name"].casefold())]

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        lights = self._chosen(action)
        return any(self.state[a]["on"] for a in lights) if lights else None

    async def change(self, action: Dict[str, Any], message: str, **change: Any) -> ActionResult:
        lights = self._chosen(action)
        if not lights:
            return ActionResult(False, f"No light called '{action.get('light')}' answers")
        results = await asyncio.gather(*(self.write(a, **change) for a in lights), return_exceptions=True)
        await self._refresh()  # pads light up without waiting for the next poll
        for address, result in zip(lights, results):
            if isinstance(result, BaseException):
                return ActionResult(False, f"{address}: {self._describe(result)}")
        return ActionResult(True, message)

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op == "switch":
            on = mode_target(str(a.get("mode", "toggle")), self.is_active(a))
            return await self.change(a, f"Light {'on' if on else 'off'}", on=on)
        raise IntegrationError(f"unknown action {op}")

    async def options(self) -> Dict[str, List[str]]:
        names = [s["name"] for s in self.state.values()]
        # Two lights with the same name are told apart by address
        return {"lights": sorted(s["name"] if names.count(s["name"]) == 1 else a for a, s in self.state.items())}


class KeyLightIntegration(LocalLights):
    name = "keylight"
    title = "Elgato Key Light"
    description = "Key Light, Key Light Air, Mini, Neo and Ring Light on your Wi-Fi: on/off, brightness and warmth."
    service = "_elg._tcp"
    default_port = 9123
    fields = [Field("addresses", "Addresses", "", "text", "Leave empty to find them. Several: separate with commas")]
    ops = {
        "switch": Op("Light on/off", [LIGHT, MODE_PARAM], stateful=True),
        "set": Op("Set light", [LIGHT, BRIGHTNESS, Param("kelvin", "Warmth 2900 (warm) - 7000 (cool), empty: keep", kind="number", optional=True)]),
        "step": Op("Brighter/dimmer", [LIGHT, Param("percent", "Change in percent, e.g. 10 or -10", kind="number", default=10)]),
    }

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._names: Dict[str, str] = {}

    async def read(self, address: str) -> Dict[str, Any]:
        if address not in self._names:
            info = await self.http("GET", address, "/elgato/accessory-info")
            self._names[address] = str(info.get("displayName") or info.get("productName") or address)
        light = ((await self.http("GET", address, "/elgato/lights")).get("lights") or [{}])[0]
        return {"name": self._names[address], "on": bool(light.get("on")), "brightness": light.get("brightness", 0)}

    async def write(self, address: str, step: int = 0, **change: Any) -> None:
        if step:
            change["brightness"] = max(3, min(100, self.state[address]["brightness"] + step))
        light = {k: int(v) for k, v in change.items()}
        await self.http("PUT", address, "/elgato/lights", {"numberOfLights": 1, "lights": [light]})

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op == "set":
            change: Dict[str, Any] = {"on": True}
            brightness, kelvin = number(a.get("brightness"), 1, 100), number(a.get("kelvin"), 2900, 7000)
            if brightness is not None:
                change["brightness"] = max(3, brightness)  # the lights' own minimum
            if kelvin is not None:
                change["temperature"] = max(143, min(344, round(1_000_000 / kelvin)))
            return await self.change(a, "Light set", **change)
        if op == "step":
            step = number(a.get("percent", 10), -100, 100) or 10
            return await self.change(a, f"Light {'brighter' if step > 0 else 'dimmer'}", step=step)
        return await super().execute_op(op, a)


class WLEDIntegration(LocalLights):
    name = "wled"
    title = "WLED"
    description = "LED strips and lamps running WLED: on/off, color, brightness and your saved presets."
    service = "_wled._tcp"
    fields = [Field("addresses", "Addresses", "", "text", "Leave empty to find them. Several: separate with commas")]
    ops = {
        "switch": Op("Light on/off", [LIGHT, MODE_PARAM], stateful=True),
        "set": Op("Set light", [LIGHT, Param("color", "Color, e.g. #ff8800 (empty: keep)", optional=True), BRIGHTNESS]),
        "preset": Op("Load preset", [LIGHT, Param("preset", "Preset (name)", options="presets")], stateful=True),
    }

    async def read(self, address: str) -> Dict[str, Any]:
        data = await self.http("GET", address, "/json/si")
        state, info = data.get("state") or {}, data.get("info") or {}
        saved = info.get("fs", {}).get("pmt")  # when the presets were last changed
        old = self.state.get(address)
        if old is not None and old["saved"] == saved:
            presets = old["presets"]
        else:
            presets = {str(p["n"]): int(i) for i, p in (await self.http("GET", address, "/presets.json")).items()
                       if isinstance(p, dict) and p.get("n")}
        return {"name": str(info.get("name") or address), "on": bool(state.get("on")), "preset": state.get("ps", -1),
                "presets": presets, "saved": saved}

    async def write(self, address: str, preset: str = "", color: Optional[List[int]] = None, **change: Any) -> None:
        if preset:
            if preset not in self.state[address]["presets"]:
                raise IntegrationError(f"no preset called '{preset}'")
            change["ps"] = self.state[address]["presets"][preset]
        if color:
            # Every selected part of the strip, in one solid color
            change["seg"] = {"col": [color], "fx": 0}
        await self.http("POST", address, "/json/state", change)

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if action.get("op") != "preset":
            return super().is_active(action)
        wanted = str(action.get("preset") or "").strip()
        lights = [self.state[a] for a in self._chosen(action) if wanted in self.state[a]["presets"]]
        return all(s["on"] and s["preset"] == s["presets"][wanted] for s in lights) if lights else None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op == "set":
            change: Dict[str, Any] = {"on": True}
            color, brightness = str(a.get("color") or "").strip().lstrip("#"), number(a.get("brightness"), 1, 100)
            if color:
                if len(color) != 6:
                    raise ValueError("the color must look like #ff8800")
                change["color"] = list(bytes.fromhex(color))
            if brightness is not None:
                change["bri"] = max(1, round(brightness * 2.55))
            return await self.change(a, "Light set", **change)
        if op == "preset":
            preset = str(a["preset"]).strip()
            if not str(a.get("light") or "").strip():  # all lights: those that have it
                have = [address for address, s in self.state.items() if preset in s["presets"]]
                if len(have) == 1:
                    a = {**a, "light": have[0]}
            return await self.change(a, f"Preset: {preset}", preset=preset)
        return await super().execute_op(op, a)

    async def options(self) -> Dict[str, List[str]]:
        return {**await super().options(), "presets": sorted({p for s in self.state.values() for p in s["presets"]})}
