"""What DummyLauncher and Steam have in common: a list of games, and which of them run now."""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Optional

from .base import Integration, Op, Param


def unique_names(games: Dict[str, str]) -> Dict[str, str]:
    """key -> the name pads use. Games with the same title get their key added."""
    seen = Counter(t.lower() for t in games.values())
    return {k: t if seen[t.lower()] == 1 else f"{t} ({k})" for k, t in games.items()}


class GameLauncher(Integration):
    """state: {"games": {key: name}, "running": [keys, the newest last if known]}"""

    ops = {"launch": Op("Start game", [Param("game", "Game", options="games")], stateful=True)}
    live = {"game": "Running game"}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._announced: Optional[set] = None  # games on_game was told about; None until the first look
        self._last_seen: set = set()

    def running_title(self) -> Optional[str]:
        running = self.state.get("running") or []
        return self.state["games"].get(running[-1], running[-1]) if running else None

    def live_value(self, token: str) -> Optional[str]:
        return self.running_title()

    def _announce(self) -> None:
        """Report games that started or ended. One that fails right away is not worth switching pages for."""
        now = set(self.state["running"])
        if self._announced is None:
            self._announced = set(now)  # running before we looked
        for key in sorted((now & self._last_seen) - self._announced):
            self._announced.add(key)
            self.manager.on_game(key, True)
        for key in sorted(self._announced - now):
            self._announced.discard(key)
            self.manager.on_game(key, False)
        self._last_seen = now

    async def stop(self) -> None:
        await super().stop()
        self._announced, self._last_seen = None, set()

    def find(self, wanted: Any) -> Optional[str]:
        wanted = str(wanted or "").strip()
        games = self.state.get("games", {})
        if wanted in games:
            return wanted
        return next((k for k, name in games.items() if name.lower() == wanted.lower()), None)

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        key = self.find(action.get("game"))
        return None if key is None else key in self.state["running"]

    async def options(self) -> Dict[str, List[str]]:
        return {"games": sorted(self.state.get("games", {}).values(), key=str.lower)}
