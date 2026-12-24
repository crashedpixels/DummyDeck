"""This Linux PC itself: lock, sleep, stay awake, Do Not Disturb, the power profile, batteries, and how hot and busy it is."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import sys
from typing import Any, Dict, List, Optional, Tuple

import dbusproto
from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, mode_target
from .music import english
from .sensors import Sensors

PROPERTIES = "org.freedesktop.DBus.Properties"
LOGIN = ("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")
SESSION = ("org.freedesktop.login1", "/org/freedesktop/login1/session/auto", "org.freedesktop.login1.Session")
SCREENSAVER = ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver")
NOTIFICATIONS = ("org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications")
GNOME_BANNERS = ("org.gnome.desktop.notifications", "show-banners")
# The power profile service, under its name of today and its earlier one
POWER = [
    ("org.freedesktop.UPower.PowerProfiles", "/org/freedesktop/UPower/PowerProfiles"),
    ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles"),
]
UPOWER = ("org.freedesktop.UPower", "/org/freedesktop/UPower", "org.freedesktop.UPower")
DEVICE = "org.freedesktop.UPower.Device"
DEVICES = "/org/freedesktop/UPower/devices/"
LOW_BATTERY = 20
SENSOR_SECONDS = 2.0
HEAT = {"Processor": "cpu:temp", "Graphics card": "gpu:temp"}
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
    description = "Lock the screen, sleep, keep the screen on, Do Not Disturb, choose the power profile, and see temperatures, how busy the PC is, and the battery of your headset, mouse or keyboard. Linux only, nothing to set up."
    fields = [Field("dnd_live", "Do Not Disturb while live", False, "checkbox", "Hides desktop notifications while you stream, as seen by OBS or Twitch. KDE Plasma and GNOME.")]
    on_by_default = sys.platform.startswith("linux")
    ops = {
        "lock": Op("Lock the screen"),
        "sleep": Op("Sleep"),
        "awake": Op("Keep the screen on", [MODE_PARAM], stateful=True),
        "dnd": Op("Do Not Disturb", [MODE_PARAM], stateful=True),
        "heat": Op("Temperature (lights up when hot)", [Param("part", "Part", choices=list(HEAT), default="Processor"), Param("limit", "Hot from °C", kind="number", default=85)], stateful=True),
        "power": Op("Power profile", [Param("profile", "Profile", choices=list(PROFILES), default="performance")], stateful=True),
        "battery": Op("Battery of a headset, mouse, ... (lights up when low)", [Param("device", "Device", options="devices")], stateful=True),
    }
    LOAD = {"cpu": "Processor use", "cpu:temp": "Processor temperature", "gpu": "Graphics card use", "gpu:temp": "Graphics card temperature", "ram": "Memory use"}
    live = {**LOAD, "battery:device_name": "Battery of a connected device"}
    triggers = {"dnd": "Do Not Disturb is on"}

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._system: Optional[dbusproto.Bus] = None
        self._session: Optional[dbusproto.Bus] = None
        self._power: Optional[Tuple[str, str]] = None
        self._cookie: Optional[int] = None  # from the desktop, to let the screen turn off again
        self._quiet: Optional[dbusproto.Bus] = None  # KDE keeps notifications away while this is open
        self._gnome_quiet = False
        self._was_live = False
        self._sensors = Sensors()
        self._sensor_task: Optional[asyncio.Task] = None

    async def cleanup(self) -> None:
        if self._sensor_task is not None:
            self._sensor_task.cancel()
            self._sensor_task = None
        self._sensors.close()
        if self._gnome_quiet:
            await self._gnome_banners(True)
        buses = [self._system, self._session, self._quiet]
        self._system = self._session = self._quiet = self._power = self._cookie = None
        self._was_live = False
        for bus in buses:
            if bus is not None:
                await bus.close()  # this also ends "keep the screen on" and Do Not Disturb

    async def session(self) -> None:
        if not sys.platform.startswith("linux"):
            raise IntegrationError("This only works on Linux")
        self._system = bus = await dbusproto.Bus.connect(system=True)
        self.state = {"awake": False, "dnd": False, "profile": "", "batteries": {}, "load": {}}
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
        self._sensor_task = asyncio.get_running_loop().create_task(self._watch_sensors())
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

    async def _watch_sensors(self) -> None:
        while True:
            try:
                load = await asyncio.to_thread(self._sensors.read)
                if load != self.state.get("load"):
                    self.state["load"] = load
                    self.changed()
                await self._follow_stream()
            except (OSError, ValueError, dbusproto.DBusError, IntegrationError, asyncio.TimeoutError) as exc:
                self.log.debug("%s", exc)
            await asyncio.sleep(SENSOR_SECONDS)

    async def _follow_stream(self) -> None:
        live = self.manager.is_live()
        if live == self._was_live:
            return
        self._was_live = live
        if self.settings.get("dnd_live") and live != self.state["dnd"]:  # it can still be switched by hand while live
            res = await self._do_not_disturb(live)
            self.log.info("%s", res.message)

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
            self.live = {**self.LOAD, **{token(n): f"Battery of {n}" for n in sorted(names)}}
        self.changed()

    def _battery(self, name: Any) -> Optional[Dict[str, Any]]:
        wanted = token(str(name or "")).casefold()
        return next((b for b in self.state.get("batteries", {}).values() if token(b["name"]).casefold() == wanted), None)

    def live_value(self, name: str) -> Optional[str]:
        if name in self.LOAD:
            value = self.state.get("load", {}).get(name)
            return None if value is None else f"{value}{'°' if name.endswith(':temp') else '%'}"
        found = self._battery(name.partition(":")[2])
        return found and f"{found['percent']}%" + (" ⚡" if found["charging"] else "")

    async def options(self) -> Dict[str, List[str]]:
        return {"devices": sorted({b["name"] for b in self.state.get("batteries", {}).values()}, key=str.casefold)}

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if action.get("op") in ("awake", "dnd"):
            return self.state.get(action["op"])
        if action.get("op") == "heat":
            heat = self._heat(action)
            return None if heat is None else heat >= float(action.get("limit") or 85)
        if action.get("op") == "power" and self.state.get("profile"):
            return self.state["profile"] == action.get("profile", "performance")
        if action.get("op") == "battery":
            found = self._battery(action.get("device"))
            return None if found is None else not found["charging"] and found["percent"] <= LOW_BATTERY
        return None

    def _heat(self, a: Dict[str, Any]) -> Optional[int]:
        return self.state.get("load", {}).get(HEAT.get(str(a.get("part") or "Processor"), ""))

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        assert self._system is not None
        if op == "heat":
            heat, part = self._heat(a), str(a.get("part") or "Processor")
            return ActionResult(False, f"This PC doesn't report its {part.lower()}'s temperature") if heat is None else ActionResult(True, f"{part}: {heat} °C")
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
            if op == "dnd":
                return await self._do_not_disturb(mode_target(str(a.get("mode", "toggle")), self.state.get("dnd")))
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

    async def _do_not_disturb(self, on: bool) -> ActionResult:
        if on and not self.state["dnd"]:
            bus = await dbusproto.Bus.connect()
            try:
                # KDE's own addition. It ends when the connection closes, so a crash can't leave notifications off
                await bus.call(*NOTIFICATIONS, "Inhibit", "ssa{sv}", "dummydeck", "Switched on in DummyDeck", {})
                self._quiet, bus = bus, None
            except dbusproto.DBusError:
                if not await self._gnome_banners(False):
                    return ActionResult(False, "Do Not Disturb only works in KDE Plasma and GNOME")
            finally:
                if bus is not None:
                    await bus.close()
        elif not on and self.state["dnd"]:
            quiet, self._quiet = self._quiet, None
            if quiet is not None:
                await quiet.close()
            elif self._gnome_quiet:
                await self._gnome_banners(True)
        self.state["dnd"] = on
        self.changed()
        return ActionResult(True, "Do Not Disturb is on" if on else "Notifications show again")

    async def _gnome_banners(self, show: bool) -> bool:
        """GNOME has no D-Bus call for it, but its settings tool. False if this isn't GNOME."""
        async def gsettings(*arguments: str) -> str:
            proc = await asyncio.create_subprocess_exec("gsettings", *arguments, env=english(), stdin=asyncio.subprocess.DEVNULL,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            return (await proc.communicate())[0].decode(errors="replace").strip()

        if not shutil.which("gsettings") or "GNOME" not in os.environ.get("XDG_CURRENT_DESKTOP", ""):
            return False
        if show or await gsettings("get", *GNOME_BANNERS) == "true":
            await gsettings("set", *GNOME_BANNERS, "true" if show else "false")
            self._gnome_quiet = not show  # only put back what we changed
        return True
