"""The music or video playing on this PC, from Spotify, a browser or most other players.

Linux players share a standard (MPRIS); playerctl speaks it and reports changes as they happen.
"""

from __future__ import annotations

import asyncio
import shutil
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from actions import USER_AGENT, ActionResult

from .base import Integration, IntegrationError, Op

FIELDS = ("playerInstance", "status", "title", "artist", "mpris:artUrl")
SEPARATOR = "\x1f"  # can't be in a title
MAX_COVER_BYTES = 1536 * 1024
VERBS = {"play": "play-pause", "next": "next", "previous": "previous"}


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
    title = "Music"
    description = "Song title, cover and play/pause for Spotify, browsers and most other players on this PC. Linux only; needs playerctl."
    ops = {
        "play": Op("Play/pause, showing the cover", stateful=True),
        "next": Op("Next song"),
        "previous": Op("Previous song"),
    }
    live = {"song": "Song title", "artist": "Artist"}

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._cover_task: Optional[asyncio.Task] = None
        self._cover_url = ""
        self.cover: Optional[bytes] = None

    async def cleanup(self) -> None:
        if self._cover_task is not None:
            self._cover_task.cancel()
            self._cover_task = None
        self._cover_url, self.cover = "", None
        proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()

    async def session(self) -> None:
        if not shutil.which("playerctl"):
            raise IntegrationError("Install playerctl on this PC (Linux only)")
        template = SEPARATOR.join("{{%s}}" % f for f in FIELDS)
        self._proc = await asyncio.create_subprocess_exec(
            "playerctl", "--follow", "metadata", "--format", template,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        assert self._proc.stdout is not None
        self.set_status("connected")
        while line := await self._proc.stdout.readline():
            self._apply(line.decode("utf-8", errors="replace").rstrip("\n"))
        raise ConnectionError("playerctl stopped")

    def _apply(self, line: str) -> None:
        values = line.split(SEPARATOR)
        # An empty line means the last player closed
        new: Dict[str, Any] = dict(zip(FIELDS, values)) if len(values) == len(FIELDS) else {}
        url = new.pop("mpris:artUrl", "")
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
        player = self.state.get("playerInstance")
        if not player:
            return ActionResult(False, "Nothing is playing")
        proc = await asyncio.create_subprocess_exec(
            "playerctl", "--player", player, VERBS[op],
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        _, err = await asyncio.wait_for(proc.communicate(), 5)
        if proc.returncode:
            return ActionResult(False, f"{player.split('.')[0]}: {err.decode(errors='replace').strip()[:120] or 'did not react'}")
        return ActionResult(True, {"play": "Play/pause", "next": "Next song", "previous": "Previous song"}[op])

    async def options(self) -> Dict[str, List[str]]:
        return {}
