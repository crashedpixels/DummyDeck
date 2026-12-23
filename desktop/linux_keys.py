"""Pressing keys on Linux without extra tools.

* Wayland: the desktop's "remote desktop" portal, over D-Bus (GNOME, KDE Plasma). The desktop asks the user once.
* X11: there is no D-Bus way, but X's own XTest extension does it, through libraries every X11 desktop has.

Keys are X keysyms (https://www.x.org/releases/current/doc/xproto/x11protocol.html#keysym_encoding), which both
use. A chord is a list of them, pressed together.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import secrets
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import dbusproto

log = logging.getLogger("dummydeck.keys")

KEYSYMS = {
    "ctrl": 0xFFE3, "alt": 0xFFE9, "shift": 0xFFE1, "win": 0xFFEB,
    "enter": 0xFF0D, "escape": 0xFF1B, "tab": 0xFF09, "space": 0x20, "backspace": 0xFF08, "delete": 0xFFFF,
    "insert": 0xFF63, "home": 0xFF50, "end": 0xFF57, "pageup": 0xFF55, "pagedown": 0xFF56,
    "up": 0xFF52, "down": 0xFF54, "left": 0xFF51, "right": 0xFF53, "printscreen": 0xFF61, "capslock": 0xFFE5,
    "playpause": 0x1008FF14, "stop": 0x1008FF15, "prevtrack": 0x1008FF16, "nexttrack": 0x1008FF17,
    "volumedown": 0x1008FF11, "volumemute": 0x1008FF12, "volumeup": 0x1008FF13,
    **{f"f{i}": 0xFFBD + i for i in range(1, 25)},
}


class Unsupported(Exception):
    """This desktop has no such way to press keys."""


class NotAllowed(Exception):
    """The desktop asked, and the answer wasn't yes."""


def keysym(key: str) -> int:
    """A key's name, or one character."""
    if key in KEYSYMS:
        return KEYSYMS[key]
    if key in "\n\t":
        return KEYSYMS["enter" if key == "\n" else "tab"]
    code = ord(key)
    return code if 0x20 <= code <= 0x7E or 0xA0 <= code <= 0xFF else 0x01000000 | code


def text_chords(text: str) -> List[List[int]]:
    return [[keysym(c)] for c in text.replace("\r\n", "\n").replace("\r", "\n") if c >= " " or c in "\n\t"]


# --------------------------------------------------------------------------- X11

_SHIFT = KEYSYMS["shift"]
# Shift, Control, Meta, Alt, Super and Hyper on both sides, and AltGr; not Caps Lock (0xFFE5)
_HELD_MODIFIERS = {0xFFE1, 0xFFE2, 0xFFE3, 0xFFE4, *range(0xFFE7, 0xFFEF), 0xFE03}
_CAPS_LOCK_MASK = 2


class X11Keyboard:
    def __init__(self) -> None:
        try:
            self._x = x = ctypes.CDLL("libX11.so.6")
            self._t = t = ctypes.CDLL("libXtst.so.6")
        except OSError as exc:
            raise Unsupported(str(exc)) from None
        display, code, sym, integer = ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_ulong, ctypes.c_int
        numbers = ctypes.POINTER(integer)
        x.XOpenDisplay.restype, x.XOpenDisplay.argtypes = display, [ctypes.c_char_p]
        x.XCloseDisplay.argtypes = [display]
        x.XSync.argtypes = [display, integer]
        x.XDisplayKeycodes.argtypes = [display, numbers, numbers]
        x.XkbKeycodeToKeysym.restype, x.XkbKeycodeToKeysym.argtypes = sym, [display, code, integer, integer]
        x.XkbGetState.argtypes = [display, ctypes.c_uint, ctypes.c_char_p]
        x.XQueryKeymap.argtypes = [display, ctypes.c_char_p]
        x.XChangeKeyboardMapping.argtypes = [display, integer, integer, ctypes.POINTER(sym), integer]
        t.XTestQueryExtension.argtypes = [display, numbers, numbers, numbers, numbers]
        t.XTestFakeKeyEvent.argtypes = [display, ctypes.c_uint, integer, ctypes.c_ulong]
        # Xlib's own handler ends the whole program on any error
        self._on_error = ctypes.CFUNCTYPE(integer, display, display)(lambda _display, _event: 0)
        x.XSetErrorHandler(self._on_error)
        self._lock = threading.Lock()

    def send(self, chords: List[List[int]], typing: bool = False) -> None:
        """Blocks while it types. `typing`: Caps Lock shouldn't change the letters."""
        with self._lock:
            display = self._x.XOpenDisplay(None)
            if not display:
                raise Unsupported("no X11 display")
            try:
                n = [ctypes.c_int() for _ in range(4)]
                if not self._t.XTestQueryExtension(display, *map(ctypes.byref, n)):
                    raise Unsupported("this X server has no XTest")
                self._send(display, chords, typing)
            finally:
                self._x.XCloseDisplay(display)

    def _send(self, display: Any, chords: List[List[int]], typing: bool) -> None:
        x = self._x
        low, high = ctypes.c_int(), ctypes.c_int()
        x.XDisplayKeycodes(display, ctypes.byref(low), ctypes.byref(high))
        state = ctypes.create_string_buffer(64)  # XkbStateRec: the layout in use is byte 0, locked modifiers byte 9
        x.XkbGetState(display, 0x100, state)
        layout, caps = state.raw[0], typing and bool(state.raw[9] & _CAPS_LOCK_MASK)

        where: Dict[int, tuple] = {}  # keysym -> (keycode, needs shift)
        spare = []
        for code in range(low.value, high.value + 1):
            symbols = [x.XkbKeycodeToKeysym(display, code, layout, level) for level in (0, 1)]
            for level, symbol in enumerate(symbols):
                if symbol:
                    where.setdefault(symbol, (code, level == 1))
            if not any(symbols) and not x.XkbKeycodeToKeysym(display, code, 0, 0):
                spare.append(code)

        keymap = ctypes.create_string_buffer(32)
        x.XQueryKeymap(display, keymap)
        held = [code for code in range(low.value, high.value + 1)
                if keymap.raw[code // 8] >> (code % 8) & 1 and x.XkbKeycodeToKeysym(display, code, 0, 0) in _HELD_MODIFIERS]
        caps_key = where.get(KEYSYMS["capslock"], (0, False))[0] if caps else 0
        for code in held:
            self._key(display, code, False)
        if caps_key:
            self._tap(display, caps_key)
        try:
            while chords:
                # Characters the layout doesn't have are put on unused keys for a moment, as many as fit at a time
                borrowed: Dict[int, tuple] = {}
                count = 0
                for chord in chords:
                    missing = {s for s in chord if s not in where and s not in borrowed}
                    if len(borrowed) + len(missing) > len(spare):
                        break
                    for symbol in missing:
                        borrowed[symbol] = (spare[len(borrowed)], False)
                    count += 1
                if not count:
                    raise Unsupported("the keyboard layout has no room for this character")
                self._type(display, chords[:count], {**where, **borrowed}, borrowed)
                chords = chords[count:]
        finally:
            if caps_key:
                self._tap(display, caps_key)
            for code in held:
                self._key(display, code, True)
            x.XSync(display, 0)

    def _type(self, display: Any, chords: List[List[int]], where: Dict[int, tuple], borrowed: Dict[int, tuple]) -> None:
        def assign(symbols: Dict[int, int]) -> None:
            for code, symbol in symbols.items():
                self._x.XChangeKeyboardMapping(display, code, 2, (ctypes.c_ulong * 2)(symbol, symbol), 1)
            self._x.XSync(display, 0)

        if borrowed:
            assign({code: symbol for symbol, (code, _) in borrowed.items()})
            time.sleep(0.1)  # apps need a moment to notice
        try:
            for chord in chords:
                codes = []
                for symbol in chord:
                    code, shift = where[symbol]
                    if shift and _SHIFT not in chord:
                        codes.append(where[_SHIFT][0])
                    codes.append(code)
                for code in codes:
                    self._key(display, code, True)
                for code in reversed(codes):
                    self._key(display, code, False)
                self._x.XSync(display, 0)
                time.sleep(0.005)
        finally:
            if borrowed:
                time.sleep(0.1)  # or apps would look the last characters up too late
                assign({code: 0 for code, _ in borrowed.values()})

    def _tap(self, display: Any, code: int) -> None:
        self._key(display, code, True)
        self._key(display, code, False)

    def _key(self, display: Any, code: int, down: bool) -> None:
        self._t.XTestFakeKeyEvent(display, code, int(down), 0)


# --------------------------------------------------------------------------- the portal (D-Bus)

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
REMOTE = "org.freedesktop.portal.RemoteDesktop"
ANSWER_SECONDS = 90
KEYBOARD = 1
UNTIL_REVOKED = 2


class PortalKeyboard:
    """Keeps one session open: the desktop shows that something can press keys as long as it is."""

    def __init__(self, load_token: Callable[[], str], save_token: Callable[[str], None]) -> None:
        # The desktop gives a new token each time, which skips its question the next time
        self._load_token, self._save_token = load_token, save_token
        self._bus: Optional[dbusproto.SessionBus] = None
        self._session = ""
        self._watcher: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()
        self._asking = False

    async def close(self) -> None:
        self._session = ""
        if self._watcher is not None:
            self._watcher.cancel()
            self._watcher = None
        bus, self._bus = self._bus, None
        if bus is not None:
            await bus.close()

    async def send(self, chords: List[List[int]]) -> None:
        if self._asking:
            raise NotAllowed("Your PC is asking whether to allow this. Answer it there first")
        async with self._lock:
            if not self._session:
                self._asking = True
                try:
                    await self._open()
                except BaseException:
                    await self.close()
                    raise
                finally:
                    self._asking = False
            for chord in chords:
                pressed: List[int] = []
                try:
                    for symbol in chord:
                        pressed.append(symbol)
                        await self._key(symbol, True)
                finally:
                    for symbol in reversed(pressed):
                        if self._session:
                            await self._key(symbol, False)

    async def _key(self, symbol: int, down: bool) -> None:
        if self._bus is None or not self._session:
            raise NotAllowed("The desktop stopped DummyDeck from pressing keys. Press the pad again to be asked again")
        await self._bus.call(PORTAL, PORTAL_PATH, REMOTE, "NotifyKeyboardKeysym", "oa{sv}iu", self._session, {}, symbol, int(down))

    async def _open(self) -> None:
        try:
            self._bus = await dbusproto.SessionBus.connect()
        except (OSError, dbusproto.DBusError, asyncio.TimeoutError) as exc:
            raise Unsupported(f"no session bus: {exc}") from None
        await self._bus.match(f"type='signal',sender='{PORTAL}'")
        try:
            created = await self._request("CreateSession", "a{sv}", options={"session_handle_token": ("s", "dummydeck" + secrets.token_hex(8))})
            session = created["session_handle"]
            options: Dict[str, Any] = {"types": ("u", KEYBOARD), "persist_mode": ("u", UNTIL_REVOKED)}
            token = self._load_token()
            if token:
                options["restore_token"] = ("s", token)
            await self._request("SelectDevices", "oa{sv}", session, options=options)
        except (dbusproto.DBusError, asyncio.TimeoutError, KeyError) as exc:
            raise Unsupported(f"no remote desktop portal: {exc}") from None
        log.info("Asking the desktop for permission to press keys")
        try:
            granted = await self._request("Start", "osa{sv}", session, "", options={}, timeout=ANSWER_SECONDS)
        except asyncio.TimeoutError:
            raise NotAllowed("Nobody answered the question on your PC. Press the pad again to be asked again") from None
        if not granted.get("devices", 0) & KEYBOARD:
            raise NotAllowed("The desktop didn't allow the keyboard")
        if granted.get("restore_token"):
            self._save_token(granted["restore_token"])
        self._session = session
        self._watcher = asyncio.get_running_loop().create_task(self._watch(self._bus, session))

    async def _request(self, member: str, signature: str, *args: Any, options: Dict[str, Any], timeout: float = 20) -> Dict[str, Any]:
        """The portal answers a call with a signal, once it (or the user) is done."""
        assert self._bus is not None
        token = "dummydeck" + secrets.token_hex(8)
        expected = {f"{PORTAL_PATH}/request/{self._bus.name[1:].replace('.', '_')}/{token}"}
        reply = await self._bus.call(PORTAL, PORTAL_PATH, REMOTE, member, signature, *args,
                                     {**options, "handle_token": ("s", token)}, timeout=20)
        expected.add(reply[0])

        async def response() -> List[Any]:
            assert self._bus is not None
            while (msg := await self._bus.signals.get()) is not None:
                if msg.fields.get("member") == "Response" and msg.fields.get("path") in expected:
                    return msg.body
            raise ConnectionError("the session bus closed the connection")

        code, results = await asyncio.wait_for(response(), timeout)
        if code:
            raise NotAllowed("The desktop didn't allow DummyDeck to press keys. Press the pad again to be asked again")
        return results

    async def _watch(self, bus: dbusproto.SessionBus, session: str) -> None:
        while (msg := await bus.signals.get()) is not None:
            if msg.fields.get("member") == "Closed" and msg.fields.get("path") == session:
                break
        log.info("The desktop ended the permission to press keys")
        self._watcher = None
        await self.close()
