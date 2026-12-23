"""Heart rate from Pulsoid or HypeRate, which get it from a watch or chest strap. Both send every beat count at once.

Pulsoid signs in with a code. HypeRate has no sign-in for other apps: it needs an API key and the ID its app shows.
"""

from __future__ import annotations

import asyncio
import json
import time
import urllib.parse
from typing import Any, Dict, Optional

import wsproto
from actions import ActionResult

from .base import Field, Integration, IntegrationError, Op
from .signin import CodeSignIn

QUIET_SECONDS = 30  # without news the monitor is off
CALM_DOWN = 5  # beats below "high" before it counts as over, so it doesn't flicker

COMMON = [
    Field("high", "High from (beats per minute)", 110, "number", "The pad lights up, and can press another pad, from here"),
    Field("obs_source", "Show in OBS text source", "", "text", "Name of a text source in OBS, to put your heart rate on stream (optional)"),
    Field("obs_text", "Text in OBS", "♥ {heart}", "text", "{heart} becomes the number"),
]
OPS = {"rate": Op("Heart rate (lights up when high)", stateful=True)}
LIVE = {"heart": "Heart rate"}


class HeartRate(Integration):
    ops = OPS
    live = LIVE

    async def cleanup(self) -> None:
        if self.state.get("heart"):  # don't leave the last number on stream
            await self._show(None)

    async def _listen(self, ws: wsproto.WebSocketConnection) -> None:
        """Follow the messages until the connection ends."""
        self.state = {"heart": None, "high": False}
        heard = time.monotonic()
        waiting: Optional[asyncio.Task] = None
        try:
            while True:
                if waiting is None:
                    waiting = asyncio.create_task(ws.recv_json())
                await asyncio.wait({waiting}, timeout=1)
                if waiting.done():
                    message, waiting = waiting.result(), None
                    rate = self.read(message) if isinstance(message, dict) else None
                    if rate is not None:
                        heard = time.monotonic()
                        await self._set(rate if rate > 0 else None)
                elif time.monotonic() - heard > QUIET_SECONDS:
                    await self._set(None)
        finally:
            if waiting is not None:
                waiting.cancel()
            await ws.close()

    def read(self, message: Dict[str, Any]) -> Optional[int]:
        """The heart rate in a message, 0 for "no signal", None for other messages."""
        raise NotImplementedError

    async def _set(self, rate: Optional[int]) -> None:
        limit = float(self.settings.get("high") or 110)
        high = rate is not None and rate >= (limit - CALM_DOWN if self.state["high"] else limit)
        new = {"heart": rate, "high": high}
        if new == self.state:
            return
        self.state = new
        self.changed()
        await self._show(rate)

    async def _show(self, rate: Optional[int]) -> None:
        source, obs = str(self.settings.get("obs_source") or "").strip(), self.manager.instances["obs"]
        if not source or not obs.connected:
            return
        text = str(self.settings.get("obs_text") or "{heart}").replace("{heart}", str(rate)) if rate else ""
        result = await obs.execute({"type": "obs", "op": "text", "input": source, "text": text})
        if not result.ok:
            self.log.info("OBS: %s", result.message)

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        return bool(self.state.get("high"))

    def live_value(self, token: str) -> Optional[str]:
        rate = self.state.get("heart")
        return str(rate) if rate else None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        rate = self.state.get("heart")
        return ActionResult(True, f"{rate} beats per minute") if rate else ActionResult(False, "No heart rate yet. Is the monitor on?")


class PulsoidIntegration(HeartRate, CodeSignIn):
    name = "pulsoid"
    title = "Heart rate: Pulsoid"
    description = "Your heart rate on pads and in OBS, from Pulsoid. Sign in, or paste a token."
    fields = [
        Field("client_id", "Client ID", "", "text", "To use Sign in. Create an API client at pulsoid.net/ui/api-clients"),
        Field("token", "Or: access token", "", "password", "Instead of signing in. Made at pulsoid.net/ui/keys"),
        *COMMON,
    ]
    triggers = {"rate": "Heart rate is high (Pulsoid)"}

    SERVICE = "Pulsoid"
    DEVICE_URL = "https://pulsoid.net/oauth2/device_authorization"
    TOKEN_URL = "https://pulsoid.net/oauth2/token"
    SCOPES = ["data:heart_rate:read"]
    CHECK_URL = "https://dev.pulsoid.net/api/v1/token/validate"
    DATA_URL = "wss://dev.pulsoid.net/api/v1/data/real_time"

    def missing_settings(self) -> list:
        return [] if self.settings.get("token") else super().missing_settings()

    async def login(self) -> Dict[str, Any]:
        if not str(self.settings.get("client_id") or "").strip():
            raise IntegrationError("Enter a Client ID and save first")
        return await super().login()

    def api_headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.settings.get('token') or self.settings.get('access_token', '')}"}

    async def _refresh(self) -> None:
        if self.settings.get("token"):
            raise IntegrationError("Pulsoid doesn't accept the access token. Paste a new one, or empty the field and sign in")
        await super()._refresh()

    async def session(self) -> None:
        await self.call_api("GET", self.CHECK_URL)
        ws = await wsproto.connect(self.DATA_URL, headers=self.api_headers())
        self.login_name = "Pulsoid"
        self.set_status("connected")
        await self._listen(ws)

    def read(self, message: Dict[str, Any]) -> Optional[int]:
        rate = (message.get("data") or {}).get("heart_rate")
        return int(rate) if isinstance(rate, (int, float)) else None

    def describe_extra(self) -> Dict[str, Any]:
        extra = super().describe_extra()
        if self.settings.get("token"):
            extra["signed_in_as"] = ""  # there's nothing to sign out of
        return extra


class HypeRateIntegration(HeartRate):
    name = "hyperate"
    title = "Heart rate: HypeRate"
    description = "Your heart rate on pads and in OBS, from HypeRate. HypeRate has no sign-in for other apps, so it needs your ID and an API key."
    fields = [
        Field("device_id", "HypeRate ID", "", "text", "The short code in the HypeRate app, or the link it shares"),
        Field("api_key", "API key", "", "password", "Request one at hyperate.io/api"),
        *COMMON,
    ]
    required = ["device_id", "api_key"]
    triggers = {"rate": "Heart rate is high (HypeRate)"}

    DATA_URL = "wss://app.hyperate.io/socket/websocket"
    KEEP_ALIVE = 10

    async def session(self) -> None:
        topic = "hr:" + str(self.settings["device_id"]).strip().rstrip("/").rsplit("/", 1)[-1].partition("?")[0]
        ws = await wsproto.connect(f"{self.DATA_URL}?{urllib.parse.urlencode({'token': str(self.settings['api_key']).strip()})}")
        await ws.send_json({"topic": topic, "event": "phx_join", "payload": {}, "ref": 0})
        self.set_status("connected")
        alive = asyncio.create_task(self._keep_alive(ws))
        try:
            await self._listen(ws)
        finally:
            alive.cancel()

    async def _keep_alive(self, ws: wsproto.WebSocketConnection) -> None:
        while True:
            await asyncio.sleep(self.KEEP_ALIVE)
            await ws.send_json({"topic": "phoenix", "event": "heartbeat", "payload": {}, "ref": 0})

    def read(self, message: Dict[str, Any]) -> Optional[int]:
        payload = message.get("payload") or {}
        if message.get("event") == "phx_reply" and payload.get("status") == "error":
            raise IntegrationError(f"HypeRate refused the ID: {json.dumps(payload.get('response'))[:120]}")
        rate = payload.get("hr") if message.get("event") == "hr_update" else None
        return int(rate) if isinstance(rate, (int, float)) else None
