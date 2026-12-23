"""A countdown and the time of day for pads, e.g. "Starting soon" or a break."""

from __future__ import annotations

import asyncio
import math
import time
from typing import Any, Dict, Optional

from actions import ActionResult

from .base import Integration, Op, Param

LONGEST_MINUTES = 24 * 60


class TimerIntegration(Integration):
    name = "timer"
    title = "Timer"
    description = "A countdown on your pads, and the time. When it ends, it can press a pad (see When something happens)."
    on_by_default = True  # it only counts
    ops = {
        "start": Op("Start or stop countdown", [Param("minutes", "Minutes, e.g. 5 or 0.5", kind="number", default=5)], stateful=True),
        "add": Op("Add time", [Param("minutes", "Minutes (-1 takes one off)", kind="number", default=1)]),
        "stop": Op("Stop countdown"),
    }
    live = {"timer": "Countdown", "clock": "Time of day"}
    triggers = {"start": "Countdown running"}

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._wake: Optional[asyncio.Event] = None

    async def session(self) -> None:
        self._wake = wake = asyncio.Event()
        self.state = {"ends": None}
        self.set_status("connected")
        while True:
            self.changed()
            ends = self.state["ends"]
            left = ends - time.monotonic() if ends else 0
            wait = (left % 1 or 1) if ends else 60 - time.time() % 60
            wake.clear()
            try:
                await asyncio.wait_for(wake.wait(), wait + 0.01)
            except asyncio.TimeoutError:
                pass
            if self.state["ends"] and self.state["ends"] <= time.monotonic():
                self.state["ends"] = None

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        return self.state.get("ends") is not None

    def live_value(self, token: str) -> Optional[str]:
        if token == "clock":
            return time.strftime("%H:%M")
        ends = self.state.get("ends")
        if not ends:
            return None
        left = max(0, math.ceil(ends - time.monotonic()))
        hours, minutes, seconds = left // 3600, left // 60 % 60, left % 60
        return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        now, ends = time.monotonic(), self.state["ends"]
        minutes = float(a.get("minutes") or {"start": 5, "add": 1}.get(op, 0))
        if not math.isfinite(minutes) or abs(minutes) > LONGEST_MINUTES:
            raise ValueError("up to 24 hours")
        if op == "stop" or (op == "start" and ends):
            new, message = None, "Countdown stopped"
        elif op == "start":
            if minutes <= 0:
                raise ValueError("give a number of minutes")
            new, message = now + minutes * 60, "Countdown started"
        else:
            if not ends:
                return ActionResult(False, "No countdown is running")
            new, message = min(max(now, ends + minutes * 60), now + LONGEST_MINUTES * 60), "Countdown changed"
        self.state["ends"] = new
        if self._wake is not None:
            self._wake.set()
        return ActionResult(True, message)
