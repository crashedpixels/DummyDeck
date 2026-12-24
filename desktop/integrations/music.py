"""The music or video playing on this PC, from Spotify, a browser or most other players, and the volume.

Linux players share a standard (MPRIS) on the desktop's session bus, and report changes there as they happen.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import dbusproto
from actions import USER_AGENT, ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, mode_target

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
        "volume_set": ["set-volume", "@DEFAULT_AUDIO_SINK@"],
        "volume_mute": ["set-mute", "@DEFAULT_AUDIO_SINK@"],
        "mic_mute": ["set-mute", "@DEFAULT_AUDIO_SOURCE@"],
    },
    "pactl": {
        "volume_up": ["set-sink-volume", "@DEFAULT_SINK@", "+5%"],
        "volume_down": ["set-sink-volume", "@DEFAULT_SINK@", "-5%"],
        "volume_set": ["set-sink-volume", "@DEFAULT_SINK@"],
        "volume_mute": ["set-sink-mute", "@DEFAULT_SINK@"],
        "mic_mute": ["set-source-mute", "@DEFAULT_SOURCE@"],
    },
}
MUTE_QUESTIONS = {
    "wpctl": {"volume_mute": ["get-volume", "@DEFAULT_AUDIO_SINK@"], "mic_mute": ["get-volume", "@DEFAULT_AUDIO_SOURCE@"]},
    "pactl": {"volume_mute": ["get-sink-mute", "@DEFAULT_SINK@"], "mic_mute": ["get-source-mute", "@DEFAULT_SOURCE@"]},
}
MUTED = re.compile(r"\[MUTED\]|Mute: yes")
SOUND_CHANGED = re.compile(r" on (sink|source|server)\b(?!-)")  # not the apps playing or recording
APP_CHANGED = " on sink-input "
RUNNING_GAME = "Running game"
UNHELPFUL_NAMES = {"", "chromium", "webrtc voiceengine", "electron", "audio stream", "sdl application", "playback"}  # shared by many apps
GAME_MARKS = (b"SteamAppId=", b"SteamGameId=", b"UMU_ID=", b"GAMEID=")  # Steam and DummyLauncher start games with these set
SOUND_FILES = {".wav", ".ogg", ".oga", ".opus", ".flac", ".mp3"}
PLAYERS = ("pw-play", "paplay")  # these come with the sound system too
APP = Param("app", "App (open it and play something to see it here)", options="apps")
MAX_SOUNDS = 8  # at once
SOUND_POLL_SECONDS = 5  # where the sound system can't report changes


def app_name(name: str) -> str:
    """'org.mpris.MediaPlayer2.firefox.instance_1' -> 'firefox'"""
    return name[len(PREFIX):].split(".")[0]


async def list_players(bus: dbusproto.Bus) -> List[Tuple[str, str]]:
    """(address on the bus, name) of every open player."""
    players = []
    for name in (await bus.ask("ListNames"))[0]:
        if name.startswith(PREFIX) and name not in IGNORED:
            try:
                players.append(((await bus.ask("GetNameOwner", "s", name))[0], name))
            except dbusproto.DBusError:
                pass  # just closed
    return players


def english() -> Dict[str, str]:
    return {**os.environ, "LC_ALL": "C"}


async def sound_tool(tool: str, arguments: List[str]) -> str:
    """Run the sound system's own tool and return what it printed."""
    proc = await asyncio.create_subprocess_exec(
        tool, *arguments, env=english(),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 5)
    except asyncio.TimeoutError:
        proc.kill()
        raise IntegrationError("the sound system did not react") from None
    if proc.returncode:
        raise IntegrationError(err.decode(errors="replace").strip()[:120] or "the sound system failed")
    return out.decode(errors="replace")


async def ask_sound(commands: Dict[str, Dict[str, List[str]]], op: str, *extra: str) -> str:
    """Use the first tool that works: a PC can have one for a sound system it isn't using."""
    error = IntegrationError("this PC's sound system can't be controlled (no PipeWire or PulseAudio tools)")
    for tool in commands:
        if shutil.which(tool):
            try:
                return await sound_tool(tool, [*commands[tool][op], *extra])
            except IntegrationError as exc:
                error = exc
    raise error


def is_game(pid: Any) -> bool:
    try:
        environ = Path(f"/proc/{int(pid)}/environ").read_bytes().split(b"\0")
    except (OSError, TypeError, ValueError):
        return False
    return any(v.startswith(GAME_MARKS) and v.partition(b"=")[2] not in (b"", b"0") for v in environ)


def app_stream(tool: str, number: Any, props: Dict[str, Any], muted: Any, percent: float) -> Dict[str, Any]:
    name, binary = str(props.get("application.name") or "").strip(), str(props.get("application.process.binary") or "")
    if name.casefold() in UNHELPFUL_NAMES or name.startswith("ALSA plug-in"):
        name = binary[:1].upper() + binary[1:] or name or "Unknown app"
    return {"tool": tool, "id": str(number), "name": name, "muted": bool(muted), "percent": round(percent),
            "game": is_game(props.get("application.process.id"))}


async def list_apps() -> List[Dict[str, Any]]:
    """Everything that plays sound now. An app can be in it more than once."""
    if shutil.which("pactl"):
        try:
            apps = []
            for s in json.loads(await sound_tool("pactl", ["-f", "json", "list", "sink-inputs"]) or "[]"):
                levels = [int(str(c["value_percent"]).strip(" %")) for c in (s.get("volume") or {}).values()]
                apps.append(app_stream("pactl", s["index"], s.get("properties") or {}, s.get("mute"), max(levels, default=100)))
            return apps
        except (IntegrationError, ValueError, KeyError, TypeError):
            pass  # an older one, or not in use here
    if not (shutil.which("pw-dump") and shutil.which("wpctl")):
        raise IntegrationError("this PC's sound system can't tell which apps play")
    apps = []
    for item in json.loads(await sound_tool("pw-dump", []) or "[]"):
        info = item.get("info") or {}
        props = info.get("props") or {}
        if props.get("media.class") == "Stream/Output/Audio":
            now = ((info.get("params") or {}).get("Props") or [{}])[0]
            level = max(now.get("channelVolumes") or [1.0]) ** (1 / 3)  # what volume sliders show
            apps.append(app_stream("wpctl", item["id"], props, now.get("mute"), level * 100))
    return apps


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
    description = "Song title, cover and play/pause for Spotify, browsers and most other players on this PC, the volume of the PC and of each app, its microphone, and a soundboard. Linux only."
    fields = [Field("sounds", "Sounds folder", "~/Music/Soundboard", "text", "Put your own .wav, .ogg, .flac or .mp3 files here for the soundboard")]
    on_by_default = sys.platform.startswith("linux")  # nothing to set up
    ops = {
        "play": Op("Play/pause, showing the cover", stateful=True),
        "next": Op("Next song"),
        "previous": Op("Previous song"),
        "volume_up": Op("Volume up"),
        "volume_down": Op("Volume down"),
        "volume_set": Op("Set volume", [Param("percent", "Volume 0-100", kind="number", default=50)]),
        "volume_mute": Op("Mute sound", [MODE_PARAM], stateful=True),
        "app_volume": Op("App louder/quieter", [APP, Param("percent", "Change in percent, e.g. 10 or -10", kind="number", default=10)]),
        "app_set": Op("Set app volume", [APP, Param("percent", "Volume 0-100", kind="number", default=50)]),
        "app_mute": Op("Mute app", [APP, MODE_PARAM], stateful=True),
        "sound": Op("Play sound (soundboard)", [Param("file", "Sound", options="sounds"), Param("volume", "Volume 1-100", kind="number", default=80)], stateful=True),
        "sound_stop": Op("Stop all sounds"),
        "mic_mute": Op("Mute microphone (in every app)", [MODE_PARAM], stateful=True),
    }
    triggers = {"mic_mute": "Microphone muted on this PC", "volume_mute": "Sound muted on this PC"}
    live = {"song": "Song title", "artist": "Artist"}

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._bus: Optional[dbusproto.Bus] = None
        self._players: Dict[str, Dict[str, Any]] = {}  # by address on the bus; the last one changed most recently
        self._cover_task: Optional[asyncio.Task] = None
        self._cover_url = ""
        self.cover: Optional[bytes] = None
        self.muted: Dict[str, bool] = {}  # by op
        self.apps: List[Dict[str, Any]] = []
        self._sound_task: Optional[asyncio.Task] = None
        self._playing: Dict[str, List[asyncio.subprocess.Process]] = {}  # soundboard, by file

    async def cleanup(self) -> None:
        self._stop_sounds()
        if self._cover_task is not None:
            self._cover_task.cancel()
            self._cover_task = None
        if self._sound_task is not None:
            self._sound_task.cancel()
            self._sound_task = None
        self._cover_url, self.cover, self.muted, self.apps = "", None, {}, []
        self._players = {}
        bus, self._bus = self._bus, None
        if bus is not None:
            await bus.close()

    async def session(self) -> None:
        if not sys.platform.startswith("linux"):
            raise IntegrationError("This only works on Linux")
        self._bus = bus = await dbusproto.Bus.connect()
        # Listen first, so no change is missed in between
        await bus.match(f"type='signal',interface='{PROPERTIES}',member='PropertiesChanged',path='{PATH}'")
        await bus.match(f"type='signal',sender='{dbusproto.BUS}',member='NameOwnerChanged',arg0namespace='{PREFIX[:-1]}'")
        for owner, name in await list_players(bus):
            await self._read_player(owner, name)
        self._sound_task = asyncio.get_running_loop().create_task(self._watch_sound())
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

    async def _read_mutes(self) -> None:
        muted = {}
        for op in ("volume_mute", "mic_mute"):
            try:
                muted[op] = bool(MUTED.search(await ask_sound(MUTE_QUESTIONS, op)))
            except (IntegrationError, OSError) as exc:
                self.log.debug("%s: %s", op, exc)  # e.g. no microphone
        if muted != self.muted:
            self.muted = muted
            self.changed()

    async def _read_apps(self) -> None:
        try:
            apps = await list_apps()
        except (IntegrationError, OSError, ValueError) as exc:
            self.log.debug("apps: %s", exc)
            apps = []
        if apps != self.apps:
            self.apps = apps
            self.changed()

    def _streams(self, wanted: Any) -> List[Dict[str, Any]]:
        name = str(wanted or "").strip().casefold()
        return [s for s in self.apps if (s["game"] if name == RUNNING_GAME.casefold() else s["name"].casefold() == name)]

    async def _change_app(self, op: str, a: Dict[str, Any]) -> ActionResult:
        await self._read_apps()
        streams, app = self._streams(a["app"]), str(a["app"]).strip()
        if not streams:
            return ActionResult(False, "No game is playing sound" if app == RUNNING_GAME else f"{app} isn't playing sound")
        app = app if streams[0]["name"].casefold() != app.casefold() else streams[0]["name"]
        if op == "app_mute":
            on = mode_target(str(a.get("mode", "toggle")), all(s["muted"] for s in streams))
            message = f"{app} {'muted' if on else 'on'}"
        else:
            percent = float(a.get("percent") if str(a.get("percent", "")).strip() else (50 if op == "app_set" else 10))
            new = max(0, min(100, round(percent if op == "app_set" else max(s["percent"] for s in streams) + percent)))
            message = f"{app}: {new}%"
        for s in streams:
            if op == "app_mute":
                command = ["set-sink-input-mute" if s["tool"] == "pactl" else "set-mute", s["id"], str(int(on))]
            else:
                command = ["set-sink-input-volume", s["id"], f"{new}%"] if s["tool"] == "pactl" else ["set-volume", s["id"], f"{new / 100:.2f}"]
            await sound_tool(s["tool"], command)
        await self._read_apps()
        return ActionResult(True, message)

    async def _watch_sound(self) -> None:
        """Follow mutes made elsewhere. The sound system reports changes to pactl; without it, look now and then."""
        while any(shutil.which(t) for t in MUTE_QUESTIONS):
            await self._read_mutes()
            await self._read_apps()
            if shutil.which("pactl"):
                proc = await asyncio.create_subprocess_exec("pactl", "subscribe", env=english(), stdin=asyncio.subprocess.DEVNULL,
                                                            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                assert proc.stdout is not None
                try:
                    while line := await proc.stdout.readline():
                        text = line.decode(errors="replace")
                        if SOUND_CHANGED.search(text):
                            await self._read_mutes()
                        elif APP_CHANGED in text:
                            await self._read_apps()
                finally:
                    if proc.returncode is None:
                        proc.kill()
            await asyncio.sleep(SOUND_POLL_SECONDS)

    def _sounds(self) -> Dict[str, Path]:
        folder = Path(str(self.settings.get("sounds") or "~/Music/Soundboard")).expanduser()
        try:
            return {p.name: p for p in sorted(folder.iterdir()) if p.suffix.lower() in SOUND_FILES and p.is_file()}
        except OSError:
            return {}

    async def options(self) -> Dict[str, List[str]]:
        apps = sorted({s["name"] for s in self.apps}, key=str.casefold)
        return {"sounds": list(await asyncio.to_thread(self._sounds)), "apps": [RUNNING_GAME, *apps]}

    def _stop_sounds(self) -> None:
        for processes in self._playing.values():
            for proc in processes:
                if proc.returncode is None:
                    proc.terminate()

    async def _play_sound(self, name: str, volume: int) -> ActionResult:
        path = (await asyncio.to_thread(self._sounds)).get(name)  # only files from that folder
        if path is None:
            return ActionResult(False, f"'{name}' isn't in the sounds folder ({self.settings.get('sounds')})")
        if sum(map(len, self._playing.values())) >= MAX_SOUNDS:
            return ActionResult(False, "Too many sounds at once")
        error = "this PC has no PipeWire or PulseAudio player"
        for tool in filter(shutil.which, PLAYERS):
            loudness = f"--volume={volume / 100:.2f}" if tool == "pw-play" else f"--volume={round(65536 * volume / 100)}"
            proc = await asyncio.create_subprocess_exec(tool, loudness, str(path.resolve()), stdin=asyncio.subprocess.DEVNULL,
                                                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            self._playing.setdefault(name, []).append(proc)
            self.changed()
            done = asyncio.get_running_loop().create_task(self._sound_ended(name, proc))
            await asyncio.wait({done}, timeout=0.3)  # long enough to notice that it can't play
            if not done.done() or proc.returncode == 0:
                return ActionResult(True, f"Playing {path.stem}")
            error = done.result() or "it could not be played"
        return ActionResult(False, f"{name}: {error}")

    async def _sound_ended(self, name: str, proc: asyncio.subprocess.Process) -> str:
        _, err = await proc.communicate()
        self._playing[name].remove(proc)
        if not self._playing[name]:
            del self._playing[name]
        self.changed()
        return err.decode(errors="replace").strip()[:120]

    async def _change_sound(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op in ("volume_up", "volume_down"):
            await ask_sound(VOLUME_COMMANDS, op)
            return ActionResult(True, "Volume up" if op == "volume_up" else "Volume down")
        if op == "volume_set":
            percent = max(0, min(100, round(float(a.get("percent", 50)))))
            await ask_sound(VOLUME_COMMANDS, op, f"{percent}%")
            return ActionResult(True, f"Volume {percent}%")
        await self._read_mutes()
        if op not in self.muted:
            return ActionResult(False, f"Found no {'microphone' if op == 'mic_mute' else 'sound output'} on this PC")
        on = mode_target(str(a.get("mode", "toggle")), self.muted[op])
        await ask_sound(VOLUME_COMMANDS, op, str(int(on)))
        await self._read_mutes()
        return ActionResult(True, f"{'Microphone' if op == 'mic_mute' else 'Sound'} {'muted' if on else 'on'}")

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if action.get("op") == "sound":
            return action.get("file") in self._playing
        if action.get("op") == "app_mute":
            streams = self._streams(action.get("app"))
            return all(s["muted"] for s in streams) if streams else None
        if action.get("op") in ("mic_mute", "volume_mute"):
            return self.muted.get(action["op"])
        return self.state.get("status") == "Playing"

    def live_value(self, token: str) -> Optional[str]:
        return self.state.get("title" if token == "song" else "artist") or None

    def live_picture(self, action: Dict[str, Any]) -> Optional[bytes]:
        return self.cover if action.get("op") == "play" else None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op == "sound":
            return await self._play_sound(str(a["file"]), max(1, min(100, int(float(a.get("volume") or 80)))))
        if op == "sound_stop":
            self._stop_sounds()
            return ActionResult(True, "Sounds stopped")
        if op.startswith("app_"):
            return await self._change_app(op, a)
        if op not in VERBS:
            return await self._change_sound(op, a)
        if self._bus is None or not self.state:
            return ActionResult(False, "Nothing is playing")
        method, message = VERBS[op]
        try:
            await self._bus.call(self.state["owner"], PATH, PLAYER, method)
        except (dbusproto.DBusError, asyncio.TimeoutError) as exc:
            return ActionResult(False, f"{app_name(self.state.get('name', PREFIX))}: {exc or 'did not react'}")
        return ActionResult(True, message)
