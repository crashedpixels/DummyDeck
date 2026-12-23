"""DeckyCord: Discord voice on a Steam Deck (or another PC with Decky), through its local HTTP API."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, http_json, mode_target

POLL_SECONDS = 1.5


class DeckyCordIntegration(Integration):
    name = "deckycord"
    title = "DeckyCord"
    description = "Discord voice on your Steam Deck: mute, deafen, join and leave. In DeckyCord: Settings > DummyDeck shows the address and code."
    fields = [
        Field("host", "Address", "", help="The Steam Deck's IP address, or 127.0.0.1 if DummyDeck runs on it too"),
        Field("port", "Port", 18767, "number"),
        Field("code", "Code", "", "password"),
    ]
    required = ["host", "code"]
    ops = {
        "mute": Op("Mute", [MODE_PARAM], stateful=True),
        "deafen": Op("Deafen", [MODE_PARAM], stateful=True),
        "join": Op("Join voice channel", [Param("channel", "Channel", options="channels")], stateful=True),
        "leave": Op("Leave voice channel"),
    }

    async def _call(self, method: str, path: str, body: Any = None) -> Dict[str, Any]:
        url = f"http://{self.settings['host']}:{int(self.settings['port'])}{path}"
        headers = {"X-DeckyCord-Code": str(self.settings["code"]).strip().lower()}
        status, data = await asyncio.to_thread(http_json, method, url, body, headers, None, 5)
        if status == 401:
            raise IntegrationError("Wrong code. DeckyCord shows it under Settings > DummyDeck")
        if not isinstance(data, dict):
            raise IntegrationError(f"Unexpected reply from DeckyCord (HTTP {status})")
        if not data.get("ok"):
            raise IntegrationError(str(data.get("error", f"HTTP {status}")))
        return data

    def _apply(self, data: Dict[str, Any]) -> None:
        new = {k: data.get(k) for k in ("discord", "mute", "deaf", "channel", "channels")}
        if new != self.state:
            self.state = new
            self.changed()

    async def session(self) -> None:
        while True:
            self._apply(await self._call("GET", "/api/state"))
            self.set_status("connected", "" if self.state["discord"] else "DeckyCord isn't signed in to Discord right now")
            await asyncio.sleep(POLL_SECONDS)

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if not self.state:
            return None
        op = action.get("op")
        if op in {"mute", "deafen"}:
            return bool(self.state["mute" if op == "mute" else "deaf"])
        if op == "join":
            return (self.state["channel"] or "").lower() == str(action.get("channel", "")).strip().lower()
        return None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        body: Dict[str, Any] = {"type": op}
        if op in {"mute", "deafen"}:
            body["on"] = mode_target(a.get("mode", "toggle"), self.is_active(a))
        elif op == "join":
            body["channel"] = a["channel"]
        data = await self._call("POST", "/api/action", body)
        self._apply(data)
        return ActionResult(True, str(data.get("message", "Done")))

    async def options(self) -> Dict[str, List[str]]:
        return {"channels": list(self.state.get("channels") or [])}
