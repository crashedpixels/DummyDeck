"""DummyTuber's local control API (Connections > Control API, default port 18765)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
from typing import Any, Dict, List, Optional

from actions import ActionResult

from .base import MODE_PARAM, EventsRefused, Field, Integration, IntegrationError, Op, Param, events, http_json

PICTURE_SIZE = 320  # pixels, square
SECONDS_PARAM = Param("seconds", "For how many seconds (empty: until changed)", kind="number", optional=True)
OPTION_KEYS = ("expressions", "reactions", "motions", "backgrounds", "rules", "params", "lighting")  # lists in /api/state


class DummyTuberIntegration(Integration):
    name = "dummytuber"
    title = "DummyTuber"
    description = "Expressions, reactions, throwing things, motions, the controller in its hands, backgrounds, lighting and rules. In DummyTuber: Connections > Control API."
    fields = [
        Field("host", "Host", "127.0.0.1"),
        Field("port", "Port", 18765, "number"),
        Field("token", "Token", "", "password", "Only if you set a token in DummyTuber's Control API settings"),
    ]
    ops = {
        "expression": Op("Expression", [Param("name", "Expression", options="expressions"), MODE_PARAM, SECONDS_PARAM], stateful=True),
        "clear_expressions": Op("Clear expressions"),
        "reaction": Op("Reaction", [Param("name", "Reaction", options="reactions")]),
        "throw": Op("Throw something at the avatar", [
            Param("item", "What: emoji, emote names, or random", default="random"), Param("count", "How many (1-30)", kind="number", default=1),
            Param("how", "How", choices=["throw", "drop"], default="throw")]),
        "frame": Op("Camera", [Param("name", "Show", choices=["face", "upper", "full"], default="upper")]),
        "motion": Op("Motion", [Param("name", "Motion", options="motions")]),
        "controller": Op("Hold your controller (needs DummyController)", [MODE_PARAM], stateful=True),
        "look": Op("Change the look of the held controller", [
            Param("what", "What", choices=["controller", "hands", "skin", "size"], default="controller"),
            Param("to", "To (e.g. xbox, human, alien green, huge, or random)", default="random"), SECONDS_PARAM], stateful=True),
        "look_reset": Op("Look back to normal"),
        "background": Op("Background", [Param("mode", "Background", options="backgrounds")]),
        "rule": Op("Run rule", [Param("name", "Rule", options="rules")]),
        "lighting": Op("Lighting (3D models)", [Param("preset", "Preset", options="lighting")]),
        "param": Op("Hold a parameter", [Param("id", "Parameter", options="params"), Param("value", "Value", kind="number"), SECONDS_PARAM]),
        "unpin": Op("Release held parameters"),
        "snapshot": Op("Avatar picture on this pad"),
        "center": Op("Re-center"),
        "toggle_ui": Op("Show/hide UI"),
        "discord_post": Op("Post to Discord", [Param("text", "Message", optional=True), Param("snapshot", "Attach snapshot", choices=["no", "yes"], default="no")]),
    }

    @property
    def base_url(self) -> str:
        return f"http://{self.settings['host']}:{int(self.settings['port'])}"

    def _headers(self) -> Dict[str, str]:
        token = self.settings.get("token")
        return {"X-DummyTuber-Token": token} if token else {}

    async def _call(self, method: str, path: str, body: Any = None) -> Dict[str, Any]:
        status, data = await asyncio.to_thread(http_json, method, self.base_url + path, body, self._headers(), None, 5)
        if status == 401:
            raise IntegrationError("DummyTuber wants a token (set the same one in DummyDeck's Integrations)")
        if status == 403:
            raise IntegrationError(data.get("error", "DummyTuber refused the request") if isinstance(data, dict) else "DummyTuber refused the request")
        if not isinstance(data, dict):
            raise IntegrationError(f"Unexpected reply from DummyTuber (HTTP {status})")
        return data

    async def session(self) -> None:
        try:
            async with contextlib.aclosing(events(str(self.settings["host"]), int(self.settings["port"]), headers=self._headers())) as said:
                async for data in said:
                    if not data.get("ok", True):
                        raise IntegrationError(data.get("error", "DummyTuber returned an error"))
                    self.state = {k: data.get(k, []) for k in ("active", *OPTION_KEYS)}
                    self.state["looks"] = data.get("looks") or {}
                    self.state["controller"] = data.get("controller")
                    self.set_status("connected")
                    self.changed()
        except EventsRefused as exc:
            raise IntegrationError({
                401: "DummyTuber wants a token (set the same one in DummyDeck's Integrations)",
                404: "This DummyTuber is too old. Update it.",
            }.get(exc.status, f"DummyTuber refused ({exc})")) from exc

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if action.get("op") == "expression" and self.state:
            # DummyTuber ignores case in names, so a pad set to "angry" must light up for "Angry".
            return str(action.get("name", "")).lower() in {str(n).lower() for n in self.state.get("active", [])}
        if action.get("op") == "controller":
            return self.state.get("controller")
        if action.get("op") == "look" and self.state:
            now, to = self.state.get("looks", {}).get(action.get("what")), str(action.get("to") or "random").strip().lower()
            return bool(now) and to in ("random", now)
        return None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        body: Dict[str, Any] = {"type": op}
        if op == "expression":
            body.update(name=a["name"], mode=a.get("mode", "toggle"))
        elif op == "controller":
            body["mode"] = a.get("mode", "toggle")
        elif op == "look":
            body.update(what=a.get("what", "controller"), to=str(a.get("to") or "random"))
        elif op in {"reaction", "motion", "rule"}:
            body["name"] = a["name"]
        elif op == "throw":
            body.update(item=str(a.get("item") or "random"), count=int(float(a.get("count") or 1)), how=str(a.get("how") or "throw"))
        elif op == "frame":
            body["name"] = a.get("name", "upper")
        elif op == "background":
            body["mode"] = a["mode"]
        elif op == "lighting":
            body["preset"] = a["preset"]
        elif op == "param":
            body.update(id=a["id"], value=float(a["value"]))
        elif op == "snapshot":
            body["size"] = PICTURE_SIZE
        elif op == "discord_post":
            body["text"] = a.get("text", "")
            body["snapshot"] = str(a.get("snapshot", "no")).lower() in {"yes", "true", "1"}
        if op in {"expression", "param", "look"} and str(a.get("seconds") or "").strip():
            body["seconds"] = float(a["seconds"])
        data = await self._call("POST", "/api/action", body)
        if not data.get("ok"):
            return ActionResult(False, f"DummyTuber: {data.get('error', 'failed')}")
        if op == "snapshot":
            return ActionResult(True, "Picture updated", image=base64.b64decode(data.get("png") or ""))
        return ActionResult(True, data.get("message") or f"DummyTuber: {op}")

    async def options(self) -> Dict[str, List[str]]:
        st = self.state or {}
        return {k: list(st.get(k, [])) for k in OPTION_KEYS}
