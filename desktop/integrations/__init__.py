"""DummyDeck integrations: persistent connections to streaming apps.

Each integration adds an action type (its name), e.g.
    {"type": "obs", "op": "scene", "scene": "Main"}
and can report whether a button is "on" so phones can light it up.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict, List, Optional, Type

from actions import ActionResult

from .base import SECRET_MASK, Integration, IntegrationError
from .discord import DiscordIntegration
from .dummylauncher import DummyLauncherIntegration
from .dummypsc import DummyPSCIntegration
from .dummytuber import DummyTuberIntegration
from .games import GameLauncher
from .goxlr import GoXLRAppIntegration, GoXLRUtilityIntegration
from .heartrate import HypeRateIntegration, PulsoidIntegration
from .homeassistant import HomeAssistantIntegration
from .hue import HueIntegration
from .lan_lights import GoveeIntegration, LIFXIntegration, NanoleafIntegration
from .lights import KeyLightIntegration, WLEDIntegration
from .midi import MIDIIntegration
from .music import MusicIntegration
from .nesthub import NestHubIntegration
from .obs import OBSIntegration
from .pc import PCIntegration
from .steam import SteamIntegration
from .streamerbot import StreamerBotIntegration
from .timer import TimerIntegration
from .twitch import TwitchIntegration
from .vts import VTubeStudioIntegration
from .warudo import WarudoIntegration

log = logging.getLogger("dummydeck.integrations")

REGISTRY: Dict[str, Type[Integration]] = {
    cls.name: cls
    for cls in (
        OBSIntegration,
        VTubeStudioIntegration,
        WarudoIntegration,
        DummyTuberIntegration,
        DummyPSCIntegration,
        DummyLauncherIntegration,
        SteamIntegration,
        TwitchIntegration,
        DiscordIntegration,
        HomeAssistantIntegration,
        HueIntegration,
        KeyLightIntegration,
        WLEDIntegration,
        NanoleafIntegration,
        GoveeIntegration,
        LIFXIntegration,
        MusicIntegration,
        PCIntegration,
        MIDIIntegration,
        TimerIntegration,
        PulsoidIntegration,
        HypeRateIntegration,
        GoXLRUtilityIntegration,
        GoXLRAppIntegration,
        StreamerBotIntegration,
        NestHubIntegration,
    )
}

INTEGRATION_TYPES = set(REGISTRY)


class IntegrationManager:
    """Owns every integration, persists their settings and fans out state changes."""

    def __init__(
        self,
        settings: Dict[str, Dict[str, Any]],
        save: Callable[[Dict[str, Dict[str, Any]]], None],
        on_change: Optional[Callable[[], Awaitable[None]]] = None,
        registry: Optional[Dict[str, Type[Integration]]] = None,
        deck_url: Optional[Callable[[str, str], str]] = None,
        on_game: Optional[Callable[[str, bool], None]] = None,
        on_combo: Optional[Callable[..., None]] = None,
        on_knob: Optional[Callable[[str, int], None]] = None,
    ) -> None:
        self._save = save
        # Builds the browser-deck link a cast display opens: deck_url(device_name, host_override).
        self.deck_url = deck_url or (lambda name, host="": f"http://{host or '127.0.0.1'}:8790/deck")
        self.on_change = on_change
        self.on_game = on_game or (lambda key, started: None)  # DummyLauncher or Steam saw a game start or end
        self.on_combo = on_combo or (lambda combo, app="", op="": None)  # a button combination in DummyController, or a MIDI key
        self.on_knob = on_knob or (lambda control, percent: None)  # a MIDI knob or slider was moved
        self.registry = registry or REGISTRY
        self.instances: Dict[str, Integration] = {
            name: cls(self, dict(settings.get(name, {}))) for name, cls in self.registry.items()
        }
        self._notify_pending = False

    # ------------------------------------------------------------------ lifecycle

    async def start_all(self) -> None:
        for inst in self.instances.values():
            inst.start()

    async def stop_all(self) -> None:
        await asyncio.gather(*(inst.stop() for inst in self.instances.values()), return_exceptions=True)

    def save(self) -> None:
        data = {}
        for name, inst in self.instances.items():
            data[name] = dict(inst.settings, enabled=inst.enabled)
        self._save(data)

    def check_settings(self, name: str, settings: Dict[str, Any]) -> Dict[str, Any]:
        """The settings this app knows, as the right kind of value. An app that's unknown here has none."""
        inst = self.instances.get(name)
        fields = {f.key: f for f in inst.fields} if inst else {}
        clean: Dict[str, Any] = {}
        for key, value in (settings or {}).items():
            f = fields.get(key)
            if f is None:
                continue
            if f.secret and value == SECRET_MASK:
                continue  # unchanged
            if f.kind == "number":
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    raise ValueError(f"{f.label} must be a number") from None
            elif f.kind == "checkbox":
                # JSON true/false from Studio; tolerate "false"/"0"/"off" from hand-written requests.
                value = value if isinstance(value, bool) else str(value).strip().lower() in {"1", "true", "yes", "on"}
            else:
                value = str(value).strip()
            clean[key] = value
        return clean

    async def update(self, name: str, enabled: Optional[bool], settings: Dict[str, Any]) -> Integration:
        inst = self._get(name)
        clean = self.check_settings(name, settings)
        await inst.stop()
        inst.settings.update(clean)
        if enabled is not None:
            inst.enabled = bool(enabled)
        self.save()
        if inst.enabled:
            inst.start()
        else:
            inst.set_status("disabled")
        return inst

    def _get(self, name: str) -> Integration:
        inst = self.instances.get(name)
        if inst is None:
            raise KeyError(name)
        return inst

    # ------------------------------------------------------------------ games

    @property
    def launchers(self) -> List[GameLauncher]:
        return [i for i in self.instances.values() if isinstance(i, GameLauncher)]

    def running_game(self) -> Optional[str]:
        """Its title."""
        return next(filter(None, (i.running_title() for i in self.launchers)), None)

    def is_live(self) -> bool:
        """Whether OBS or Twitch says you're streaming."""
        return any(self.button_state({"type": app, "op": op, "mode": "toggle"}) for app, op in (("obs", "stream"), ("twitch", "live")) if app in self.instances)

    # ------------------------------------------------------------------ actions

    def handles(self, action_type: str) -> bool:
        return action_type in self.instances

    async def execute(self, action: Dict[str, Any]) -> ActionResult:
        inst = self.instances.get(str(action.get("type", "")))
        if inst is None:
            return ActionResult(False, f"Unknown integration {action.get('type')!r}")
        res = await inst.execute(action)
        return res

    def button_state(self, action: Dict[str, Any]) -> Optional[bool]:
        inst = self.instances.get(str(action.get("type", "")))
        if inst is None or not inst.connected:
            return None
        op = inst.ops.get(str(action.get("op", "")))
        if op is None or not op.stateful:
            return None
        try:
            return inst.is_active(action)
        except Exception:
            log.debug("is_active failed", exc_info=True)
            return None

    def live_text(self, token: str) -> Optional[str]:
        """What a label's {token} shows now. "–" while there's nothing to show, None if it isn't one of ours."""
        prefix = token.partition(":")[0]
        found = [i for i in self.instances.values() if token in i.live or (":" in token and any(t.startswith(prefix + ":") for t in i.live))]
        # two apps can offer the same one, e.g. a heart rate
        return next(filter(None, (i.live_value(token) for i in found if i.connected)), "–") if found else None

    def live_picture(self, action: Dict[str, Any]) -> Optional[bytes]:
        inst = self.instances.get(str(action.get("type", "")))
        return inst.live_picture(action) if inst is not None and inst.connected else None

    # ------------------------------------------------------------------ notifications

    def status_changed(self, inst: Integration) -> None:
        self._schedule_notify()

    def state_changed(self, inst: Integration) -> None:
        self._schedule_notify()

    def _schedule_notify(self) -> None:
        """Coalesce bursts of changes into one notification per loop tick."""
        if self.on_change is None or self._notify_pending:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._notify_pending = True

        async def _run() -> None:
            await asyncio.sleep(0)
            self._notify_pending = False
            try:
                await self.on_change()
            except Exception:
                log.exception("state change handler failed")

        self._notify_task = loop.create_task(_run())  # kept, or Python may drop it before it runs

    def describe(self) -> List[Dict[str, Any]]:
        return [inst.describe() for inst in self.instances.values()]


__all__ = ["IntegrationManager", "Integration", "IntegrationError", "REGISTRY", "INTEGRATION_TYPES"]
