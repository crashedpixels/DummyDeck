"""Cross-platform action execution engine for OpenDeck."""

from __future__ import annotations

import asyncio
import json
import logging
import platform
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional

log = logging.getLogger("opendeck.actions")

SYSTEM = platform.system().lower()

# Optional automation libraries
try:
    import pyautogui  # type: ignore

    pyautogui.FAILSAFE = False
except Exception:
    pyautogui = None


@dataclass
class ActionResult:
    ok: bool
    message: str
    switch_profile_id: Optional[str] = None


def _normalize_key(key: str) -> str:
    k = key.strip().lower()
    aliases = {
        "control": "ctrl",
        "command": "command" if SYSTEM == "darwin" else "win",
        "cmd": "command" if SYSTEM == "darwin" else "win",
        "super": "win",
        "return": "enter",
        "esc": "escape",
        "media_play_pause": "playpause",
        "media_next": "nexttrack",
        "media_previous": "prevtrack",
        "volume_up": "volumeup",
        "volume_down": "volumedown",
        "volume_mute": "volumemute",
    }
    return aliases.get(k, k)


class ActionExecutor:
    """Executes OpenDeck button actions safely across Windows, macOS, and Linux."""

    def __init__(
        self,
        allow_shell: bool = False,
        on_switch_profile: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> None:
        self.allow_shell = allow_shell
        self.on_switch_profile = on_switch_profile

    async def execute(self, action: Dict[str, Any]) -> ActionResult:
        action_type = str(action.get("type", "")).strip().lower()
        value = action.get("value", "")

        try:
            if action_type == "hotkey":
                return await asyncio.to_thread(self._exec_hotkey, str(value))
            if action_type == "url":
                return await asyncio.to_thread(self._exec_url, str(value))
            if action_type == "webhook":
                return await asyncio.to_thread(self._exec_webhook, action)
            if action_type == "text":
                return await asyncio.to_thread(self._exec_text, str(value))
            if action_type == "shell":
                return await asyncio.to_thread(self._exec_shell, str(value))
            if action_type == "delay":
                ms = max(0, min(int(value or 0), 30000))
                await asyncio.sleep(ms / 1000.0)
                return ActionResult(True, f"Waited {ms}ms")
            if action_type == "page":
                target = str(value).strip()
                if not target:
                    return ActionResult(False, "Missing target profile id")
                if self.on_switch_profile is not None:
                    await self.on_switch_profile(target)
                return ActionResult(True, f"Switched to page '{target}'", switch_profile_id=target)
            if action_type == "multi":
                steps = action.get("steps", [])
                if not isinstance(steps, list) or not steps:
                    return ActionResult(False, "Multi action has no steps")
                messages = []
                last_switch = None
                for step in steps:
                    res = await self.execute(step)
                    messages.append(res.message)
                    if res.switch_profile_id:
                        last_switch = res.switch_profile_id
                    if not res.ok:
                        return ActionResult(False, f"Step failed: {res.message}", last_switch)
                return ActionResult(True, f"Ran {len(steps)} steps", switch_profile_id=last_switch)
            return ActionResult(False, f"Unsupported action type: {action_type}")
        except Exception as exc:
            log.exception("Action execution failed for %s", action_type)
            return ActionResult(False, str(exc))

    def _exec_hotkey(self, combo: str) -> ActionResult:
        raw_parts = [p.strip() for p in combo.split("+") if p.strip()]
        if not raw_parts:
            return ActionResult(False, "Empty hotkey")
        keys = [_normalize_key(p) for p in raw_parts]

        if pyautogui is not None:
            if len(keys) == 1:
                pyautogui.press(keys[0])
            else:
                pyautogui.hotkey(*keys)
            return ActionResult(True, f"Executed hotkey {combo}")

        # Native OS fallbacks when pyautogui is not installed
        if SYSTEM == "linux":
            if shutil.which("playerctl") and keys[0] in {"playpause", "nexttrack", "prevtrack"}:
                cmd_map = {
                    "playpause": "play-pause",
                    "nexttrack": "next",
                    "prevtrack": "previous",
                }
                subprocess.run(["playerctl", cmd_map[keys[0]]], check=False, timeout=3)
                return ActionResult(True, f"Media command: {keys[0]}")
            if shutil.which("pactl") and keys[0] in {"volumeup", "volumedown", "volumemute"}:
                if keys[0] == "volumemute":
                    subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"], check=False, timeout=3)
                else:
                    delta = "+5%" if keys[0] == "volumeup" else "-5%"
                    subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", delta], check=False, timeout=3)
                return ActionResult(True, f"Volume command: {keys[0]}")
            if shutil.which("xdotool"):
                xdo_keys = "+".join(
                    {"ctrl": "ctrl", "alt": "alt", "shift": "shift", "win": "super"}.get(k, k)
                    for k in keys
                )
                subprocess.run(["xdotool", "key", "--clearmodifiers", xdo_keys], check=False, timeout=3)
                return ActionResult(True, f"Executed xdotool hotkey {combo}")

        if SYSTEM == "darwin" and shutil.which("osascript"):
            key_stroke = keys[-1]
            mods = []
            for m in keys[:-1]:
                if m in {"command", "cmd"}:
                    mods.append("command down")
                elif m == "ctrl":
                    mods.append("control down")
                elif m == "alt":
                    mods.append("option down")
                elif m == "shift":
                    mods.append("shift down")
            mod_clause = f" using {{{', '.join(mods)}}}" if mods else ""
            script = f'tell application "System Events" to keystroke "{key_stroke}"{mod_clause}'
            subprocess.run(["osascript", "-e", script], check=False, timeout=3)
            return ActionResult(True, f"Executed macOS hotkey {combo}")

        return ActionResult(
            False,
            f"Install pyautogui (pip install pyautogui) to trigger hotkey '{combo}' on {platform.system()}",
        )

    def _exec_url(self, url: str) -> ActionResult:
        parsed = urllib.parse.urlparse(url.strip())
        if parsed.scheme not in {"http", "https"}:
            return ActionResult(False, "Only http:// and https:// URLs are allowed")
        webbrowser.open(url.strip())
        return ActionResult(True, f"Opened {parsed.netloc}")

    def _exec_webhook(self, action: Dict[str, Any]) -> ActionResult:
        url = str(action.get("url") or action.get("value") or "").strip()
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return ActionResult(False, "Webhook requires an http:// or https:// URL")

        method = str(action.get("method", "POST")).upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            method = "POST"

        body_raw = action.get("body")
        data = None
        headers = {"User-Agent": "OpenDeck/1.0"}
        if body_raw is not None and method != "GET":
            if isinstance(body_raw, (dict, list)):
                data = json.dumps(body_raw).encode("utf-8")
                headers["Content-Type"] = "application/json"
            elif str(body_raw).strip():
                data = str(body_raw).encode("utf-8")
                headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return ActionResult(True, f"Webhook {method} {parsed.netloc} -> HTTP {resp.status}")
        except urllib.error.HTTPError as exc:
            return ActionResult(False, f"Webhook HTTP {exc.code}")
        except urllib.error.URLError as exc:
            return ActionResult(False, f"Webhook unreachable: {exc.reason}")

    def _exec_text(self, text: str) -> ActionResult:
        if not text:
            return ActionResult(False, "Empty text snippet")
        if pyautogui is not None:
            pyautogui.write(text, interval=0.01)
            return ActionResult(True, f"Typed {len(text)} chars")
        if SYSTEM == "linux" and shutil.which("xdotool"):
            subprocess.run(["xdotool", "type", "--clearmodifiers", "--", text], check=False, timeout=5)
            return ActionResult(True, f"Typed {len(text)} chars via xdotool")
        return ActionResult(False, "Install pyautogui to type text snippets")

    def _exec_shell(self, command: str) -> ActionResult:
        if not self.allow_shell:
            return ActionResult(
                False,
                "Shell actions are disabled. Restart server with --allow-shell to enable.",
            )
        cmd = command.strip()
        if not cmd:
            return ActionResult(False, "Empty shell command")
        proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10)
        if proc.returncode == 0:
            return ActionResult(True, f"Command exited 0")
        err = (proc.stderr or proc.stdout).strip()[:120]
        return ActionResult(False, f"Exit {proc.returncode}: {err}")
