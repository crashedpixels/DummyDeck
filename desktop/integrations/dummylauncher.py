"""DummyLauncher: start games from its library.

DummyLauncher's own HTTP server uses a new port and token every time, so this reads the two files it keeps
in ~/.config/dummylauncher instead: library.json (the games) and cli.json (how to run its command line).
While a game runs, however it was started, running/<pid>.json says which one.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from actions import ActionResult

from .base import IntegrationError
from .games import GameLauncher, unique_names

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


def process_start(pid: int) -> Optional[int]:
    """As DummyLauncher writes it to running/<pid>.json. None if the process is gone."""
    try:
        return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def running_games() -> List[str]:
    """Library keys of the games DummyLauncher runs now. A launcher that was killed leaves its file behind."""
    keys = set()
    for path in (config_dir() / "running").glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["started"] is not None and process_start(int(data["pid"])) == data["started"]:
                keys.add(str(data["key"]))
        except (OSError, ValueError, TypeError, KeyError):
            continue  # just removed, or not one of ours
    return sorted(keys)


def game_names(library: Dict[str, Any]) -> Dict[str, str]:
    return unique_names({k: str(v.get("title") or k) for k, v in library.items() if isinstance(v, dict)})


class DummyLauncherIntegration(GameLauncher):
    name = "dummylauncher"
    title = "DummyLauncher"
    description = "Start games from your DummyLauncher library. Open DummyLauncher once first, on this PC."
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
        return {"games": game_names(library if isinstance(library, dict) else {}), "running": sorted({*self._running, *running_games()})}

    def _refresh(self) -> None:
        new = self._read()
        if new != self.state:
            self.state = new
            self.changed()

    async def session(self) -> None:
        while True:
            self._refresh()
            self._announce()
            self.set_status("connected")
            await asyncio.sleep(POLL_SECONDS)

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        self._refresh()
        key = self.find(a["game"])
        if key is None:
            return ActionResult(False, f"'{a['game']}' is not in your DummyLauncher library")
        name = self.state["games"][key]
        if key in self.state["running"]:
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
