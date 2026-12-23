"""The music or video playing on this PC, from Spotify, a browser or most other players, and the volume.

Linux players share a standard (MPRIS) on the desktop's session bus, and report changes there as they happen.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import dbusproto
from actions import USER_AGENT, ActionResult

from .base import Integration, IntegrationError, Op

PREFIX = "org.mpris.MediaPlayer2."
PATH = "/org/mpris/MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
PROPERTIES = "org.freedesktop.DBus.Properties"
IGNORED = {PREFIX + "playerctld"}  # repeats another player
MAX_COVER_BYTES = 1536 * 1024
VERBS = {"play": ("PlayPause", "Play/pause"), "next": ("Next", "Next song"), "previous": ("Previous", "Previous song")}


# The sound system has no D-Bus interface, but comes with one of these.
VOLUME_COMMANDS = {
    "wpctl": {
        "volume_up": ["set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "5%+"],
        "volume_down": ["set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"],
        "volume_mute": ["set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"],
    },
    "pactl": {
        "volume_up": ["set-sink-volume", "@DEFAULT_SINK@", "+5%"],
        "volume_down": ["set-sink-volume", "@DEFAULT_SINK@", "-5%"],
        "volume_mute": ["set-sink-mute", "@DEFAULT_SINK@", "toggle"],
    },
}
VOLUME_MESSAGES = {"volume_up": "Volume up", "volume_down": "Volume down", "volume_mute": "Sound on/off"}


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


async def change_volume(op: str) -> ActionResult:
    tool = next((t for t in VOLUME_COMMANDS if shutil.which(t)), None)
    if tool is None:
        return ActionResult(False, "This PC's sound system can't be controlled (no PipeWire or PulseAudio tools)")
    proc = await asyncio.create_subprocess_exec(
        tool, *VOLUME_COMMANDS[tool][op],
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), 5)
    except asyncio.TimeoutError:
        proc.kill()
        return ActionResult(False, "The sound system did not react")
    if proc.returncode:
        return ActionResult(False, f"Volume: {err.decode(errors='replace').strip()[:120] or 'failed'}")
    return ActionResult(True, VOLUME_MESSAGES[op])


def fetch_cover(url: str) -> Optional[bytes]:
    """Players give a file they saved, or a web address (Spotify)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "file":
        path = Path(urllib.parse.unquote(parts.path))
        if not path.is_file() or path.stat().st_size > MAX_COVER_BYTES:
            return None
        return path.read_bytes()
    if parts.scheme == "https":
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=8) as resp:
            data = resp.read(MAX_COVER_BYTES + 1)
        return data if len(data) <= MAX_COVER_BYTES else None
    return None


class MusicIntegration(Integration):
    name = "music"
    title = "Music and volume"
    description = "Song title, cover and play/pause for Spotify, browsers and most other players on this PC, and its volume. Linux only."
    on_by_default = sys.platform.startswith("linux")  # nothing to set up
    ops = {
        "play": Op("Play/pause, showing the cover", stateful=True),
        "next": Op("Next song"),
        "previous": Op("Previous song"),
        "volume_up": Op("Volume up"),
        "volume_down": Op("Volume down"),
        "volume_mute": Op("Sound on/off"),
    }
    live = {"song": "Song title", "artist": "Artist"}

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._bus: Optional[dbusproto.SessionBus] = None
        self._players: Dict[str, Dict[str, Any]] = {}  # by address on the bus; the last one changed most recently
        self._cover_task: Optional[asyncio.Task] = None
        self._cover_url = ""
        self.cover: Optional[bytes] = None

    async def cleanup(self) -> None:
        if self._cover_task is not None:
            self._cover_task.cancel()
            self._cover_task = None
        self._cover_url, self.cover = "", None
        self._players = {}
        bus, self._bus = self._bus, None
        if bus is not None:
            await bus.close()

    async def session(self) -> None:
        if not sys.platform.startswith("linux"):
            raise IntegrationError("This only works on Linux")
        self._bus = bus = await dbusproto.SessionBus.connect()
        # Listen first, so no change is missed in between
        await bus.match(f"type='signal',interface='{PROPERTIES}',member='PropertiesChanged',path='{PATH}'")
        await bus.match(f"type='signal',sender='{dbusproto.BUS}',member='NameOwnerChanged',arg0namespace='{PREFIX[:-1]}'")
        for owner, name in await list_players(bus):
            await self._read_player(owner, name)
        self.set_status("connected")
        self._show()
        while (msg := await bus.signals.get()) is not None:
            if msg.fields.get("member") == "NameOwnerChanged":
                name, old, new = msg.body
                if name in IGNORED:
                    continue
                self._players.pop(old, None)
                if new:
                    await self._read_player(new, name)
            elif msg.fields.get("sender") in self._players and msg.body[0] == PLAYER:
                sender = msg.fields["sender"]
                await self._read_player(sender, self._players[sender]["name"])
            self._show()
        raise ConnectionError("the session bus closed the connection")

    async def _read_player(self, owner: str, name: str) -> None:
        """Read all of it: some players only announce that something changed, not what."""
        assert self._bus is not None
        try:
            now = (await self._bus.call(owner, PATH, PROPERTIES, "GetAll", "s", PLAYER, timeout=2))[0]
        except (dbusproto.DBusError, asyncio.TimeoutError) as exc:
            self.log.debug("%s: %s", name, exc)
            now = {}  # keep it: a player may announce itself before it can answer
        meta = now.get("Metadata") or {}
        artist = meta.get("xesam:artist") or ""
        player = {
            "name": name,
            "status": now.get("PlaybackStatus") or "",
            "title": str(meta.get("xesam:title") or ""),
            "artist": ", ".join(artist) if isinstance(artist, list) else str(artist),
            "cover": str(meta.get("mpris:artUrl") or ""),
        }
        if self._players.get(owner) != player:  # not for e.g. the volume
            self._players.pop(owner, None)
            self._players[owner] = player

    def _show(self) -> None:
        """Show the player that's playing, else the one used last."""
        recent = [{**p, "owner": owner} for owner, p in reversed(self._players.items()) if p["status"]]
        new: Dict[str, Any] = next((p for p in recent if p["status"] == "Playing"), recent[0] if recent else {})
        if new == self.state:
            return
        url = new.get("cover", "")
        if url != self._cover_url:
            self._cover_url, self.cover = url, None
            if self._cover_task is not None:
                self._cover_task.cancel()
            self._cover_task = asyncio.get_running_loop().create_task(self._load_cover(url)) if url else None
        self.state = new
        self.changed()

    async def _load_cover(self, url: str) -> None:
        try:
            cover = await asyncio.to_thread(fetch_cover, url)
        except (OSError, ValueError) as exc:
            self.log.info("no cover: %s", exc)
            return
        if url == self._cover_url:
            self.cover = cover
            self.changed()

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        return self.state.get("status") == "Playing"

    def live_value(self, token: str) -> Optional[str]:
        return self.state.get("title" if token == "song" else "artist") or None

    def live_picture(self, action: Dict[str, Any]) -> Optional[bytes]:
        return self.cover if action.get("op") == "play" else None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op in VOLUME_MESSAGES:
            return await change_volume(op)
        if self._bus is None or not self.state:
            return ActionResult(False, "Nothing is playing")
        method, message = VERBS[op]
        try:
            await self._bus.call(self.state["owner"], PATH, PLAYER, method)
        except (dbusproto.DBusError, asyncio.TimeoutError) as exc:
            return ActionResult(False, f"{app_name(self.state.get('name', PREFIX))}: {exc or 'did not react'}")
        return ActionResult(True, message)

    async def options(self) -> Dict[str, List[str]]:
        return {}
