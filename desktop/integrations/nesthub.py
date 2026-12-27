"""Google Nest Hub (or any Cast display): shows DummyDeck's browser deck on it.

DummyDeck asks the display to open its /deck page through DashCast, a public
Cast app that loads a web page. The link carries a deck-only cast key (see
cast_deck_url in dummydeck_server.py), so the display can show pads and press
them but never sees the PIN or reaches Config Studio. If the display drops
back to its clock or photo frame, the deck is cast again.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any, Dict, Optional

import castproto
from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, mode_target

DISCOVERY_SECONDS = 6.0
CHIME_SECONDS = 1.5


class NestHubIntegration(Integration):
    name = "nesthub"
    title = "Nest Hub"
    description = "Shows the deck on a Google Nest Hub or other Cast display."
    fields = [
        Field("device", "Display name", "", help="Exactly as in the Google Home app, e.g. Office display. Leave empty to list displays."),
        Field("auto_cast", "Cast when DummyDeck starts", True, "checkbox"),
        Field("watch", "Re-cast if the display leaves the deck", True, "checkbox"),
        Field("interval", "Wait before re-casting (seconds)", 30, "number"),
        Field("mute_on_cast", "Mute the cast chime", False, "checkbox"),
        Field("address", "This PC's address", "", help="Only if the display can't reach the address DummyDeck picks"),
    ]
    ops = {
        "cast": Op("Cast deck", [MODE_PARAM], stateful=True),
    }
    retry_max = 60.0
    min_interval = 10

    def __init__(self, manager, settings: Dict[str, Any]) -> None:
        super().__init__(manager, settings)
        self._cast: Optional[castproto.Cast] = None
        self._news: Optional[asyncio.Event] = None
        self.want: Optional[bool] = None  # None: follow auto_cast; then whatever the last press asked
        self._last_cast = 0.0

    @property
    def device(self) -> str:
        return str(self.settings.get("device", "")).strip()

    @property
    def casting(self) -> bool:
        return self._cast is not None and self._cast.app_id == castproto.DASHCAST

    async def _cast_now(self) -> None:
        cast = self._connected()
        url = self.manager.deck_url(self.device, str(self.settings.get("address", "")))
        self._last_cast = time.monotonic()
        self.log.info("Casting the deck to %s", self.device)
        before = cast.volume if self.settings.get("mute_on_cast") else None
        if before is None:
            await cast.show_page(url)
            return
        await cast.set_volume(0.0)
        try:
            await cast.show_page(url)
            await asyncio.sleep(CHIME_SECONDS)
        finally:
            await cast.set_volume(before)

    def _connected(self) -> castproto.Cast:
        if self._cast is None:
            raise IntegrationError("The display isn't connected")
        return self._cast

    def _refresh_state(self) -> None:
        if self._news is not None:
            self._news.set()
        if self._cast is None or self._cast.lost.is_set():
            return
        casting = self.casting
        if self.state.get("casting") != casting:
            self.state = {"casting": casting}
            self.changed()
        self.set_status("connected", "Showing the deck" if casting else "Connected, not casting")

    # ------------------------------------------------------------------ session

    async def session(self) -> None:
        try:
            await self._session()
        except castproto.CastError as exc:
            raise IntegrationError(str(exc)) from exc

    async def _session(self) -> None:
        found = await castproto.discover(self.device, DISCOVERY_SECONDS)
        display = next((d for d in found if d.name.casefold() == self.device.casefold()), None)
        if display is None:
            names = "Found: " + ", ".join(d.name for d in found) if found else "No Cast displays answered on this network"
            raise IntegrationError((f"'{self.device}' not found. " if self.device else "Type the display's name. ") + names)
        self._news = asyncio.Event()
        self._cast = cast = castproto.Cast(self._refresh_state)
        await cast.connect(display.host, display.port)
        self._refresh_state()

        if self.want is None:
            self.want = bool(self.settings.get("auto_cast", True))
        if self.want and not self.casting:
            await self._cast_now()
        while not cast.lost.is_set():
            # The display says when it shows something else. Then it gets a moment, as somebody may be using it
            self._news.clear()
            left = None
            if self.want and self.settings.get("watch", True) and not self.casting:
                interval = max(self.min_interval, int(self.settings.get("interval", 30) or 0))
                left = self._last_cast + interval - time.monotonic()
                if left <= 0:
                    await self._cast_now()
                    continue
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._news.wait(), left)
        raise ConnectionError("the display closed the connection")

    async def cleanup(self) -> None:
        cast, self._cast = self._cast, None
        if cast is not None:
            await cast.close()

    async def stop(self) -> None:
        # Turning the integration off (or DummyDeck quitting) takes the deck off the display.
        if self.casting:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._connected().stop_app(), 5)
        self.want = None
        await super().stop()

    # ------------------------------------------------------------------ actions

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        return self.casting if action.get("op") == "cast" else None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if mode_target(a.get("mode", "toggle"), self.casting):
            self.want = True
            await self._cast_now()
            msg = f"Casting the deck to {self.device}"
        else:
            self.want = False
            await self._connected().stop_app()
            msg = f"Stopped casting to {self.device}"
        self._refresh_state()
        return ActionResult(True, msg)
