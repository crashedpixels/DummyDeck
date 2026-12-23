"""DummyLauncher: start games from its library.

DummyLauncher's own HTTP server uses a new port and token every time, so this reads the two files it keeps
in ~/.config/dummylauncher instead: library.json (the games) and cli.json (how to run its command line).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from actions import ActionResult

from .base import Integration, IntegrationError, Op, Param

POLL_SECONDS = 2.0
START_CHECK_SECONDS = 2.0  # a launch that fails does so quickly, e.g. when Proton is missing


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "dummylauncher"


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise IntegrationError(f"Could not read {path.name}: {exc}") from None


def game_names(library: Dict[str, Any]) -> Dict[str, str]:
    """Library key -> the name pads use. Games with the same title get their store added."""
    games = {k: str(v.get("title") or k) for k, v in library.items() if isinstance(v, dict)}
    seen = Counter(t.lower() for t in games.values())
    return {k: t if seen[t.lower()] == 1 else f"{t} ({k})" for k, t in games.items()}


class DummyLauncherIntegration(Integration):
    name = "dummylauncher"
    title = "DummyLauncher"
    description = "Start games from your DummyLauncher library. Open DummyLauncher once first, on this PC."
    ops = {"launch": Op("Start game", [Param("game", "Game", options="games")], stateful=True)}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._running: Dict[str, subprocess.Popen] = {}  # games started from here

    @staticmethod
    def _command() -> List[str]:
        data = read_json(config_dir() / "cli.json")
        command = data.get("command") if isinstance(data, dict) else None
        if not isinstance(command, list) or not command or not all(isinstance(c, str) for c in command):
            raise IntegrationError("Open DummyLauncher once so DummyDeck can find it (needs a version that writes cli.json)")
        missing = [c for c in command if c.startswith("/") and not Path(c).exists()]
        if missing:
            raise IntegrationError("DummyLauncher has moved. Open it once so DummyDeck can find it again")
        return command

    def _read(self) -> Dict[str, Any]:
        self._command()
        library = read_json(config_dir() / "library.json")
        self._running = {k: p for k, p in self._running.items() if p.poll() is None}
        return {"games": game_names(library if isinstance(library, dict) else {}), "running": sorted(self._running)}

    def _refresh(self) -> None:
        new = self._read()
        if new != self.state:
            self.state = new
            self.changed()

    async def session(self) -> None:
        while True:
            self._refresh()
            self.set_status("connected")
            await asyncio.sleep(POLL_SECONDS)

    def _find(self, wanted: Any) -> Optional[str]:
        wanted = str(wanted or "").strip()
        games = self.state.get("games", {})
        if wanted in games:
            return wanted
        return next((k for k, name in games.items() if name.lower() == wanted.lower()), None)

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        key = self._find(action.get("game"))
        return None if key is None else key in self.state["running"]

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        self._refresh()
        key = self._find(a["game"])
        if key is None:
            return ActionResult(False, f"'{a['game']}' is not in your DummyLauncher library")
        name = self.state["games"][key]
        if key in self._running:
            return ActionResult(False, f"{name} is already running")
        with tempfile.TemporaryFile() as errors:
            # Its own session, so the game keeps running when DummyDeck stops.
            proc = subprocess.Popen([*self._command(), "launch", key], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=errors, start_new_session=True)
            self._running[key] = proc
            self._refresh()
            deadline = asyncio.get_running_loop().time() + START_CHECK_SECONDS
            while proc.poll() is None and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.05)
            if proc.returncode:
                errors.seek(0)
                lines = errors.read().decode("utf-8", errors="replace").strip().splitlines()
                self._refresh()
                return ActionResult(False, f"{name} did not start: {lines[-1][:160] if lines else f'exit code {proc.returncode}'}")
        return ActionResult(True, f"Starting {name}")

    async def options(self) -> Dict[str, List[str]]:
        return {"games": sorted(self.state.get("games", {}).values(), key=str.lower)}
