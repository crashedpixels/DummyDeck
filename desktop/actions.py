"""Cross-platform action execution engine for DummyDeck.

Every backend is tried in order of reliability for the current OS:

* Windows: native ``SendInput`` through ``ctypes`` (standard library, no install needed).
* macOS:   ``osascript`` / System Events key codes (needs Accessibility permission).
* Linux:   D-Bus for media keys and, on Wayland, for keys and text (GNOME, KDE); X's own XTest on X11.
           ``pactl`` / ``wpctl``, part of the sound system, for the volume. ``xdotool`` and ``wtype``
           are only used where those don't work, such as ``wtype`` on Sway and Hyprland.

``pyautogui`` is always the last resort when it is installed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence

import dbusproto
import linux_keys
import mpris

log = logging.getLogger("dummydeck.actions")

SYSTEM = platform.system().lower()

try:  # Optional automation library
    import pyautogui  # type: ignore

    pyautogui.FAILSAFE = False
except Exception:  # pragma: no cover - depends on the host
    pyautogui = None

MAX_MULTI_DEPTH = 4
USER_AGENT = "DummyDeck"


@dataclass
class ActionResult:
    ok: bool
    message: str
    switch_profile_id: Optional[str] = None
    # Page navigation the server resolves per phone: "open" (into a folder), "next", "prev", "back", "home".
    nav: Optional[str] = None
    image: Optional[bytes] = None  # a new picture for the pad that ran this


# --------------------------------------------------------------------------- keys

MODIFIERS = {"ctrl", "alt", "shift", "win"}
MEDIA_KEYS = {"playpause", "nexttrack", "prevtrack", "stop", "volumeup", "volumedown", "volumemute"}

_ALIASES = {
    "control": "ctrl",
    "ctl": "ctrl",
    "option": "alt",
    "opt": "alt",
    "altgr": "alt",
    "command": "win",
    "cmd": "win",
    "super": "win",
    "meta": "win",
    "windows": "win",
    "return": "enter",
    "esc": "escape",
    "del": "delete",
    "ins": "insert",
    "bksp": "backspace",
    "pgup": "pageup",
    "page_up": "pageup",
    "pgdn": "pagedown",
    "page_down": "pagedown",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
    "prtsc": "printscreen",
    "print": "printscreen",
    "spacebar": "space",
    "plus": "+",
    "media_play_pause": "playpause",
    "play_pause": "playpause",
    "media_next": "nexttrack",
    "next_track": "nexttrack",
    "media_previous": "prevtrack",
    "media_prev": "prevtrack",
    "prev_track": "prevtrack",
    "media_stop": "stop",
    "volume_up": "volumeup",
    "volume_down": "volumedown",
    "volume_mute": "volumemute",
    "mute": "volumemute",
}

_NAMED_KEYS = {
    "enter", "escape", "tab", "space", "backspace", "delete", "insert", "home", "end",
    "pageup", "pagedown", "up", "down", "left", "right", "printscreen", "capslock",
} | MEDIA_KEYS | {f"f{i}" for i in range(1, 25)}


def normalize_key(key: str) -> str:
    k = key.strip().lower()
    return _ALIASES.get(k, k)


def parse_combo(combo: str) -> List[str]:
    """Split ``ctrl+shift+m`` into canonical key names. ``ctrl++`` means ctrl and plus."""
    combo = combo.strip()
    if not combo:
        raise ValueError("Empty hotkey")
    parts: List[str] = []
    for raw in combo.replace("++", "+plus").split("+"):
        if raw.strip():
            parts.append(normalize_key(raw))
    if not parts:
        raise ValueError("Empty hotkey")
    for p in parts:
        if p not in MODIFIERS and p not in _NAMED_KEYS and len(p) != 1:
            raise ValueError(f"Unknown key '{p}'")
    return parts


def _split(keys: Sequence[str]) -> tuple:
    mods = [k for k in keys if k in MODIFIERS]
    main = [k for k in keys if k not in MODIFIERS]
    return mods, main


# ---- Linux (xdotool / wtype keysyms)

_X11_KEYSYMS = {
    "ctrl": "ctrl", "alt": "alt", "shift": "shift", "win": "super",
    "enter": "Return", "escape": "Escape", "tab": "Tab", "space": "space",
    "backspace": "BackSpace", "delete": "Delete", "insert": "Insert", "home": "Home",
    "end": "End", "pageup": "Page_Up", "pagedown": "Page_Down", "up": "Up", "down": "Down",
    "left": "Left", "right": "Right", "printscreen": "Print", "capslock": "Caps_Lock",
    "playpause": "XF86AudioPlay", "nexttrack": "XF86AudioNext", "prevtrack": "XF86AudioPrev",
    "stop": "XF86AudioStop", "volumeup": "XF86AudioRaiseVolume",
    "volumedown": "XF86AudioLowerVolume", "volumemute": "XF86AudioMute",
}
_X11_PUNCT = {
    "+": "plus", "-": "minus", "=": "equal", ",": "comma", ".": "period", "/": "slash",
    "\\": "backslash", ";": "semicolon", "'": "apostrophe", "`": "grave",
    "[": "bracketleft", "]": "bracketright",
}


def x11_keysym(key: str) -> str:
    if key in _X11_KEYSYMS:
        return _X11_KEYSYMS[key]
    if key.startswith("f") and key[1:].isdigit():
        return key.upper()
    return _X11_PUNCT.get(key, key)


def xdotool_key_cmd(keys: Sequence[str]) -> List[str]:
    return ["xdotool", "key", "--clearmodifiers", "+".join(x11_keysym(k) for k in keys)]


def wtype_key_cmd(keys: Sequence[str]) -> List[str]:
    mods, main = _split(keys)
    wmods = [{"ctrl": "ctrl", "alt": "alt", "shift": "shift", "win": "logo"}[m] for m in mods]
    cmd = ["wtype"]
    for m in wmods:
        cmd += ["-M", m]
    for k in main:
        cmd += ["-k", x11_keysym(k)]
    for m in reversed(wmods):
        cmd += ["-m", m]
    return cmd


# ---- macOS (System Events key codes)

_MAC_KEYCODES = {
    "enter": 36, "tab": 48, "space": 49, "backspace": 51, "escape": 53, "delete": 117,
    "home": 115, "end": 119, "pageup": 116, "pagedown": 121, "left": 123, "right": 124,
    "down": 125, "up": 126, "capslock": 57,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113,
    "f16": 106, "f17": 64, "f18": 79, "f19": 80, "f20": 90,
}
_MAC_MODS = {"win": "command down", "ctrl": "control down", "alt": "option down", "shift": "shift down"}


def applescript_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def macos_key_script(keys: Sequence[str]) -> Optional[str]:
    """AppleScript for a combo, or None when System Events cannot press that key."""
    mods, main = _split(keys)
    if len(main) != 1:
        return None
    key = main[0]
    if key == "volumemute":
        return "set volume output muted not (output muted of (get volume settings))"
    if key in {"volumeup", "volumedown"}:
        sign = "+" if key == "volumeup" else "-"
        return f"set volume output volume ((output volume of (get volume settings)) {sign} 6)"
    using = f" using {{{', '.join(_MAC_MODS[m] for m in mods)}}}" if mods else ""
    if key in _MAC_KEYCODES:
        return f'tell application "System Events" to key code {_MAC_KEYCODES[key]}{using}'
    if len(key) == 1:
        return f'tell application "System Events" to keystroke {applescript_string(key)}{using}'
    return None  # media transport keys, print screen, F21+


# ---- Windows (virtual-key codes for SendInput)

_WIN_VK = {
    "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "capslock": 0x14, "escape": 0x1B,
    "space": 0x20, "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "printscreen": 0x2C,
    "insert": 0x2D, "delete": 0x2E,
    "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF, "nexttrack": 0xB0,
    "prevtrack": 0xB1, "stop": 0xB2, "playpause": 0xB3,
    ";": 0xBA, "=": 0xBB, "+": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}
_WIN_EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B}


def windows_vk(key: str) -> Optional[int]:
    if key in _WIN_VK:
        return _WIN_VK[key]
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return 0x70 + int(key[1:]) - 1
    if len(key) == 1 and key.isalnum() and key.isascii():
        return ord(key.upper())
    return None


def windows_key_events(keys: Sequence[str]) -> List[tuple]:
    """(vk, key_up) pairs: modifiers down, keys down, keys up, modifiers up."""
    mods, main = _split(keys)
    vks = []
    for k in list(mods) + list(main):
        vk = windows_vk(k)
        if vk is None:
            raise ValueError(f"Key '{k}' is not supported on Windows")
        vks.append(vk)
    return [(vk, False) for vk in vks] + [(vk, True) for vk in reversed(vks)]


class _WinInput:  # pragma: no cover - exercised on Windows only
    """Minimal ctypes binding for user32.SendInput."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        ulong_ptr = ctypes.c_size_t

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ulong_ptr)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ulong_ptr)]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        self.ctypes = ctypes
        self.KEYBDINPUT = KEYBDINPUT
        self.INPUT = INPUT
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
        self.user32.SendInput.restype = wintypes.UINT

    def _send(self, inputs: list) -> None:
        arr = (self.INPUT * len(inputs))(*inputs)
        sent = self.user32.SendInput(len(inputs), arr, self.ctypes.sizeof(self.INPUT))
        if sent != len(inputs):
            raise OSError(f"SendInput sent {sent}/{len(inputs)} events (error {self.ctypes.get_last_error()})")

    def keys(self, events: List[tuple]) -> None:
        inputs = []
        for vk, up in events:
            flags = (0x0002 if up else 0) | (0x0001 if vk in _WIN_EXTENDED else 0)
            inputs.append(self.INPUT(type=1, ki=self.KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)))
        self._send(inputs)

    def text(self, text: str) -> None:
        data = text.replace("\r\n", "\n").replace("\n", "\r").encode("utf-16-le")
        inputs = []
        for i in range(0, len(data), 2):
            unit = int.from_bytes(data[i:i + 2], "little")
            for up in (False, True):
                flags = 0x0004 | (0x0002 if up else 0)  # KEYEVENTF_UNICODE
                inputs.append(self.INPUT(type=1, ki=self.KEYBDINPUT(wVk=0, wScan=unit, dwFlags=flags, time=0, dwExtraInfo=0)))
        self._send(inputs)


_win_input: Optional[_WinInput] = None


def _windows() -> _WinInput:  # pragma: no cover - Windows only
    global _win_input
    if _win_input is None:
        _win_input = _WinInput()
    return _win_input


def _pyautogui_key(key: str) -> str:
    return {"win": "command" if SYSTEM == "darwin" else "win"}.get(key, key)


def _is_wayland() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY")) or os.environ.get("XDG_SESSION_TYPE") == "wayland"


# --------------------------------------------------------------------------- executor


class ActionExecutor:
    """Executes DummyDeck button actions on Windows, macOS and Linux."""

    def __init__(self, allow_shell: bool = False, integrations: Any = None,
                 load_token: Callable[[], str] = lambda: "", save_token: Callable[[str], None] = lambda _token: None) -> None:
        self.allow_shell = allow_shell
        self.integrations = integrations  # IntegrationManager, for app action types
        self._media = mpris.MediaKeys()
        self._x11: Optional[linux_keys.X11Keyboard] = None
        self._portal = linux_keys.PortalKeyboard(load_token, save_token)

    async def close(self) -> None:
        await self._portal.close()

    # Separated so tests can stub out process execution.
    def _run(self, cmd: List[str], timeout: float = 5) -> subprocess.CompletedProcess:
        return subprocess.run(cmd, check=False, timeout=timeout, capture_output=True, text=True)

    def _which(self, name: str) -> Optional[str]:
        return shutil.which(name)

    def _run_ok(self, cmd: List[str], what: str) -> ActionResult:
        proc = self._run(cmd)
        if proc.returncode == 0:
            return ActionResult(True, what)
        err = (proc.stderr or proc.stdout or "").strip()[:120]
        return ActionResult(False, f"{cmd[0]} failed ({proc.returncode}): {err}")

    async def execute(self, action: Dict[str, Any], _depth: int = 0) -> ActionResult:
        action_type = str(action.get("type", "")).strip().lower()
        value = action.get("value", "")

        try:
            if action_type in {"hotkey", "text"} and SYSTEM == "linux":
                res = await self._linux_builtin(action_type, str(value))
                if res is not None:
                    return res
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
                to = str(action.get("to", "") or "").strip().lower()
                if to:
                    labels = {"next": "Next page", "prev": "Previous page", "back": "Back", "home": "Home page"}
                    return ActionResult(True, labels.get(to, to), nav=to)
                target = str(value).strip()
                if not target:
                    return ActionResult(False, "Missing target page")
                return ActionResult(True, f"Switched to page '{target}'", switch_profile_id=target)
            if action_type == "folder":
                target = str(value).strip()
                if not target:
                    return ActionResult(False, "Missing folder")
                return ActionResult(True, "Opened folder", switch_profile_id=target, nav="open")
            if action_type == "cycle":
                # The server runs one step per press (it knows which); run directly, do the first step.
                steps = action.get("steps") or []
                if not steps:
                    return ActionResult(False, "Cycle has no steps")
                return await self.execute(steps[0].get("action", {}), _depth + 1)
            if action_type == "multi":
                if _depth >= MAX_MULTI_DEPTH:
                    return ActionResult(False, "Multi actions nested too deeply")
                steps = action.get("steps", [])
                if not isinstance(steps, list) or not steps:
                    return ActionResult(False, "Multi action has no steps")
                last_switch, last_nav, image = None, None, None
                skipped = []
                for i, step in enumerate(steps, 1):
                    res = await self.execute(step, _depth + 1)
                    if res.switch_profile_id or res.nav:
                        last_switch, last_nav = res.switch_profile_id, res.nav
                    image = res.image or image
                    if not res.ok and step.get("optional"):
                        skipped.append(f"step {i} failed: {res.message}")
                    elif not res.ok:
                        return ActionResult(False, f"Step {i} failed: {res.message}", last_switch, last_nav)
                message = f"Ran {len(steps)} steps" + (f" ({'; '.join(skipped)})" if skipped else "")
                return ActionResult(True, message, switch_profile_id=last_switch, nav=last_nav, image=image)
            if self.integrations is not None and self.integrations.handles(action_type):
                return await self.integrations.execute(action)
            return ActionResult(False, f"Unsupported action type: {action_type or '(none)'}")
        except ValueError as exc:  # bad configuration, e.g. an unknown key name
            log.warning("Action %s rejected: %s", action_type, exc)
            return ActionResult(False, str(exc))
        except Exception as exc:
            log.exception("Action execution failed for %s", action_type)
            return ActionResult(False, str(exc) or exc.__class__.__name__)

    # ---- hotkey

    def _exec_hotkey(self, combo: str) -> ActionResult:
        keys = parse_combo(combo)
        if SYSTEM == "windows":
            return self._hotkey_windows(combo, keys)
        if SYSTEM == "darwin":
            return self._hotkey_macos(combo, keys)
        return self._hotkey_linux(combo, keys)

    def _hotkey_pyautogui(self, combo: str, keys: List[str]) -> Optional[ActionResult]:
        if pyautogui is None:
            return None
        names = [_pyautogui_key(k) for k in keys]
        if len(names) == 1:
            pyautogui.press(names[0])
        else:
            pyautogui.hotkey(*names)
        return ActionResult(True, f"Pressed {combo}")

    def _hotkey_windows(self, combo: str, keys: List[str]) -> ActionResult:  # pragma: no cover
        _windows().keys(windows_key_events(keys))
        return ActionResult(True, f"Pressed {combo}")

    def _hotkey_macos(self, combo: str, keys: List[str]) -> ActionResult:
        script = macos_key_script(keys)
        if script is not None and self._which("osascript"):
            return self._run_ok(["osascript", "-e", script], f"Pressed {combo}")
        res = self._hotkey_pyautogui(combo, keys)
        if res is not None:
            return res
        return ActionResult(False, f"'{combo}' needs pyautogui on macOS (pip install pyautogui)")

    async def _linux_builtin(self, kind: str, value: str) -> Optional[ActionResult]:
        """What Linux desktops can do by themselves. None: not on this one."""
        if kind == "text":
            if not value:
                return None
            chords, done = linux_keys.text_chords(value), f"Typed {len(value)} chars"
        else:
            keys = parse_combo(value)
            if len(keys) == 1 and keys[0] in mpris.METHODS:
                try:
                    player = await self._media.press(keys[0])
                    return ActionResult(True, f"Media: {player}") if player else ActionResult(False, "No music player is open")
                except (OSError, dbusproto.DBusError, asyncio.TimeoutError) as exc:
                    log.info("Media key over D-Bus: %s", exc)
            if len(keys) == 1 and keys[0] in MEDIA_KEYS and (self._which("pactl") or self._which("wpctl")):
                return None
            chords, done = [[linux_keys.keysym(k) for k in keys]], f"Pressed {value}"
        try:
            await self._send_linux_keys(chords, typing=kind == "text")
        except linux_keys.NotAllowed as exc:
            return ActionResult(False, str(exc))
        except linux_keys.Unsupported as exc:
            log.info("Built-in keys: %s", exc)
            return None
        if kind == "text" and _is_wayland() and not value.isascii():
            done += " (the desktop skips characters your keyboard layout doesn't have)"
        return ActionResult(True, done)

    async def _send_linux_keys(self, chords: List[List[int]], typing: bool) -> None:
        if _is_wayland():
            await self._portal.send(chords)
            return
        if self._x11 is None:
            self._x11 = linux_keys.X11Keyboard()
        await asyncio.to_thread(self._x11.send, chords, typing)

    def _hotkey_linux(self, combo: str, keys: List[str]) -> ActionResult:
        if len(keys) == 1 and keys[0] in MEDIA_KEYS:
            res = self._volume_linux(keys[0])
            if res is not None:
                return res
        if not _is_wayland() and self._which("xdotool"):
            return self._run_ok(xdotool_key_cmd(keys), f"Pressed {combo}")
        if _is_wayland() and self._which("wtype"):
            return self._run_ok(wtype_key_cmd(keys), f"Pressed {combo}")
        res = self._hotkey_pyautogui(combo, keys)
        if res is not None:
            return res
        return ActionResult(False, self._no_keys_message())

    @staticmethod
    def _no_keys_message() -> str:
        if _is_wayland():
            return "This desktop has no built-in way to press keys for other apps. On Sway and Hyprland, install wtype"
        return "No desktop session to press keys in"

    def _volume_linux(self, key: str) -> Optional[ActionResult]:
        if key in {"volumeup", "volumedown", "volumemute"}:
            if self._which("pactl"):
                if key == "volumemute":
                    cmd = ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"]
                else:
                    cmd = ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "+5%" if key == "volumeup" else "-5%"]
                return self._run_ok(cmd, f"Volume: {key}")
            if self._which("wpctl"):
                if key == "volumemute":
                    cmd = ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"]
                else:
                    cmd = ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%+" if key == "volumeup" else "5%-"]
                return self._run_ok(cmd, f"Volume: {key}")
        return None

    # ---- url / webhook

    def _exec_url(self, url: str) -> ActionResult:
        parsed = urllib.parse.urlparse(url.strip())
        if parsed.scheme not in {"http", "https"}:
            return ActionResult(False, "Only http:// and https:// URLs are allowed")
        if not webbrowser.open(url.strip()):
            return ActionResult(False, "No web browser available")
        return ActionResult(True, f"Opened {parsed.netloc}")

    def _exec_webhook(self, action: Dict[str, Any]) -> ActionResult:
        url = str(action.get("url") or action.get("value") or "").strip()
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return ActionResult(False, "Webhook requires an http:// or https:// URL")

        method = str(action.get("method", "POST")).upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            method = "POST"

        headers = {"User-Agent": USER_AGENT}
        body_raw = action.get("body")
        data = None
        if body_raw is not None and method != "GET":
            if isinstance(body_raw, (dict, list)):
                data = json.dumps(body_raw).encode("utf-8")
                headers["Content-Type"] = "application/json"
            elif str(body_raw).strip():
                text = str(body_raw)
                data = text.encode("utf-8")
                try:
                    json.loads(text)
                    headers["Content-Type"] = "application/json"
                except ValueError:
                    headers["Content-Type"] = "text/plain; charset=utf-8"
        extra = action.get("headers") or {}
        if isinstance(extra, dict):
            for k, v in extra.items():
                headers[str(k)] = str(v)

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return ActionResult(True, f"{method} {parsed.netloc} -> HTTP {resp.status}")
        except urllib.error.HTTPError as exc:
            return ActionResult(False, f"{method} {parsed.netloc} -> HTTP {exc.code}")
        except urllib.error.URLError as exc:
            return ActionResult(False, f"Webhook unreachable: {exc.reason}")
        except TimeoutError:
            return ActionResult(False, "Webhook timed out")

    # ---- text

    def _exec_text(self, text: str) -> ActionResult:
        if not text:
            return ActionResult(False, "Empty text snippet")
        done = f"Typed {len(text)} chars"
        if SYSTEM == "windows":  # pragma: no cover
            _windows().text(text)
            return ActionResult(True, done)
        if SYSTEM == "darwin" and self._which("osascript"):
            script = f'tell application "System Events" to keystroke {applescript_string(text)}'
            return self._run_ok(["osascript", "-e", script], done)
        if SYSTEM == "linux":
            if not _is_wayland() and self._which("xdotool"):
                return self._run_ok(["xdotool", "type", "--clearmodifiers", "--", text], done)
            if _is_wayland() and self._which("wtype"):
                return self._run_ok(["wtype", "--", text], done)
        if pyautogui is not None:
            if not text.isascii():
                return ActionResult(False, "pyautogui can only type ASCII")
            pyautogui.write(text, interval=0.01)
            return ActionResult(True, done)
        return ActionResult(False, self._no_keys_message() if SYSTEM == "linux" else "Install pyautogui to type text")

    # ---- shell

    def _exec_shell(self, command: str) -> ActionResult:
        if not self.allow_shell:
            return ActionResult(False, "Shell actions are disabled. Restart the server with --allow-shell.")
        cmd = command.strip()
        if not cmd:
            return ActionResult(False, "Empty shell command")
        try:
            proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            return ActionResult(False, "Command timed out after 10s")
        if proc.returncode == 0:
            return ActionResult(True, "Command exited 0")
        err = (proc.stderr or proc.stdout).strip()[:120]
        return ActionResult(False, f"Exit {proc.returncode}: {err}")
