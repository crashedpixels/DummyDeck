"""Warudo: starts blueprints that begin with an "On WebSocket Action" node.

Warudo takes {"action": name, "data": ...} and never answers, so whether a blueprint listens for a name can't be known.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import wsproto
from actions import ActionResult

from .base import Field, Integration, IntegrationError, Op, Param


class WarudoIntegration(Integration):
    name = "warudo"
    title = "Warudo"
    description = "Start your Warudo blueprints: throw props, change expressions, camera or anything else. The blueprint begins with an \"On WebSocket Action\" node."
    fields = [Field("host", "Host", "127.0.0.1"), Field("port", "Port", 19190, "number")]
    ops = {
        "action": Op("Run blueprint", [
            Param("action", "Action name, as in the node"),
            Param("data", "Text to send along", optional=True)]),
    }

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.ws: Optional[wsproto.WebSocketConnection] = None

    async def cleanup(self) -> None:
        if self.ws is not None:
            await self.ws.close()
            self.ws = None

    async def session(self) -> None:
        self.ws = await wsproto.connect(f"ws://{self.settings['host']}:{int(self.settings['port'])}")
        self.set_status("connected")
        while True:
            await self.ws.recv_json()  # nothing in it for us, but it tells when Warudo closes

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if self.ws is None:
            raise IntegrationError("not connected")
        message: Dict[str, Any] = {"action": str(a["action"]).strip()}
        if str(a.get("data") or ""):
            message["data"] = str(a["data"])
        await self.ws.send_json(message)
        return ActionResult(True, f"Sent {message['action']} to Warudo")
