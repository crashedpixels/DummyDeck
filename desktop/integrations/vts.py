"""VTube Studio public API (Settings > Start API, default port 8001)."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

import wsproto
from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, WsRequester, mode_target

PLUGIN_NAME = "DummyDeck"
PLUGIN_DEVELOPER = "DummyDeck"
POLL_SECONDS = 2.0


class VTubeStudioIntegration(Integration):
    name = "vts"
    title = "VTube Studio"
    description = "Hotkeys, expressions and models. In VTube Studio: Settings > Start API. The first connect asks you to click Allow inside VTube Studio."
    fields = [
        Field("host", "Host", "127.0.0.1"),
        Field("port", "Port", 8001, "number"),
        Field("token", "Access token", "", "password", "Filled in automatically after you click Allow in VTube Studio"),
    ]
    ops = {
        "hotkey": Op("Trigger hotkey", [Param("hotkey", "Hotkey", options="hotkeys")]),
        "expression": Op("Expression", [Param("expression", "Expression file", options="expressions"), MODE_PARAM], stateful=True),
        "model": Op("Load model", [Param("model", "Model", options="models")], stateful=True),
    }

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.ws: Optional[wsproto.WebSocketConnection] = None
        self.req = WsRequester()

    async def cleanup(self) -> None:
        self.req.fail_all(ConnectionError("VTube Studio disconnected"))
        if self.ws is not None:
            await self.ws.close()
            self.ws = None

    async def request(self, message_type: str, data: Optional[Dict[str, Any]] = None, timeout: float = 5) -> Dict[str, Any]:
        if self.ws is None:
            raise IntegrationError("not connected")
        rid = self.next_id()
        fut = self.req.expect(rid)
        await self.ws.send_json(
            {
                "apiName": "VTubeStudioPublicAPI",
                "apiVersion": "1.0",
                "requestID": rid,
                "messageType": message_type,
                "data": data or {},
            }
        )
        resp = await asyncio.wait_for(fut, timeout)
        if resp.get("messageType") == "APIError":
            err = resp.get("data", {})
            raise IntegrationError(err.get("message") or f"error {err.get('errorID')}")
        return resp.get("data") or {}

    async def session(self) -> None:
        url = f"ws://{self.settings['host']}:{int(self.settings['port'])}"
        self.ws = await wsproto.connect(url)
        reader = asyncio.get_running_loop().create_task(self._read_loop())
        try:
            await self._authenticate()
            self.set_status("connected")
            while not reader.done():
                await self._poll()
                await asyncio.wait({reader}, timeout=POLL_SECONDS)
            reader.result()
        finally:
            reader.cancel()

    async def _read_loop(self) -> None:
        assert self.ws is not None
        while True:
            msg = await self.ws.recv_json()
            self.req.resolve(msg.get("requestID"), msg)

    async def _authenticate(self) -> None:
        ident = {"pluginName": PLUGIN_NAME, "pluginDeveloper": PLUGIN_DEVELOPER}
        token = self.settings.get("token")
        if token:
            data = await self.request("AuthenticationRequest", dict(ident, authenticationToken=token))
            if data.get("authenticated"):
                return
            self.save_settings(token="")  # revoked in VTube Studio
        self.set_status("waiting", "Click Allow in VTube Studio")
        try:
            data = await self.request("AuthenticationTokenRequest", ident, timeout=120)
        except IntegrationError as exc:
            raise IntegrationError(f"Access was not allowed in VTube Studio ({exc})") from None
        token = data.get("authenticationToken")
        if not token:
            raise IntegrationError("VTube Studio did not return a token")
        self.save_settings(token=token)
        data = await self.request("AuthenticationRequest", dict(ident, authenticationToken=token))
        if not data.get("authenticated"):
            raise IntegrationError(data.get("reason") or "VTube Studio refused the token")

    async def _poll(self) -> None:
        model = await self.request("CurrentModelRequest")
        expressions = await self.request("ExpressionStateRequest", {"details": False})
        new = {
            "model_id": model.get("modelID"),
            "model_name": model.get("modelName"),
            "expressions": {e.get("file"): bool(e.get("active")) for e in expressions.get("expressions", [])},
        }
        if new != {k: self.state.get(k) for k in new}:
            self.state.update(new)
            self.changed()

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if not self.state:
            return None
        if action.get("op") == "expression":
            return self.state.get("expressions", {}).get(action.get("expression"))
        if action.get("op") == "model":
            return action.get("model") in {self.state.get("model_name"), self.state.get("model_id")}
        return None

    async def _hotkeys(self) -> List[Dict[str, Any]]:
        return (await self.request("HotkeysInCurrentModelRequest")).get("availableHotkeys", [])

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op == "hotkey":
            wanted = str(a["hotkey"])
            hotkey_id = wanted
            for hk in await self._hotkeys():
                if wanted in {hk.get("name"), hk.get("hotkeyID")}:
                    hotkey_id = hk.get("hotkeyID")
                    break
            await self.request("HotkeyTriggerRequest", {"hotkeyID": hotkey_id})
            return ActionResult(True, f"Hotkey: {wanted}")
        if op == "expression":
            current = self.state.get("expressions", {}).get(a["expression"])
            target = mode_target(str(a.get("mode", "toggle")), current)
            await self.request("ExpressionActivationRequest", {"expressionFile": a["expression"], "active": target})
            self.state.setdefault("expressions", {})[a["expression"]] = target
            self.changed()
            return ActionResult(True, f"Expression {a['expression']} {'on' if target else 'off'}")
        if op == "model":
            wanted = str(a["model"])
            models = (await self.request("AvailableModelsRequest")).get("availableModels", [])
            match = next((m for m in models if wanted in {m.get("modelName"), m.get("modelID")}), None)
            if match is None:
                raise IntegrationError(f"no model called '{wanted}'")
            await self.request("ModelLoadRequest", {"modelID": match["modelID"]})
            return ActionResult(True, f"Model: {match.get('modelName')}")
        return ActionResult(False, f"Unsupported VTube Studio action {op}")

    async def options(self) -> Dict[str, List[str]]:
        if not self.connected:
            return {}
        hotkeys = [h.get("name") or h.get("hotkeyID") for h in await self._hotkeys()]
        models = (await self.request("AvailableModelsRequest")).get("availableModels", [])
        return {
            "hotkeys": hotkeys,
            "expressions": sorted(self.state.get("expressions", {})),
            "models": [m.get("modelName") for m in models],
        }
