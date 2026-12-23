"""Profile loading, validation, and atomic persistence for DummyDeck."""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from integrations import INTEGRATION_TYPES, REGISTRY

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
ALLOWED_ACTION_TYPES = {
    "none",
    "url",
    "page",
    "delay",
    "multi",
    "folder",
    "cycle",
}
# Earlier versions could also press keys, type text, run commands, send web requests and use YouTube's API.
REMOVED_TYPES = {"hotkey", "text", "shell", "webhook", "youtube"}
# These keys have an integration that does the same.
OLD_MEDIA_KEYS = {
    "play": {"media_play_pause", "play_pause", "playpause"},
    "next": {"media_next", "next_track", "nexttrack"},
    "previous": {"media_previous", "media_prev", "prev_track", "prevtrack"},
    "volume_up": {"volume_up", "volumeup"},
    "volume_down": {"volume_down", "volumedown"},
    "volume_mute": {"volume_mute", "volumemute", "mute"},
}
PAGE_MOVES = {"next", "prev", "back", "home"}
IMAGE_ID_RE = re.compile(r"^[0-9a-f]{16}\.(png|jpg|webp|gif)$")
MAX_CYCLE_STEPS = 16
MAX_MULTI_DEPTH = 4
MAX_MULTI_STEPS = 50


def replace_removed(action_type: str, action: Dict[str, Any], in_sequence: bool) -> Dict[str, Any]:
    """The integration's action that does the same, else an empty action that says what the pad did."""
    was = str(action.get("value") or "").strip()
    if action_type == "hotkey":
        for op, names in OLD_MEDIA_KEYS.items():
            if was.lower() in names:
                return {"type": "music", "op": op}
    elif action_type == "youtube":
        was = f"YouTube: {str(action.get('op') or '').replace('_', ' ')}"
    elif action_type == "webhook":
        try:
            url = urllib.parse.urlsplit(str(action.get("url") or was).strip())
        except ValueError:
            url = urllib.parse.urlsplit("")
        body = action.get("body")
        if isinstance(body, str):
            try:
                body = json.loads(body)
            except ValueError:
                body = None
        # DummyTuber used to add its pads this way
        if url.path == "/api/action" and url.netloc.split(":")[0] in {"127.0.0.1", "localhost"} and isinstance(body, dict):
            op, params = body.get("type"), {k: v for k, v in body.items() if k != "type"}
            if op in REGISTRY["dummytuber"].ops:
                return {"type": "dummytuber", "op": op, **({"mode": "toggle"} if op == "expression" else {}), **params}
        was = f"{url.scheme}://{url.netloc.rpartition('@')[2]}{url.path}" if url.netloc else ""  # no passwords or tokens
    empty: Dict[str, Any] = {"type": "none"}
    if was:
        empty["was"] = was[:200]
    if in_sequence:
        empty["optional"] = True  # the other steps still run
    return empty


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
        if action_type == "deckycord":  # its pads go through Discord now
            op = {"join": "in_call", "leave": "leave_voice"}.get(str(action.get("op")), action.get("op"))
            action = {k: v for k, v in {**action, "op": op}.items() if k != "channel"}
            action_type = "discord"
        elif action_type in REMOVED_TYPES:
            action = replace_removed(action_type, action, in_sequence=depth > 0)
            action_type = action["type"]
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
        elif action_type == "page":
            to = str(cleaned.get("to", "") or "").strip().lower()
            if to:
                if to not in PAGE_MOVES:
                    raise ValueError(f"Page action 'to' must be one of {sorted(PAGE_MOVES)}.")
                cleaned["to"] = to
                cleaned.pop("value", None)
            elif not str(cleaned.get("value", "")).strip():
                raise ValueError("Page action needs a target page.")
        elif action_type == "folder":
            if not str(cleaned.get("value", "")).strip():
                raise ValueError("Folder action needs a folder.")
        elif action_type == "cycle":
            if depth > 0:
                raise ValueError("Cycle actions can't be nested inside other actions.")
            steps = cleaned.get("steps", [])
            if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_CYCLE_STEPS:
                raise ValueError(f"A cycle needs 1-{MAX_CYCLE_STEPS} steps.")
            cleaned["steps"] = []
            for i, step in enumerate(steps, 1):
                if not isinstance(step, dict):
                    raise ValueError(f"Cycle step {i} must be an object.")
                out = ProfileStore._validate_look(step)
                out["action"] = ProfileStore._validate_action(step.get("action", {}), depth + 1)
                if out["action"]["type"] == "cycle":
                    raise ValueError("Cycle steps can't be cycles.")
                cleaned["steps"].append(out)
        elif action_type == "delay":
            try:
                cleaned["value"] = max(0, min(int(cleaned.get("value") or 0), 30000))
            except (TypeError, ValueError):
                raise ValueError("Delay value must be a number of milliseconds.") from None
        return cleaned

    @staticmethod
    def _validate_look(raw: Any) -> Dict[str, Any]:
        """Optional look overrides (used for 'when on' and cycle steps). Missing keys inherit the pad's look."""
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise ValueError("A pad look must be an object.")
        out: Dict[str, Any] = {}
        if raw.get("label") not in (None, ""):
            out["label"] = str(raw["label"])[:40]
        if raw.get("icon") not in (None, ""):
            out["icon"] = str(raw["icon"])[:16]
        color = str(raw.get("color") or "").strip()
        if color and HEX_COLOR_RE.match(color):
            out["color"] = color
        image = str(raw.get("image") or "").strip()
        if image:
            if not IMAGE_ID_RE.match(image):
                raise ValueError(f"Bad image id {image!r}.")
            out["image"] = image
        return out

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

                btn: Dict[str, Any] = {
                    "id": bid,
                    "row": row,
                    "col": col,
                    "label": str(raw_btn.get("label", ""))[:40],
                    "icon": str(raw_btn.get("icon", ""))[:16],
                    "color": color,
                    "action": ProfileStore._validate_action(raw_btn.get("action", {})),
                }
                image = str(raw_btn.get("image") or "").strip()
                if image:
                    if not IMAGE_ID_RE.match(image):
                        raise ValueError(f"Button {bid!r} has a bad image id {image!r}.")
                    btn["image"] = image
                    btn["image_mode"] = "icon" if raw_btn.get("image_mode") == "icon" else "fill"
                on_look = ProfileStore._validate_look(raw_btn.get("on"))
                if on_look:
                    btn["on"] = on_look
                buttons.append(btn)

            page: Dict[str, Any] = {"id": pid, "name": name[:40], "rows": rows, "cols": cols, "buttons": buttons}
            if raw_profile.get("folder"):
                page["folder"] = True
            validated.append(page)

        if all(p.get("folder") for p in validated):
            raise ValueError("At least one page must be a normal page, not a folder.")
        return validated
