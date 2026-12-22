"""Google Nest Hub (or any Cast display): shows DummyDeck's browser deck on it.

DummyDeck asks the display to open its /deck page through DashCast, a public
Cast app that loads a web page. The link carries a deck-only cast key (see
cast_deck_url in dummydeck_server.py), so the display can show pads and press
them but never sees the PIN or reaches Config Studio. A watchdog re-casts when
the display drops back to its clock or photo frame.

Needs the optional package pychromecast (pip install pychromecast). Its calls
block, so they run in worker threads.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, mode_target

DASHCAST_APP_ID = "84912283"
STATE_POLL_SECONDS = 2.0
DISCOVERY_SECONDS = 8.0


def _pychromecast():
    try:
        import pychromecast  # type: ignore
        from pychromecast.controllers.dashcast import DashCastController  # type: ignore
    except ImportError:
        raise IntegrationError('Needs the pychromecast package: run "pip install pychromecast" and restart DummyDeck') from None
    return pychromecast, DashCastController


def _found(names: List[str]) -> str:
    return ("Found: " + ", ".join(names)) if names else "No Cast displays answered on this network"


class NestHubIntegration(Integration):
    name = "nesthub"
    title = "Nest Hub"
    description = "Shows the deck on a Google Nest Hub or other Cast display. Needs: pip install pychromecast."
    fields = [
        Field("device", "Display name", "", help="Exactly as in the Google Home app, e.g. Office display. Leave empty to list displays."),
        Field("auto_cast", "Cast when DummyDeck starts", True, "checkbox"),
        Field("watch", "Re-cast if the display leaves the deck", True, "checkbox"),
        Field("interval", "Check every (seconds)", 30, "number"),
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
        self._cast = None
        self._dash = None
        self._browser = None
        self._pc = None
        self.want: Optional[bool] = None  # None: follow auto_cast; then whatever the last press asked
        self._last_cast = 0.0

    # ------------------------------------------------------------------ helpers

    @property
    def device(self) -> str:
        return str(self.settings.get("device", "")).strip()

    @property
    def casting(self) -> bool:
        cast = self._cast
        return cast is not None and getattr(cast, "app_id", None) == DASHCAST_APP_ID

    def _discover_names(self) -> List[str]:
        pc = self._pc
        casts, browser = pc.get_chromecasts(timeout=DISCOVERY_SECONDS)
        try:
            return sorted({c.name for c in casts if c.name}, key=str.lower)
        finally:
            pc.discovery.stop_discovery(browser)

    def _cast_blocking(self, url: str, mute: bool) -> None:
        cast, dash = self._cast, self._dash
        prev = None
        if mute and cast.status is not None:
            try:
                prev = cast.status.volume_level
                cast.set_volume(0.0)
                time.sleep(0.3)
            except Exception:
                prev = None
        # force: open the deck as the whole page, not in DashCast's iframe (the deck refuses framing).
        dash.load_url(url, force=True)
        if prev is not None:
            time.sleep(1.5)
            try:
                cast.set_volume(prev)
            except Exception:
                pass

    async def _cast_now(self) -> None:
        url = self.manager.deck_url(self.device, str(self.settings.get("address", "")))
        self._last_cast = time.monotonic()
        self.log.info("Casting the deck to %s", self.device)
        await asyncio.to_thread(self._cast_blocking, url, bool(self.settings.get("mute_on_cast")))

    def _refresh_state(self) -> None:
        casting = self.casting
        if self.state.get("casting") != casting:
            self.state = {"casting": casting}
            self.changed()
        self.set_status("connected", "Showing the deck" if casting else "Connected, not casting")

    # ------------------------------------------------------------------ session

    async def session(self) -> None:
        self._pc, dash_cls = _pychromecast()
        if not self.device:
            names = await asyncio.to_thread(self._discover_names)
            raise IntegrationError("Type the display's name. " + _found(names))
        casts, self._browser = await asyncio.to_thread(
            self._pc.get_listed_chromecasts, friendly_names=[self.device], discovery_timeout=DISCOVERY_SECONDS
        )
        if not casts:
            await asyncio.to_thread(self._pc.discovery.stop_discovery, self._browser)
            self._browser = None
            names = await asyncio.to_thread(self._discover_names)
            raise IntegrationError(f"'{self.device}' not found. " + _found(names))
        cast = casts[0]
        await asyncio.to_thread(cast.wait, 15)
        dash = dash_cls()
        cast.register_handler(dash)
        self._cast, self._dash = cast, dash

        if self.want is None:
            self.want = bool(self.settings.get("auto_cast", True))
        if self.want and not self.casting:
            await self._cast_now()
        self._refresh_state()

        interval = max(self.min_interval, int(self.settings.get("interval", 30) or 0))
        while True:
            await asyncio.sleep(STATE_POLL_SECONDS)
            self._refresh_state()
            if (
                self.want
                and self.settings.get("watch", True)
                and not self.casting
                and time.monotonic() - self._last_cast >= interval
            ):
                await self._cast_now()

    async def cleanup(self) -> None:
        cast, browser = self._cast, self._browser
        self._cast = self._dash = self._browser = None
        if cast is not None:
            try:
                await asyncio.to_thread(cast.disconnect, 5)
            except Exception:
                pass
        if browser is not None and self._pc is not None:
            try:
                await asyncio.to_thread(self._pc.discovery.stop_discovery, browser)
            except Exception:
                pass

    async def stop(self) -> None:
        # Turning the integration off (or DummyDeck quitting) takes the deck off the display.
        if self.casting:
            try:
                await asyncio.wait_for(asyncio.to_thread(self._cast.quit_app), 5)
            except Exception:
                pass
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
            await asyncio.to_thread(self._cast.quit_app)
            msg = f"Stopped casting to {self.device}"
        self._refresh_state()
        return ActionResult(True, msg)
