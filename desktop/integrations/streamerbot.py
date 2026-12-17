"""Streamer.bot WebSocket server (Servers/Clients > WebSocket Server, default port 8080).

Running a Streamer.bot action from DummyDeck unlocks everything Streamer.bot can do
(sound alerts, chat commands, OBS/VTS sequences, and so on).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
from typing import Any, Dict, List, Optional

import wsproto
from actions import ActionResult

from .base import Field, Integration, IntegrationError, Op, Param, WsRequester


def sb_auth(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()


class StreamerBotIntegration(Integration):
    name = "streamerbot"
    title = "Streamer.bot"
    description = "Run any Streamer.bot action. In Streamer.bot: Servers/Clients > WebSocket Server > Auto Start / Start Server."
    fields = [
        Field("host", "Host", "127.0.0.1"),
        Field("port", "Port", 8080, "number"),
        Field("endpoint", "Endpoint", "/"),
        Field("password", "Password", "", "password", "Only if authentication is turned on in Streamer.bot"),
    ]
    ops = {"action": Op("Run action", [Param("action", "Action", options="actions")])}

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.ws: Optional[wsproto.WebSocketConnection] = None
        self.req = WsRequester()
        self.actions: List[Dict[str, Any]] = []

    async def cleanup(self) -> None:
        self.req.fail_all(ConnectionError("Streamer.bot disconnected"))
        if self.ws is not None:
            await self.ws.close()
            self.ws = None

    async def request(self, request: str, **fields: Any) -> Dict[str, Any]:
        if self.ws is None:
            raise IntegrationError("not connected")
        rid = self.next_id()
        fut = self.req.expect(rid)
        await self.ws.send_json(dict(fields, request=request, id=rid))
        resp = await asyncio.wait_for(fut, 5)
        if resp.get("status") == "error":
            raise IntegrationError(resp.get("error") or f"{request} failed")
        return resp

    async def session(self) -> None:
        endpoint = "/" + str(self.settings.get("endpoint") or "/").lstrip("/")
        self.ws = await wsproto.connect(f"ws://{self.settings['host']}:{int(self.settings['port'])}{endpoint}")
        try:  # Streamer.bot 0.2+ greets with a Hello (carrying the auth challenge when enabled)
            hello = await asyncio.wait_for(self.ws.recv_json(), 2)
        except asyncio.TimeoutError:
            hello = {}
        reader = asyncio.get_running_loop().create_task(self._read_loop())
        try:
            auth = hello.get("authentication") if isinstance(hello, dict) else None
            if auth:
                if not self.settings.get("password"):
                    raise IntegrationError("Streamer.bot asks for a password; enter it in DummyDeck's Integrations")
                await self.request("Authenticate", authentication=sb_auth(self.settings["password"], auth["salt"], auth["challenge"]))
            await self._load_actions()
            self.set_status("connected")
            await reader
        finally:
            reader.cancel()

    async def _read_loop(self) -> None:
        assert self.ws is not None
        while True:
            msg = await self.ws.recv_json()
            if isinstance(msg, dict) and "id" in msg:
                self.req.resolve(msg.get("id"), msg)

    async def _load_actions(self) -> None:
        resp = await self.request("GetActions")
        self.actions = resp.get("actions", []) or []

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        wanted = str(a["action"])
        match = next((x for x in self.actions if wanted in {x.get("name"), x.get("id")}), None)
        ref = {"id": match["id"], "name": match.get("name")} if match else {"name": wanted}
        await self.request("DoAction", action=ref, args={"source": "DummyDeck"})
        return ActionResult(True, f"Streamer.bot: {ref.get('name') or wanted}")

    async def options(self) -> Dict[str, List[str]]:
        if self.connected:
            try:
                await self._load_actions()
            except Exception:
                pass
        return {"actions": sorted(x.get("name", "") for x in self.actions if x.get("enabled", True))}
