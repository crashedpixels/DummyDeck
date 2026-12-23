"""Home Assistant over its WebSocket API: lights and switches, scenes, scripts and events."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

import wsproto
from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, WsRequester, mode_target

# What "Run" does for each kind of entity
RUN_SERVICES = {"scene": "turn_on", "script": "turn_on", "automation": "trigger", "button": "press", "input_button": "press"}
SWITCHABLE = ("light", "switch", "fan", "input_boolean", "media_player", "automation", "siren", "humidifier", "climate", "group")
OFF_STATES = {"off", "standby", "idle", "paused"}
UNKNOWN_STATES = {"unavailable", "unknown"}


def websocket_url(address: Any) -> str:
    """'http://homeassistant.local:8123/' or just 'homeassistant.local' -> the WebSocket address."""
    text = str(address or "").strip().rstrip("/")
    if "://" not in text:
        text = f"http://{text}"
    scheme, rest = text.split("://", 1)
    if scheme not in {"http", "https"}:
        raise IntegrationError("The address must start with http:// or https://")
    if scheme == "http" and ":" not in rest.split("/", 1)[0]:
        rest = rest.replace("/", ":8123/", 1) if "/" in rest else f"{rest}:8123"
    return f"{'wss' if scheme == 'https' else 'ws'}://{rest}/api/websocket"


class HomeAssistantIntegration(Integration):
    name = "homeassistant"
    title = "Home Assistant"
    description = "Lights, switches, scenes and scripts. In Home Assistant, open your profile > Security > Long-lived access tokens to create a token."
    fields = [
        Field("url", "Address", "http://homeassistant.local:8123"),
        Field("token", "Access token", "", "password"),
    ]
    required = ["url", "token"]
    ops = {
        "switch": Op("Switch on/off", [Param("entity", "Light, switch or other device", options="switchable"), MODE_PARAM], stateful=True),
        "light": Op("Set light", [
            Param("entity", "Light", options="lights"),
            Param("color", "Color, e.g. #ff8800 (empty: keep)", optional=True),
            Param("brightness", "Brightness 1-100 (empty: keep)", kind="number", optional=True),
        ]),
        "run": Op("Run scene, script or automation", [Param("entity", "Scene, script or automation", options="runnable")]),
        "event": Op("Send event (admin token)", [Param("event", "Event name, for your own automations")]),
    }
    live = {"ha:sensor.example": "Any Home Assistant entity's state"}

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.ws: Optional[wsproto.WebSocketConnection] = None
        self.req = WsRequester()
        self._last_id = 0

    async def cleanup(self) -> None:
        self.req.fail_all(ConnectionError("Home Assistant disconnected"))
        if self.ws is not None:
            await self.ws.close()
            self.ws = None

    async def command(self, kind: str, **data: Any) -> Any:
        if self.ws is None:
            raise IntegrationError("not connected")
        self._last_id += 1  # Home Assistant wants rising numbers within a connection
        reply = self.req.expect(str(self._last_id))
        await self.ws.send_json({"id": self._last_id, "type": kind, **data})
        msg = await asyncio.wait_for(reply, 10)
        if not msg.get("success"):
            raise IntegrationError(str((msg.get("error") or {}).get("message") or f"{kind} failed"))
        return msg.get("result")

    async def session(self) -> None:
        self._last_id = 0
        self.ws = await wsproto.connect(websocket_url(self.settings["url"]))
        await asyncio.wait_for(self.ws.recv_json(), 10)  # auth_required
        await self.ws.send_json({"type": "auth", "access_token": self.settings["token"]})
        if (await asyncio.wait_for(self.ws.recv_json(), 10)).get("type") != "auth_ok":
            raise IntegrationError("Home Assistant refused the access token")
        reader = asyncio.get_running_loop().create_task(self._read_loop())
        try:
            # Subscribe first, so no change is missed in between
            await self.command("subscribe_events", event_type="state_changed")
            states = await self.command("get_states")
            self.state = {**{s["entity_id"]: self._entity(s) for s in states}, **self.state}
            self.set_status("connected")
            self.changed()
            await reader
        finally:
            reader.cancel()

    @staticmethod
    def _entity(state: Dict[str, Any]) -> Dict[str, str]:
        attributes = state.get("attributes") or {}
        return {"state": str(state.get("state", "")), "name": str(attributes.get("friendly_name") or ""),
                "unit": str(attributes.get("unit_of_measurement") or "")}

    async def _read_loop(self) -> None:
        assert self.ws is not None
        while True:
            msg = await self.ws.recv_json()
            if msg.get("type") == "result":
                self.req.resolve(msg.get("id"), msg)
            elif msg.get("type") == "event":
                data = (msg.get("event") or {}).get("data") or {}
                entity, new = data.get("entity_id"), data.get("new_state")
                now = self._entity(new) if new else None
                if entity and self.state.get(entity) != now:
                    if now is None:
                        self.state.pop(entity, None)
                    else:
                        self.state[entity] = now
                    self.changed()

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        state = self.state.get(str(action.get("entity", "")).strip(), {}).get("state")
        if action.get("op") != "switch" or state is None or state in UNKNOWN_STATES:
            return None
        return state not in OFF_STATES

    def live_value(self, token: str) -> Optional[str]:
        entity = self.state.get(token.partition(":")[2])
        if entity is None or entity["state"] in UNKNOWN_STATES:
            return None
        unit = entity["unit"]
        return entity["state"] + (unit if unit in {"%", "°C", "°F", "°"} else f" {unit}" if unit else "")

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op == "event":
            await self.command("fire_event", event_type=str(a["event"]).strip())
            return ActionResult(True, f"Sent {a['event']}")
        entity = str(a["entity"]).strip()
        if entity not in self.state:
            return ActionResult(False, f"Home Assistant has no '{entity}'")
        name, domain = self.state[entity]["name"] or entity, entity.split(".")[0]
        if op == "switch":
            on = mode_target(a.get("mode", "toggle"), self.is_active(a))
            await self._service("homeassistant", "turn_on" if on else "turn_off", entity)
            return ActionResult(True, f"{name} {'on' if on else 'off'}")
        if op == "light":
            data: Dict[str, Any] = {}
            color = str(a.get("color") or "").strip().lstrip("#")
            if color:
                if len(color) != 6:
                    raise ValueError("the color must look like #ff8800")
                data["rgb_color"] = list(bytes.fromhex(color))
            if str(a.get("brightness") or "").strip():
                data["brightness_pct"] = max(1, min(100, int(float(a["brightness"]))))
            await self._service("light", "turn_on", entity, data)
            return ActionResult(True, f"{name} set")
        if domain not in RUN_SERVICES:
            return ActionResult(False, f"'{entity}' is not a scene, script, automation or button")
        await self._service(domain, RUN_SERVICES[domain], entity)
        return ActionResult(True, f"{name} started")

    async def _service(self, domain: str, service: str, entity: str, data: Optional[Dict[str, Any]] = None) -> None:
        await self.command("call_service", domain=domain, service=service, service_data=data or {}, target={"entity_id": entity})

    async def options(self) -> Dict[str, List[str]]:
        def of(*domains: str) -> List[str]:
            return sorted(e for e in self.state if e.split(".")[0] in domains)

        return {"switchable": of(*SWITCHABLE), "lights": of("light"), "runnable": of(*RUN_SERVICES)}
