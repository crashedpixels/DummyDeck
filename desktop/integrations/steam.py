"""Steam: start installed games, and know which one runs, however it was started.

Steam starts every game through a helper whose command line names the game ("reaper SteamLaunch AppId=620 -- ..."),
and keeps a small file about each installed one. Nothing is asked of Steam itself, so it needs no account or key.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from actions import ActionResult

from .base import IntegrationError
from .games import GameLauncher, unique_names

POLL_SECONDS = 2.0
LIBRARY_EVERY = 15  # polls
FLATPAK = "com.valvesoftware.Steam"
TOOLS = re.compile(r"proton\b|steam linux runtime|steamworks common|steamvr\b", re.I)
SHORTCUTS = 1 << 31  # non-Steam games added to Steam get numbers from here on
PROC = Path("/proc")


def steam_roots() -> List[Path]:
    """Steam's own folders: the usual one, and the Flatpak's."""
    home, flat = Path.home(), Path.home() / ".var/app" / FLATPAK
    found: List[Path] = []
    for path in (home / ".local/share/Steam", home / ".steam/steam", flat / ".local/share/Steam", flat / "data/Steam"):
        if (path / "steamapps").is_dir() and path.resolve() not in found:
            found.append(path.resolve())
    return found


def vdf_value(text: str, key: str) -> List[str]:
    return [re.sub(r"\\(.)", r"\1", v) for v in re.findall(rf'"{key}"\s+"((?:[^"\\]|\\.)*)"', text)]


def installed_games(roots: List[Path]) -> Dict[str, str]:
    libraries: List[Path] = []
    for root in roots:
        try:
            listed = vdf_value((root / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8", errors="replace"), "path")
        except OSError:
            listed = []
        for library in (root, *map(Path, listed)):
            if library.is_dir() and library.resolve() not in libraries:
                libraries.append(library.resolve())
    games = {}
    for library in libraries:
        for manifest in (library / "steamapps").glob("appmanifest_*.acf"):
            try:
                text = manifest.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue  # just uninstalled
            app, name = vdf_value(text, "appid"), vdf_value(text, "name")
            if app and name and not TOOLS.match(name[0]):
                games[f"steam:{app[0]}"] = name[0]
    return unique_names(games)


def running_games() -> List[str]:
    """Games Steam runs now, the newest last. DummyLauncher's own, added to Steam as shortcuts, are left to it."""
    found: Dict[str, int] = {}
    for folder in PROC.iterdir():
        if folder.name.isdigit():
            try:
                parts = (folder / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue  # gone
            if b"SteamLaunch" in parts[:4]:
                app = next((p[6:].decode() for p in parts[:6] if p.startswith(b"AppId=") and p[6:].isdigit()), "")
                if app and int(app) < SHORTCUTS:
                    found[f"steam:{app}"] = max(int(folder.name), found.get(f"steam:{app}", 0))
    return sorted(found, key=lambda key: found[key])


def steam_command(roots: List[Path]) -> Optional[List[str]]:
    flatpak = bool(roots) and FLATPAK in roots[0].parts
    if not flatpak and shutil.which("steam"):
        return ["steam"]
    if shutil.which("flatpak") and any(FLATPAK in r.parts for r in roots):
        return ["flatpak", "run", FLATPAK]
    return ["steam"] if shutil.which("steam") else None


class SteamIntegration(GameLauncher):
    name = "steam"
    title = "Steam"
    description = "Start your installed Steam games, and let DummyDeck know which one is running. Linux only, nothing to set up."

    def _look(self, library: Optional[Dict[str, str]]) -> Tuple[Dict[str, str], List[str]]:
        if library is None:
            roots = steam_roots()
            if not roots:
                raise IntegrationError("Steam isn't installed on this PC")
            library = installed_games(roots)
        return library, running_games()

    async def session(self) -> None:
        polls = 0
        while True:
            games, running = await asyncio.to_thread(self._look, self.state["games"] if polls % LIBRARY_EVERY else None)
            if any(r not in games for r in running) and polls % LIBRARY_EVERY:
                games, running = await asyncio.to_thread(self._look, None)  # just installed
            polls += 1
            new = {"games": games, "running": running}
            if new != self.state:
                self.state = new
                self.changed()
            self._announce()
            self.set_status("connected")
            await asyncio.sleep(POLL_SECONDS)

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        key = self.find(a["game"])
        if key is None:
            return ActionResult(False, f"'{a['game']}' isn't installed in Steam")
        name = self.state["games"][key]
        if key in self.state["running"]:
            return ActionResult(False, f"{name} is already running")
        command = await asyncio.to_thread(lambda: steam_command(steam_roots()))
        if command is None:
            return ActionResult(False, "Couldn't find the steam command on this PC")
        # Its own session, so Steam and the game keep running when DummyDeck stops
        subprocess.Popen([*command, f"steam://rungameid/{key.partition(':')[2]}"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return ActionResult(True, f"Starting {name} in Steam")
