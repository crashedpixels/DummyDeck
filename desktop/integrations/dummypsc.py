"""DummyPSC (DummyController): the PlayStation controller daemon's local HTTP API, default port 8741."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Dict, Optional

from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, http_json, mode_target

POLL_SECONDS = 2.0
COMBO_WAIT_SECONDS = 25  # how long it holds the answer until a combination is pressed
FLASH_MAX_SECONDS = 60.0

# op -> (its setting, whether "on" means the setting is true, name in messages)
SWITCHES = {
    "rumble": ("suppress_rumble", False, "Rumble"),
    "motion": ("suppress_imu", False, "Motion sensors"),
    "idle_off": ("idle_disconnect_enabled", True, "Turn off when idle"),
    "hide": ("hide_physical_controller", True, "Hide real controller"),
}


def parse_color(value: Any) -> str:
    """'#ff8800' or 'FF8800' -> '#ff8800'; empty stays empty (the game picks the color)."""
    color = str(value or "").strip().lower().lstrip("#")
    if color and not re.fullmatch(r"[0-9a-f]{6}", color):
        raise ValueError("the color must look like #ff8800")
    return color and f"#{color}"


class DummyPSCIntegration(Integration):
    name = "dummypsc"
    title = "DummyController"
    description = "PlayStation controller: battery, lightbar, rumble, Sony/Xbox mode, power off. Keep DummyController open (its window can be closed to the tray)."
    fields = [
        Field("host", "Host", "127.0.0.1"),
        Field("port", "Port", 8741, "number"),
    ]
    ops = {
        "battery": Op("Battery level (lights up when low)", stateful=True),
        "lightbar": Op("Lightbar color", [Param("color", "Color, e.g. #ff8800 (empty: the game picks)", optional=True)], stateful=True),
        "flash": Op("Flash lightbar", [Param("color", "Color, e.g. #ff8800"), Param("seconds", "Seconds", kind="number", default=3)]),
        "buzz": Op("Rumble now", [Param("strength", "Strength 1-100", kind="number", default=60), Param("seconds", "Seconds (up to 10)", kind="number", default=0.6)]),
        "brightness": Op("Lightbar brightness", [Param("percent", "Percent (0-100)", kind="number", default=25)]),
        "output_mode": Op("Controller type", [Param("target", "Games see", choices=["sony", "xbox"], default="sony")], stateful=True),
        "rumble": Op("Rumble on/off", [MODE_PARAM], stateful=True),
        "motion": Op("Motion sensors on/off", [MODE_PARAM], stateful=True),
        "idle_off": Op("Turn off when idle", [MODE_PARAM], stateful=True),
        "hide": Op("Hide real controller", [MODE_PARAM], stateful=True),
        "disconnect": Op("Turn controller off"),
    }
    live = {"battery": "Controller battery"}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._flash: Optional[asyncio.Task] = None
        self._flash_restore: Optional[str] = None  # the color to go back to while a flash is running

    async def _call(self, method: str, path: str, body: Any = None) -> Dict[str, Any]:
        url = f"http://{self.settings['host']}:{int(self.settings['port'])}{path}"
        status, data = await asyncio.to_thread(http_json, method, url, body, None, None, 5)
        if not isinstance(data, dict):
            raise IntegrationError(f"Unexpected reply from DummyController (HTTP {status})")
        if status >= 400:
            raise IntegrationError(str(data.get("error", f"HTTP {status}")))
        return data

    def _apply(self, status: Dict[str, Any]) -> None:
        telemetry = status.get("telemetry") or {}
        # Only what pads show: packet counters change all the time and would cause constant updates.
        new = {
            "controller": (status.get("controller") or {}).get("name"),
            "battery": telemetry.get("battery_pct"),
            "charging": bool(telemetry.get("charging")),
            "config": status.get("config") or {},
            "hide_error": status.get("hide_error"),
        }
        if new != self.state:
            self.state = new
            self.changed()

    async def session(self) -> None:
        self._apply(await self._call("GET", "/api/status"))
        self.set_status("connected")
        combos = asyncio.get_running_loop().create_task(self._watch_combos())
        try:
            while True:
                await asyncio.sleep(POLL_SECONDS)
                self._apply(await self._call("GET", "/api/status"))
        finally:
            combos.cancel()

    async def _watch_combos(self) -> None:
        """It answers the moment a combination such as PS + Triangle is pressed."""
        after: Optional[int] = None
        while True:
            try:
                data = await self._wait_for_combos(after)
                after = int(data["seq"])
                for combo in data["combos"]:
                    self.manager.on_combo(str(combo))
            except IntegrationError:
                self.log.info("this DummyController is too old to report button combinations")
                return
            except (OSError, asyncio.TimeoutError, ValueError, KeyError) as exc:
                self.log.debug("button combinations: %s", exc)
                await asyncio.sleep(POLL_SECONDS)

    async def _wait_for_combos(self, after: Optional[int]) -> Dict[str, Any]:
        # Not http_json: its thread couldn't be interrupted, and would hold up DummyDeck closing.
        host = str(self.settings["host"])
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, int(self.settings["port"])), 5)
        try:
            path = "/api/combos" + ("" if after is None else f"?after={after}")
            writer.write(f"GET {path} HTTP/1.0\r\nHost: {host}\r\n\r\n".encode("ascii"))
            head, _, body = (await asyncio.wait_for(reader.read(-1), COMBO_WAIT_SECONDS + 5)).partition(b"\r\n\r\n")
        finally:
            writer.close()
        if b" 404 " in head.split(b"\r\n", 1)[0]:
            raise IntegrationError("no button combinations")
        return json.loads(body)

    def live_value(self, token: str) -> Optional[str]:
        level = self.state.get("battery")
        if not self.state.get("controller") or level is None:
            return None
        return f"{level}%" + (" ⚡" if self.state["charging"] else "")

    async def _configure(self, **changes: Any) -> None:
        self._apply(await self._call("POST", "/api/config", changes))

    def _switch_on(self, op: str) -> bool:
        key, on_value, _ = SWITCHES[op]
        return bool(self.state["config"].get(key)) == on_value

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if not self.state:
            return None
        op, config = action.get("op"), self.state["config"]
        if op == "battery":
            level = self.state["battery"]
            if not self.state["controller"] or level is None:
                return None
            return not self.state["charging"] and level <= config.get("low_battery_threshold_pct", 20)
        if op == "lightbar":
            return config.get("lightbar_color", "") == parse_color(action.get("color"))
        if op == "output_mode":
            return config.get("output_mode") == action.get("target", "sony")
        if op == "hide" and self.state["hide_error"]:
            return False  # switched on, but games can still see the real controller
        if op in SWITCHES:
            return self._switch_on(op)
        return None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op == "battery":
            if not self.state["controller"]:
                return ActionResult(False, "No controller connected")
            level = self.state["battery"]
            text = "battery level unknown" if level is None else f"{level}%" + (", charging" if self.state["charging"] else "")
            return ActionResult(True, f"{self.state['controller']}: {text}")
        if op == "lightbar":
            color = parse_color(a.get("color"))
            if self._flash_restore is not None:
                self._flash_restore = color  # shows once the flash ends
            else:
                await self._configure(lightbar_color=color)
            return ActionResult(True, f"Lightbar {color}" if color else "Lightbar: the game picks the color")
        if op == "flash":
            color = parse_color(a["color"])
            seconds = max(0.2, min(FLASH_MAX_SECONDS, float(a.get("seconds") or 3)))
            await self._start_flash(color, seconds)
            return ActionResult(True, f"Lightbar {color} for {seconds:g} s")
        if op == "buzz":
            strength, seconds = max(1, min(100, int(float(a.get("strength") or 60)))), max(0.1, min(10.0, float(a.get("seconds") or 0.6)))
            data = await self._call("POST", "/api/effect", {"rumble": strength, "seconds": seconds})
            return ActionResult(bool(data.get("ok")), str(data.get("message") or "Rumble"))
        if op == "brightness":
            percent = max(0, min(100, int(float(a.get("percent", 25)))))
            await self._configure(lightbar_brightness_pct=percent)
            return ActionResult(True, f"Lightbar brightness {percent}%")
        if op == "output_mode":
            target = str(a.get("target", "sony")).lower()
            await self._configure(output_mode=target)
            return ActionResult(True, f"Games now see {'an Xbox' if target == 'xbox' else 'a PlayStation'} controller")
        if op in SWITCHES:
            key, on_value, label = SWITCHES[op]
            on = mode_target(a.get("mode", "toggle"), self._switch_on(op))
            await self._configure(**{key: on if on_value else not on})
            return ActionResult(True, f"{label}: {'on' if on else 'off'}")
        data = await self._call("POST", "/api/disconnect", {})
        return ActionResult(bool(data.get("ok")), str(data.get("message", "Controller turned off")))

    async def _start_flash(self, color: str, seconds: float) -> None:
        before = self.state["config"].get("lightbar_color", "") if self._flash_restore is None else self._flash_restore
        await self._configure(lightbar_color=color)
        if self._flash is not None:
            self._flash.cancel()  # a second flash takes over, and still ends on the original color
        self._flash_restore = before

        async def restore() -> None:
            await asyncio.sleep(seconds)
            back, self._flash_restore = self._flash_restore, None
            try:
                await self._configure(lightbar_color=back)
            except Exception as exc:
                self.log.warning("could not put the lightbar color back: %s", exc)

        self._flash = asyncio.get_running_loop().create_task(restore())

    async def stop(self) -> None:
        if self._flash is not None:
            self._flash.cancel()
            self._flash = None
        back, self._flash_restore = self._flash_restore, None
        if back is not None:  # stopped mid-flash: it saves the color, so don't leave ours behind
            try:
                await self._call("POST", "/api/config", {"lightbar_color": back})
            except Exception as exc:
                self.log.warning("could not put the lightbar color back: %s", exc)
        await super().stop()
