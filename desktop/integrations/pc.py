"""This Linux PC itself, over D-Bus: lock, sleep, stay awake, the power profile, and the batteries of what's connected."""

from __future__ import annotations

import asyncio
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

import dbusproto
from actions import ActionResult

from .base import MODE_PARAM, Integration, IntegrationError, Op, Param, mode_target

PROPERTIES = "org.freedesktop.DBus.Properties"
LOGIN = ("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")
SESSION = ("org.freedesktop.login1", "/org/freedesktop/login1/session/auto", "org.freedesktop.login1.Session")
SCREENSAVER = ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver")
# The power profile service, under its name of today and its earlier one
POWER = [
    ("org.freedesktop.UPower.PowerProfiles", "/org/freedesktop/UPower/PowerProfiles"),
    ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles"),
]
UPOWER = ("org.freedesktop.UPower", "/org/freedesktop/UPower", "org.freedesktop.UPower")
DEVICE = "org.freedesktop.UPower.Device"
DEVICES = "/org/freedesktop/UPower/devices/"
LOW_BATTERY = 20
KINDS = {2: "Battery", 3: "UPS", 5: "Mouse", 6: "Keyboard", 8: "Phone", 9: "Media player", 10: "Tablet", 12: "Controller",
         13: "Pen", 14: "Touchpad", 17: "Headset", 18: "Speakers", 19: "Headphones"}  # UPower's numbers
PROFILES = {"power-saver": "Power saver", "balanced": "Balanced", "performance": "Performance"}


def battery(device: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What pads show of a device, None if it has no battery."""
    kind = device.get("Type", 0)
    if kind in (0, 1) or not device.get("IsPresent", True):  # unknown, or the charger itself
        return None
    laptop = kind == 2 and device.get("PowerSupply")
    name = "This PC" if laptop else str(device.get("Model") or "").strip() or KINDS.get(kind, "Battery")
    return {"name": name, "percent": round(device.get("Percentage") or 0), "charging": device.get("State") in (1, 4, 5)}


def token(name: str) -> str:
    """The device in live text: {battery:Pro_X_Wireless}"""
    return "battery:" + re.sub(r"\W+", "_", name).strip("_")


class PCIntegration(Integration):
    name = "pc"
    title = "This PC"
    description = "Lock the screen, sleep, keep the screen on, choose the power profile, and see the battery of your headset, mouse or keyboard. Linux only, nothing to set up."
    on_by_default = sys.platform.startswith("linux")
    ops = {
        "lock": Op("Lock the screen"),
        "sleep": Op("Sleep"),
        "awake": Op("Keep the screen on", [MODE_PARAM], stateful=True),
        "power": Op("Power profile", [Param("profile", "Profile", choices=list(PROFILES), default="performance")], stateful=True),
        "battery": Op("Battery of a headset, mouse, ... (lights up when low)", [Param("device", "Device", options="devices")], stateful=True),
    }
    live = {"battery:device_name": "Battery of a connected device"}

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._system: Optional[dbusproto.Bus] = None
        self._session: Optional[dbusproto.Bus] = None
        self._power: Optional[Tuple[str, str]] = None
        self._cookie: Optional[int] = None  # from the desktop, to let the screen turn off again

    async def cleanup(self) -> None:
        buses = [self._system, self._session]
        self._system = self._session = self._power = self._cookie = None
        for bus in buses:
            if bus is not None:
                await bus.close()  # this also ends "keep the screen on"

    async def session(self) -> None:
        if not sys.platform.startswith("linux"):
            raise IntegrationError("This only works on Linux")
        self._system = bus = await dbusproto.Bus.connect(system=True)
        self.state = {"awake": False, "profile": "", "batteries": {}}
        for name, path in POWER:
            await bus.match(f"type='signal',sender='{name}',path='{path}',interface='{PROPERTIES}',member='PropertiesChanged'")
            try:
                self.state["profile"] = (await bus.call(name, path, PROPERTIES, "Get", "ss", name, "ActiveProfile"))[0]
                self._power = (name, path)
                break
            except (dbusproto.DBusError, asyncio.TimeoutError) as exc:
                self.log.debug("%s: %s", name, exc)
        await bus.match(f"type='signal',sender='{UPOWER[0]}',path_namespace='{UPOWER[1]}'")
        await self._read_batteries()
        self.set_status("connected")
        self.changed()
        while (msg := await bus.signals.get()) is not None:
            if msg.fields.get("member") == "PropertiesChanged" and self._power and msg.body[0] == self._power[0]:
                profile = msg.body[1].get("ActiveProfile")
                if profile and profile != self.state["profile"]:
                    self.state["profile"] = profile
                    self.changed()
            elif str(msg.fields.get("path", "")).startswith(DEVICES) and msg.fields["path"] in self.state["batteries"]:
                await self._read_battery(msg.fields["path"])
                self._batteries_changed()
            elif msg.fields.get("member") in ("DeviceAdded", "DeviceRemoved"):
                await self._read_batteries()
        raise ConnectionError("the system bus closed the connection")

    async def _read_battery(self, path: str) -> None:
        assert self._system is not None
        try:
            found = battery((await self._system.call(UPOWER[0], path, PROPERTIES, "GetAll", "s", DEVICE))[0])
        except (dbusproto.DBusError, asyncio.TimeoutError):
            found = None  # just gone
        if found is None:
            self.state["batteries"].pop(path, None)
        else:
            self.state["batteries"][path] = found

    async def _read_batteries(self) -> None:
        assert self._system is not None
        try:
            paths = (await self._system.call(*UPOWER, "EnumerateDevices"))[0]
        except (dbusproto.DBusError, asyncio.TimeoutError) as exc:
            self.log.debug("no battery information: %s", exc)
            return
        for path in set(self.state["batteries"]) - set(paths):
            del self.state["batteries"][path]
        for path in paths:
            await self._read_battery(path)
        self._batteries_changed()

    def _batteries_changed(self) -> None:
        names = {b["name"] for b in self.state["batteries"].values()}
        if names:  # else keep offering what was there
            self.live = {token(n): f"Battery of {n}" for n in sorted(names)}
        self.changed()

    def _battery(self, name: Any) -> Optional[Dict[str, Any]]:
        wanted = token(str(name or "")).casefold()
        return next((b for b in self.state.get("batteries", {}).values() if token(b["name"]).casefold() == wanted), None)

    def live_value(self, name: str) -> Optional[str]:
        found = self._battery(name.partition(":")[2])
        return found and f"{found['percent']}%" + (" ⚡" if found["charging"] else "")

    async def options(self) -> Dict[str, List[str]]:
        return {"devices": sorted({b["name"] for b in self.state.get("batteries", {}).values()}, key=str.casefold)}

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if action.get("op") == "awake":
            return self.state.get("awake")
        if action.get("op") == "power" and self.state.get("profile"):
            return self.state["profile"] == action.get("profile", "performance")
        if action.get("op") == "battery":
            found = self._battery(action.get("device"))
            return None if found is None else not found["charging"] and found["percent"] <= LOW_BATTERY
        return None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        assert self._system is not None
        if op == "battery":
            found = self._battery(a["device"])
            if found is None:
                return ActionResult(False, f"{a['device']} isn't connected, or doesn't report its battery")
            return ActionResult(True, f"{found['name']}: {found['percent']}%" + (", charging" if found["charging"] else ""))
        try:
            if op == "lock":
                await self._system.call(*SESSION, "Lock")
                return ActionResult(True, "Locked")
            if op == "sleep":
                await self._system.call(*LOGIN, "Suspend", "b", False)
                return ActionResult(True, "Going to sleep")
            if op == "awake":
                return await self._keep_awake(mode_target(str(a.get("mode", "toggle")), self.state.get("awake")))
            if self._power is None:
                return ActionResult(False, "This PC has no power profiles")
            profile = str(a.get("profile", "performance"))
            name, path = self._power
            await self._system.call(name, path, PROPERTIES, "Set", "ssv", name, "ActiveProfile", ("s", profile))
        except dbusproto.DBusError as exc:
            return ActionResult(False, f"The PC refused: {exc}")
        self.state["profile"] = profile
        self.changed()
        return ActionResult(True, f"Power profile: {PROFILES.get(profile, profile)}")

    async def _keep_awake(self, on: bool) -> ActionResult:
        if on and self._cookie is None:
            if self._session is not None:
                await self._session.close()
            # The desktop forgets this when the connection closes, so a crash can't leave the screen on
            self._session = await dbusproto.Bus.connect()
            self._cookie = (await self._session.call(*SCREENSAVER, "Inhibit", "ss", "DummyDeck", "Switched on from a pad"))[0]
        elif not on and self._cookie is not None and self._session is not None:
            session, self._session, self._cookie = self._session, None, None
            await session.close()
        self.state["awake"] = on
        self.changed()
        return ActionResult(True, "The screen stays on" if on else "The screen can turn off again")
