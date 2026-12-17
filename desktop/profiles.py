"""Profile loading, validation, and atomic persistence for DummyDeck."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from integrations import INTEGRATION_TYPES

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
ALLOWED_ACTION_TYPES = {
    "hotkey",
    "url",
    "webhook",
    "text",
    "shell",
    "page",
    "delay",
    "multi",
}
MAX_MULTI_DEPTH = 4
MAX_MULTI_STEPS = 50


class ProfileStore:
    """JSON-backed store for DummyDeck profiles (used from a single asyncio loop)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.profiles: List[Dict[str, Any]] = []
        self.load()

    def load(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            self.profiles = [
                {
                    "id": "default",
                    "name": "General",
                    "rows": 3,
                    "cols": 4,
                    "buttons": [],
                }
            ]
            self.save()
            return self.profiles

        with self.path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        self.profiles = self.validate_profiles(data)
        return self.profiles

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(self.profiles, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    def replace_all(self, data: Any) -> List[Dict[str, Any]]:
        validated = self.validate_profiles(data)
        self.profiles = validated
        self.save()
        return self.profiles

    def find_button(
        self, profile_id: str, button_id: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        for profile in self.profiles:
            if profile["id"] == profile_id:
                for btn in profile.get("buttons", []):
                    if btn["id"] == button_id:
                        return profile, btn
                return profile, None
        return None, None

    def first_profile_id(self) -> str:
        return self.profiles[0]["id"] if self.profiles else "default"

    @staticmethod
    def _validate_action(action: Any, depth: int = 0) -> Dict[str, Any]:
        if not isinstance(action, dict):
            raise ValueError("Button action must be an object.")
        action_type = str(action.get("type", "")).strip().lower()
        if action_type not in ALLOWED_ACTION_TYPES and action_type not in INTEGRATION_TYPES:
            raise ValueError(f"Unsupported action type: {action_type!r}")
        if action_type in INTEGRATION_TYPES and not str(action.get("op", "")).strip():
            raise ValueError(f"{action_type} action needs an 'op'")
        cleaned = dict(action)
        cleaned["type"] = action_type
        if action_type == "multi":
            if depth >= MAX_MULTI_DEPTH:
                raise ValueError("Multi actions may be nested at most 4 levels deep.")
            steps = cleaned.get("steps", [])
            if not isinstance(steps, list):
                raise ValueError("Multi action requires a list of steps.")
            if len(steps) > MAX_MULTI_STEPS:
                raise ValueError(f"Multi action has more than {MAX_MULTI_STEPS} steps.")
            cleaned["steps"] = [ProfileStore._validate_action(s, depth + 1) for s in steps]
        elif action_type == "delay":
            try:
                cleaned["value"] = max(0, min(int(cleaned.get("value") or 0), 30000))
            except (TypeError, ValueError):
                raise ValueError("Delay value must be a number of milliseconds.") from None
        elif action_type == "webhook":
            headers = cleaned.get("headers")
            if headers in (None, "", {}):
                cleaned.pop("headers", None)
            elif not isinstance(headers, dict) or not all(
                isinstance(k, str) and k.strip() and isinstance(v, (str, int, float)) for k, v in headers.items()
            ):
                raise ValueError("Webhook headers must be an object of name: value strings.")
            else:
                cleaned["headers"] = {k.strip(): str(v) for k, v in headers.items()}
        return cleaned

    @staticmethod
    def validate_profiles(data: Any) -> List[Dict[str, Any]]:
        if not isinstance(data, list) or not data:
            raise ValueError("Profiles must be a non-empty JSON array.")

        seen_ids = set()
        validated: List[Dict[str, Any]] = []

        for idx, raw_profile in enumerate(data):
            if not isinstance(raw_profile, dict):
                raise ValueError(f"Profile at index {idx} must be an object.")

            pid = str(raw_profile.get("id", "")).strip()
            if not pid:
                raise ValueError(f"Profile at index {idx} is missing an 'id'.")
            if pid in seen_ids:
                raise ValueError(f"Duplicate profile id: {pid!r}")
            seen_ids.add(pid)

            name = str(raw_profile.get("name", pid)).strip() or pid
            rows = int(raw_profile.get("rows", 3))
            cols = int(raw_profile.get("cols", 4))
            if not (1 <= rows <= 8 and 1 <= cols <= 10):
                raise ValueError(f"Profile {pid!r} grid must be 1-8 rows by 1-10 cols.")

            buttons: List[Dict[str, Any]] = []
            seen_btns = set()
            for b_idx, raw_btn in enumerate(raw_profile.get("buttons", [])):
                if not isinstance(raw_btn, dict):
                    raise ValueError(f"Button {b_idx} in {pid!r} must be an object.")
                bid = str(raw_btn.get("id", f"btn_{b_idx}")).strip()
                if bid in seen_btns:
                    raise ValueError(f"Duplicate button id {bid!r} in profile {pid!r}")
                seen_btns.add(bid)

                row = int(raw_btn.get("row", 0))
                col = int(raw_btn.get("col", 0))
                if not (0 <= row < rows and 0 <= col < cols):
                    raise ValueError(
                        f"Button {bid!r} position ({row},{col}) outside {rows}x{cols} grid."
                    )

                color = str(raw_btn.get("color", "#334155")).strip()
                if not HEX_COLOR_RE.match(color):
                    color = "#334155"

                buttons.append(
                    {
                        "id": bid,
                        "row": row,
                        "col": col,
                        "label": str(raw_btn.get("label", ""))[:40],
                        "icon": str(raw_btn.get("icon", ""))[:16],
                        "color": color,
                        "action": ProfileStore._validate_action(raw_btn.get("action", {})),
                    }
                )

            validated.append(
                {
                    "id": pid,
                    "name": name[:40],
                    "rows": rows,
                    "cols": cols,
                    "buttons": buttons,
                }
            )

        return validated
