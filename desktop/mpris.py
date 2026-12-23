"""What music players on a Linux desktop have in common (MPRIS, over D-Bus)."""

from __future__ import annotations

import asyncio
from typing import List, Optional, Tuple

import dbusproto

PREFIX = "org.mpris.MediaPlayer2."
PATH = "/org/mpris/MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
PROPERTIES = "org.freedesktop.DBus.Properties"
IGNORED = {PREFIX + "playerctld"}  # repeats another player
METHODS = {"playpause": "PlayPause", "nexttrack": "Next", "prevtrack": "Previous", "stop": "Stop"}


def app_name(name: str) -> str:
    """'org.mpris.MediaPlayer2.firefox.instance_1' -> 'firefox'"""
    return name[len(PREFIX):].split(".")[0]


async def list_players(bus: dbusproto.SessionBus) -> List[Tuple[str, str]]:
    """(address on the bus, name) of every open player."""
    players = []
    for name in (await bus.ask("ListNames"))[0]:
        if name.startswith(PREFIX) and name not in IGNORED:
            try:
                players.append(((await bus.ask("GetNameOwner", "s", name))[0], name))
            except dbusproto.DBusError:
                pass  # just closed
    return players


class MediaKeys:
    """Play/pause, next, previous and stop, for the player that's playing or else the one used last."""

    def __init__(self) -> None:
        self._last = ""

    async def press(self, key: str) -> Optional[str]:
        """Returns the player's name, None if none is open. Raises OSError without a desktop session."""
        bus = await dbusproto.SessionBus.connect()
        try:
            players = await list_players(bus)
            if not players:
                return None
            owner, name = next((p for p in players if p[0] == self._last), players[0])
            for candidate in players:
                try:
                    status = await bus.call(candidate[0], PATH, PROPERTIES, "Get", "ss", PLAYER, "PlaybackStatus", timeout=2)
                except (dbusproto.DBusError, asyncio.TimeoutError):
                    continue
                if status == ["Playing"]:
                    owner, name = candidate
                    break
            self._last = owner
            await bus.call(owner, PATH, PLAYER, METHODS[key])
            return app_name(name)
        finally:
            await bus.close()
