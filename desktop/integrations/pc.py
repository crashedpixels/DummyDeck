"""This Linux PC itself, over D-Bus: lock, sleep, stay awake and the power profile."""

from __future__ import annotations

import asyncio
import sys
from typing import Any, Dict, Optional, Tuple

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
PROFILES = {"power-saver": "Power saver", "balanced": "Balanced", "performance": "Performance"}


class PCIntegration(Integration):
    name = "pc"
    title = "This PC"
    description = "Lock the screen, sleep, keep the screen on and choose the power profile. Linux only, nothing to set up."
    on_by_default = sys.platform.startswith("linux")
    ops = {
        "lock": Op("Lock the screen"),
        "sleep": Op("Sleep"),
        "awake": Op("Keep the screen on", [MODE_PARAM], stateful=True),
        "power": Op("Power profile", [Param("profile", "Profile", choices=list(PROFILES), default="performance")], stateful=True),
    }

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
        self.state = {"awake": False, "profile": ""}
        for name, path in POWER:
            await bus.match(f"type='signal',sender='{name}',path='{path}',interface='{PROPERTIES}',member='PropertiesChanged'")
            try:
                self.state["profile"] = (await bus.call(name, path, PROPERTIES, "Get", "ss", name, "ActiveProfile"))[0]
                self._power = (name, path)
                break
            except (dbusproto.DBusError, asyncio.TimeoutError) as exc:
                self.log.debug("%s: %s", name, exc)
        self.set_status("connected")
        self.changed()
        while (msg := await bus.signals.get()) is not None:
            if msg.fields.get("member") == "PropertiesChanged" and self._power and msg.body[0] == self._power[0]:
                profile = msg.body[1].get("ActiveProfile")
                if profile and profile != self.state["profile"]:
                    self.state["profile"] = profile
                    self.changed()
        raise ConnectionError("the system bus closed the connection")

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if action.get("op") == "awake":
            return self.state.get("awake")
        if action.get("op") == "power" and self.state.get("profile"):
            return self.state["profile"] == action.get("profile", "performance")
        return None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        assert self._system is not None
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
