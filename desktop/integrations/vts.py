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


def limited(value: Any, low: float, high: float) -> float:
    number = float(value)
    if number != number:
        raise ValueError("not a number")
    return max(low, min(high, number))


class VTubeStudioIntegration(Integration):
    name = "vts"
    title = "VTube Studio"
    description = "Hotkeys, expressions, models, items, effects, color and movement. In VTube Studio: Settings > Start API. The first connect asks you to click Allow inside VTube Studio."
    fields = [
        Field("host", "Host", "127.0.0.1"),
        Field("port", "Port", 8001, "number"),
        Field("token", "Access token", "", "password", "Filled in automatically after you click Allow in VTube Studio"),
    ]
    ops = {
        "hotkey": Op("Trigger hotkey", [Param("hotkey", "Hotkey", options="hotkeys")]),
        "expression": Op("Expression", [Param("expression", "Expression file", options="expressions"), MODE_PARAM], stateful=True),
        "model": Op("Load model", [Param("model", "Model", options="models")], stateful=True),
        "item": Op("Show/hide item", [
            Param("item", "Item", options="items"),
            Param("size", "Size 1-100", kind="number", default=32),
            Param("x", "Left/right -100 to 100 (0: middle)", kind="number", default=0),
            Param("y", "Down/up -100 to 100 (0: middle)", kind="number", default=0),
            MODE_PARAM], stateful=True),
        "effects": Op("Visual effects preset", [Param("preset", "Preset", options="effects"), MODE_PARAM], stateful=True),
        "tint": Op("Color the model", [
            Param("color", "Color, e.g. #ff8800 (empty: normal)", optional=True),
            Param("part", "Only parts whose name contains (empty: all)", optional=True),
            Param("seconds", "Seconds (empty: until changed)", kind="number", optional=True)]),
        "move": Op("Move the model", [
            Param("x", "Left/right -100 to 100 (empty: keep)", kind="number", optional=True),
            Param("y", "Down/up -100 to 100 (empty: keep)", kind="number", optional=True),
            Param("size", "Size -100 to 100 (empty: keep)", kind="number", optional=True),
            Param("rotation", "Rotation in degrees (empty: keep)", kind="number", optional=True),
            Param("seconds", "Seconds it takes (0-2)", kind="number", default=0.5)]),
    }

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.ws: Optional[wsproto.WebSocketConnection] = None
        self.req = WsRequester()
        self._untint: Dict[str, asyncio.Task] = {}  # by part

    async def cleanup(self) -> None:
        for task in self._untint.values():
            task.cancel()
        self._untint = {}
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
        for key, kind, data in (
            ("items", "ItemListRequest", {"includeItemInstancesInScene": True}),
            ("effect", "PostProcessingListRequest", {}),
        ):
            try:
                found = await self.request(kind, data)
            except IntegrationError as exc:  # an older VTube Studio
                self.log.debug("%s: %s", kind, exc)
                continue
            if key == "items":
                new[key] = sorted({i.get("fileName") for i in found.get("itemInstancesInScene", [])})
            else:
                new[key] = found.get("activePreset", "") if found.get("postProcessingActive") and found.get("presetIsActive") else ""
        if new != {k: self.state.get(k) for k in new}:
            self.state.update(new)
            self.changed()

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if not self.state:
            return None
        if action.get("op") == "expression":
            return self.state.get("expressions", {}).get(action.get("expression"))
        if action.get("op") == "item" and "items" in self.state:
            return action.get("item") in self.state["items"]
        if action.get("op") == "effects" and "effect" in self.state:
            return self.state["effect"] == action.get("preset")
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
        if op == "item":
            on = mode_target(str(a.get("mode", "toggle")), self.is_active(a))
            if on and not self.is_active(a):
                await self.request("ItemLoadRequest", {
                    "fileName": a["item"], "size": limited(a.get("size", 32), 1, 100) / 100, "fadeTime": 0.3,
                    "positionX": limited(a.get("x", 0), -100, 100) / 100, "positionY": limited(a.get("y", 0), -100, 100) / 100})
            elif not on:
                await self.request("ItemUnloadRequest", {"allowUnloadingItemsLoadedByUserOrOtherPlugins": True, "fileNames": [a["item"]]})
            await self._poll()
            return ActionResult(True, f"{a['item']} {'shown' if on else 'hidden'}")
        if op == "effects":
            on = mode_target(str(a.get("mode", "toggle")), self.is_active(a))
            change = {"setPostProcessingPreset": True, "presetToSet": a["preset"]} if on else {}
            await self.request("PostProcessingUpdateRequest", {"postProcessingOn": on, "postProcessingFadeTime": 0.5, **change})
            await self._poll()
            return ActionResult(True, f"Effects: {a['preset'] if on else 'off'}")
        if op == "tint":
            color, part = str(a.get("color") or "").strip().lstrip("#"), str(a.get("part") or "").strip()
            if color and len(color) != 6:
                raise ValueError("the color must look like #ff8800")
            count = await self._tint(bytes.fromhex(color or "ffffff"), part)
            if part and not count:
                return ActionResult(False, f"No part of the model is called '{part}'")
            if part in self._untint:
                self._untint.pop(part).cancel()
            if color and str(a.get("seconds") or "").strip():
                self._untint[part] = asyncio.get_running_loop().create_task(self._tint_later(limited(a["seconds"], 0.1, 3600), part))
            return ActionResult(True, f"Colored #{color}" if color else "Normal colors")
        if op == "move":
            limits = {"x": ("positionX", 100, 100), "y": ("positionY", 100, 100), "size": ("size", 100, 1), "rotation": ("rotation", 360, 1)}
            change = {field: limited(a[k], -most, most) / scale for k, (field, most, scale) in limits.items() if str(a.get(k, "")).strip()}
            if not change:
                raise ValueError("fill in at least one of position, size and rotation")
            await self.request("MoveModelRequest", {"timeInSeconds": limited(a.get("seconds", 0.5), 0, 2), "valuesAreRelativeToModel": False, **change})
            return ActionResult(True, "Model moved")
        return ActionResult(False, f"Unsupported VTube Studio action {op}")

    async def _tint(self, rgb: bytes, part: str) -> int:
        match = {"tintAll": False, "nameContains": [part]} if part else {"tintAll": True}
        data = await self.request("ColorTintRequest", {
            "colorTint": {"colorR": rgb[0], "colorG": rgb[1], "colorB": rgb[2], "colorA": 255}, "artMeshMatcher": match})
        return int(data.get("matchedArtMeshes") or 0)

    async def _tint_later(self, seconds: float, part: str) -> None:
        await asyncio.sleep(seconds)
        try:
            await self._tint(b"\xff\xff\xff", part)
        except (IntegrationError, asyncio.TimeoutError, OSError) as exc:  # e.g. another model was loaded, without the tint
            self.log.debug("tint: %s", exc)

    async def options(self) -> Dict[str, List[str]]:
        if not self.connected:
            return {}
        hotkeys = [h.get("name") or h.get("hotkeyID") for h in await self._hotkeys()]
        models = (await self.request("AvailableModelsRequest")).get("availableModels", [])
        files: List[str] = []
        presets: List[str] = []
        try:
            items = await self.request("ItemListRequest", {"includeAvailableItemFiles": True}, timeout=10)
            files = sorted(i.get("fileName") for i in items.get("availableItemFiles", []))
            presets = (await self.request("PostProcessingListRequest", {"fillPostProcessingPresetsArray": True}, timeout=10)).get("postProcessingPresets", [])
        except IntegrationError as exc:
            self.log.debug("options: %s", exc)
        return {
            "items": files,
            "effects": presets,
            "hotkeys": hotkeys,
            "expressions": sorted(self.state.get("expressions", {})),
            "models": [m.get("modelName") for m in models],
        }
