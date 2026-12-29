#!/usr/bin/env python3
"""DummyDeck Desktop Server — Zero-dependency async HTTP + RFC 6455 WebSocket server.

Run:
    python3 dummydeck_server.py
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import re
import ipaddress
import asyncio
import json
import logging
import mimetypes
import os
import secrets
import socket
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

import backup
import qr
from actions import ActionExecutor, ActionResult
from discovery import DISCOVERY_PORT, start_discovery_responder
from integrations import REGISTRY, IntegrationManager
from profiles import ProfileStore
from wsproto import OP_CLOSE, OP_CONT, OP_PING, OP_PONG, OP_TEXT
from wsproto import accept_key as ws_accept_key
from wsproto import encode_frame as ws_encode_frame
from wsproto import read_frame as ws_read_frame

SERVER_VERSION = "1.12.1"


log = logging.getLogger("dummydeck.server")
mimetypes.add_type("application/manifest+json", ".webmanifest")

AUTH_TIMEOUT_S = 15
MAX_IMAGE_BYTES = 1536 * 1024
IMAGE_ID_RE = re.compile(r"^[0-9a-f]{16}\.(png|jpg|webp|gif)$")
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}
CLIENT_FRAME_LIMIT = 4 * 1024 * 1024
LOCAL_IPS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}



class AuthRateLimiter:
    """Per-IP PIN guessing limiter.

    The first ``free_attempts`` failures are free; each further failure locks the IP
    out for ``base_lockout`` seconds, doubling up to ``max_lockout``. A success resets.
    """

    def __init__(
        self,
        free_attempts: int = 5,
        base_lockout: float = 30.0,
        max_lockout: float = 900.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.free_attempts = free_attempts
        self.base_lockout = base_lockout
        self.max_lockout = max_lockout
        self.clock = clock
        self._fails: Dict[str, int] = {}
        self._locked_until: Dict[str, float] = {}

    def retry_after(self, ip: str) -> float:
        """Seconds until ``ip`` may try again (0 when it may try now)."""
        return max(0.0, self._locked_until.get(ip, 0.0) - self.clock())

    def failure(self, ip: str) -> None:
        n = self._fails.get(ip, 0) + 1
        self._fails[ip] = n
        if n >= self.free_attempts:
            lock = min(self.max_lockout, self.base_lockout * 2 ** (n - self.free_attempts))
            self._locked_until[ip] = self.clock() + lock
            log.warning("PIN failure #%d from %s; locked out for %ds", n, ip, lock)

    def success(self, ip: str) -> None:
        self._fails.pop(ip, None)
        self._locked_until.pop(ip, None)


def _host_only(host_header: str) -> str:
    """Strip the port from a Host header value, handling [IPv6]:port."""
    h = host_header.strip().lower()
    if h.startswith("["):
        return h[1:h.find("]")] if "]" in h else h
    if h.count(":") == 1:
        return h.split(":", 1)[0]
    return h


def get_lan_ips() -> List[str]:
    """Return likely LAN IPv4 addresses for display in the console and Config Studio."""
    ips: List[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            primary = s.getsockname()[0]
            if primary and not primary.startswith("127."):
                ips.append(primary)
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = info[4][0]
            if addr and not addr.startswith("127.") and addr not in ips:
                ips.append(addr)
    except OSError:
        pass
    return ips or ["127.0.0.1"]


def write_private(path: Path, config: Dict[str, Any]) -> None:
    """Save the settings so that only this user can read them: they hold the PIN, passwords and sign-ins."""
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)  # one left by a crash would keep its own permissions
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
    os.replace(tmp, path)


def load_or_create_config(path: Path, reset_pin: bool = False) -> Dict[str, Any]:
    config: Dict[str, Any] = {}
    if path.exists():
        try:
            path.chmod(0o600)  # up to 1.12.0 other users of the PC could read it
        except OSError as exc:
            log.warning("Other users of this PC may be able to read %s: %s", path, exc)
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            config = {}

    changed = False
    if "server_name" not in config:
        config["server_name"] = socket.gethostname() or "DummyDeck-PC"
        changed = True
    if reset_pin or not str(config.get("pin", "")).strip():
        config["pin"] = f"{secrets.randbelow(900000) + 100000}"
        changed = True
    if reset_pin or len(str(config.get("cast_key", ""))) < 16:
        # Deck-only key for cast links (Nest Hub): can press pads, never edit, never the PIN.
        config["cast_key"] = secrets.token_urlsafe(18)
        changed = True

    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_private(path, config)
    return config


def image_name(data: bytes) -> str:
    """The id of a pad image: a hash of its content, and its type."""
    if not data:
        raise ValueError("Empty image")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"Image is larger than {MAX_IMAGE_BYTES // 1024} KB; use a smaller one")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        ext = "jpg"
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        ext = "gif"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = "webp"
    else:
        raise ValueError("Only PNG, JPEG, WebP and GIF images are supported")
    return f"{hashlib.sha256(data).hexdigest()[:16]}.{ext}"


def runs_dummytuber_rule(action: Dict[str, Any]) -> bool:
    """Whether an action, or any step in it, runs a DummyTuber rule (those can press pads themselves)."""
    if action.get("type") == "dummytuber" and action.get("op") == "rule":
        return True
    steps = action.get("steps") or []
    return any(runs_dummytuber_rule(s.get("action") if isinstance(s.get("action"), dict) else s) for s in steps)


MAX_RULES = 100
# A trigger that keeps setting itself off (muting presses a pad that unmutes) is stopped after this many presses
TRIGGER_LIMIT, TRIGGER_WINDOW_S = 8, 20.0
MAX_LIVE_TEXT = 60
LIVE_TOKEN_RE = re.compile(r"\{([a-z]+(?::[\w.]+)?)\}")


PRESSED = {"combo", "key", "knob"}  # things that happen in a moment, with nothing to end them


def clean_target(value: Any, may_go_back: bool = False) -> Optional[Dict[str, Any]]:
    """What a rule does: null, {"page": id}, {"page": id, "button": id} or {"back": true}."""
    if value is None:
        return None
    if isinstance(value, dict):
        if may_go_back and value.get("back") is True:
            return {"back": True}
        if value.get("page"):
            return {k: str(value[k]) for k in ("page", "button") if value.get(k)}
    raise ValueError("A rule has a target that is neither a page nor a pad")


def clean_triggers(raw: Any) -> List[Dict[str, Any]]:
    """Check the triggers Config Studio sends: {"when": {"type", "op"}, "start": target, "stop": target}.

    `when` is something an app reports, such as {"type": "discord", "op": "mute"}, or a button combination:
    {"type": "dummypsc", "op": "combo", "combo": "ps+triangle"}, or something on a MIDI controller:
    {"type": "midi", "op": "key" or "knob", "combo": "1/36"} (channel/number). A knob sets a volume: {"volume": app, or "" for all sound}.
    """
    if not isinstance(raw, list) or len(raw) > MAX_RULES:
        raise ValueError(f"triggers must be a list of at most {MAX_RULES}")
    triggers = []
    for item in raw:
        when = item.get("when") if isinstance(item, dict) else None
        if not isinstance(when, dict) or not when.get("type") or not when.get("op"):
            raise ValueError("A trigger needs something to react to")
        clean = {k: str(when[k]).strip().lower() for k in ("type", "op", "combo") if when.get(k)}
        if clean["op"] in PRESSED and not clean.get("combo"):
            raise ValueError("Choose the buttons for the combination" if clean["op"] == "combo" else "Move the key or knob first")
        if clean["op"] == "knob":
            start = item.get("start")
            if start is not None and not (isinstance(start, dict) and isinstance(start.get("volume"), str)):
                raise ValueError("A knob can only set a volume")
            triggers.append({"when": clean, "start": start and {"volume": start["volume"].strip()}, "stop": None})
            continue
        triggers.append({"when": clean, "start": clean_target(item.get("start")), "stop": clean_target(item.get("stop"))})
    return triggers


def clean_game_rules(raw: Any) -> List[Dict[str, Any]]:
    """Check the rules Config Studio sends: what to do when a game starts and ends.

    A rule is {"game": name or "*", "start": target, "stop": target}. A target is null, {"page": id},
    {"page": id, "button": id} or, for stop, {"back": true}.
    """
    if not isinstance(raw, list) or len(raw) > MAX_RULES:
        raise ValueError(f"rules must be a list of at most {MAX_RULES}")
    rules = []
    for rule in raw:
        if not isinstance(rule, dict) or not str(rule.get("game") or "").strip():
            raise ValueError("A game rule needs a game")
        rules.append({"game": str(rule["game"]).strip(), "start": clean_target(rule.get("start")),
                      "stop": clean_target(rule.get("stop"), may_go_back=True)})
    return rules


@dataclass(eq=False)
class WsClient:
    writer: asyncio.StreamWriter
    remote: str
    remote_ip: str = ""
    authenticated: bool = False
    active_profile_id: str = "default"
    button_states: Dict[str, bool] = field(default_factory=dict)
    button_steps: Dict[str, int] = field(default_factory=dict)
    live: Dict[str, Any] = field(default_factory=dict)
    nav_stack: List[str] = field(default_factory=list)  # pages to return to from folders
    before_game: Optional[tuple] = None  # (page, nav_stack, the page the game showed), to go back to
    device_name: str = "Unknown device"
    kind: str = "phone"  # "phone" or "studio" (Config Studio's live connection)
    connected_at: float = field(default_factory=time.time)

    async def send_json(self, obj: Dict[str, Any]) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.writer.write(ws_encode_frame(raw, OP_TEXT))
        await self.writer.drain()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        payload = struct.pack("!H", code) + reason.encode("utf-8")[:120]
        try:
            self.writer.write(ws_encode_frame(payload, OP_CLOSE))
            await self.writer.drain()
        except OSError:
            pass
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except OSError:
            pass


class DummyDeckServer:
    def __init__(
        self,
        host: str,
        port: int,
        config: Dict[str, Any],
        store: ProfileStore,
        static_dir: Path,
        images_dir: Optional[Path] = None,
        allowed_hosts: Iterable[str] = (),
        limiter: Optional[AuthRateLimiter] = None,
        save_config: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.config = config
        self.config.pop("keyboard_permission", None)  # an earlier version could press keys
        self.store = store
        self.static_dir = static_dir
        self.images_dir = images_dir or (static_dir.parent / "images")
        self.cycle_steps: Dict[str, int] = {}  # "page/button" -> next step of a cycle pad
        self.clients: Set[WsClient] = set()
        self.save_config = save_config or (lambda _cfg: None)
        self._forget_removed_apps()
        self.integrations = IntegrationManager(
            settings=dict(config.get("integrations") or {}),
            save=self._save_integrations,
            on_change=self._on_integrations_change,
            deck_url=self.cast_deck_url,
            on_game=self.game_changed,
            on_combo=self.combo_pressed,
            on_knob=self.knob_turned,
        )
        self._trigger_states: Dict[str, bool] = {}  # what each trigger's app last reported
        self._trigger_presses: Dict[str, List[float]] = {}
        self._volumes: Dict[str, int] = {}  # what a knob asks for, by app, while it's being set
        self._live_images: Dict[str, bytes] = {}  # covers and the like: in memory only, newest last
        self._game_lock = asyncio.Lock()  # a game's end waits until its start is dealt with
        self._tasks: Set[asyncio.Task] = set()
        self._pad_pictures: Set[str] = set()  # images made by pads, deleted once replaced
        self.executor = ActionExecutor(integrations=self.integrations)
        self._last_integrations = ""
        self.limiter = limiter or AuthRateLimiter()
        hostname = (socket.gethostname() or "").lower()
        self.allowed_hostnames = {"localhost", hostname, f"{hostname}.local"} | {
            h.strip().lower() for h in allowed_hosts if h.strip()
        }
        self.allowed_hostnames.discard("")

    def _forget_removed_apps(self) -> None:
        """Drop the settings (sign-ins included) and triggers of apps this version no longer supports."""
        kept = {k: v for k, v in (self.config.get("integrations") or {}).items() if k in REGISTRY}
        triggers = [t for t in self.config.get("triggers") or [] if t["when"]["type"] in REGISTRY]
        if len(kept) < len(self.config.get("integrations") or {}) or len(triggers) < len(self.config.get("triggers") or []):
            self.config.update(integrations=kept, triggers=triggers)
            self.save_config(self.config)

    @property
    def pin(self) -> str:
        return str(self.config["pin"])

    @property
    def server_name(self) -> str:
        return str(self.config["server_name"])

    async def broadcast(self, message: Dict[str, Any]) -> None:
        dead: List[WsClient] = []
        for client in list(self.clients):
            if not client.authenticated:
                continue
            try:
                await client.send_json(message)
            except OSError:
                dead.append(client)
        for client in dead:
            self.clients.discard(client)

    def has_profile(self, profile_id: str) -> bool:
        return any(p["id"] == profile_id for p in self.store.profiles)

    def phones(self) -> List[Dict[str, str]]:
        return [
            {"device_name": c.device_name, "remote": c.remote}
            for c in self.clients
            if c.authenticated and c.kind == "phone"
        ]

    async def push_studio(self, message: Dict[str, Any]) -> None:
        """Send to Config Studio tabs only."""
        for client in list(self.clients):
            if client.authenticated and client.kind == "studio":
                try:
                    await client.send_json(message)
                except OSError:
                    self.clients.discard(client)

    async def _on_integrations_change(self) -> None:
        await self.push_button_states()
        await self.push_live()
        self._check_triggers()
        described = self.integrations.describe()
        key = json.dumps(described, sort_keys=True, default=str)
        if key != self._last_integrations:
            self._last_integrations = key
            await self.push_studio({"type": "integrations", "integrations": described})

    def _save_integrations(self, data: Dict[str, Any]) -> None:
        self.config["integrations"] = data
        self.save_config(self.config)

    # ------------------------------------------------------------ live button state

    def compute_button_states(self) -> Dict[str, bool]:
        """'profile/button' -> on/off for every button whose app reports state."""
        states: Dict[str, bool] = {}
        for profile in self.store.profiles:
            for btn in profile.get("buttons", []):
                state = self.integrations.button_state(btn["action"])
                if state is not None:
                    states[f"{profile['id']}/{btn['id']}"] = bool(state)
        return states

    def compute_button_steps(self) -> Dict[str, int]:
        """'page/button' -> the step a cycle pad runs next (its look follows that step)."""
        steps: Dict[str, int] = {}
        for profile in self.store.profiles:
            for btn in profile.get("buttons", []):
                if btn["action"].get("type") == "cycle":
                    key = f"{profile['id']}/{btn['id']}"
                    steps[key] = self.cycle_steps.get(key, 0) % len(btn["action"]["steps"])
        return steps

    async def push_button_steps(self) -> None:
        steps = self.compute_button_steps()
        for client in list(self.clients):
            if not client.authenticated:
                continue
            diff = {k: v for k, v in steps.items() if client.button_steps.get(k) != v}
            if not diff:
                continue
            client.button_steps = dict(steps)
            try:
                await client.send_json({"type": "button_steps", "steps": diff})
            except OSError:
                self.clients.discard(client)

    def compute_live(self) -> Dict[str, Any]:
        """Text for the {tokens} in pads' labels, and pictures for pads whose app has one."""
        text: Dict[str, str] = {}
        images: Dict[str, str] = {}
        for profile in self.store.profiles:
            for btn in profile.get("buttons", []):
                looks = [btn, btn.get("on") or {}, *(btn["action"].get("steps") or [] if btn["action"].get("type") == "cycle" else [])]
                for token in LIVE_TOKEN_RE.findall(" ".join(str(look.get("label") or "") for look in looks)):
                    value = self.integrations.live_text(token)
                    if value is not None:
                        text[token] = value if len(value) <= MAX_LIVE_TEXT else value[:MAX_LIVE_TEXT - 1] + "…"
                picture = None if btn.get("image") else self.integrations.live_picture(btn["action"])
                if picture:
                    try:
                        images[f"{profile['id']}/{btn['id']}"] = self._live_image(picture)
                    except ValueError as exc:
                        log.debug("live picture: %s", exc)
        return {"text": text, "images": images}

    def _live_image(self, data: bytes) -> str:
        image_id = image_name(data)
        if image_id not in self._live_images:
            self._live_images[image_id] = data
            while len(self._live_images) > 8:
                del self._live_images[next(iter(self._live_images))]
        return image_id

    async def push_live(self) -> None:
        live = self.compute_live()
        for client in list(self.clients):
            if client.authenticated and client.live != live:
                client.live = live
                try:
                    await client.send_json({"type": "live", **live})
                except OSError:
                    self.clients.discard(client)

    def is_folder(self, profile_id: str) -> bool:
        return any(p["id"] == profile_id and p.get("folder") for p in self.store.profiles)

    async def send_page(self, client: WsClient) -> None:
        msg: Dict[str, Any] = {"type": "set_profile", "profile_id": client.active_profile_id,
                               "can_go_back": bool(client.nav_stack)}
        await client.send_json(msg)

    def navigate(self, client: WsClient, res: Any) -> Optional[str]:
        """Apply a page/folder result for one phone. Returns an error message, or None."""
        top = [p["id"] for p in self.store.profiles if not p.get("folder")]
        nav, target = res.nav, res.switch_profile_id
        if nav in {"next", "prev"}:
            base = client.nav_stack[0] if client.nav_stack else client.active_profile_id
            i = top.index(base) if base in top else 0
            client.active_profile_id = top[(i + (1 if nav == "next" else -1)) % len(top)]
            client.nav_stack.clear()
        elif nav == "home":
            client.active_profile_id = top[0]
            client.nav_stack.clear()
        elif nav == "back":
            if client.nav_stack:
                client.active_profile_id = client.nav_stack.pop()
            elif self.is_folder(client.active_profile_id):  # e.g. reconnected inside a folder
                client.active_profile_id = top[0]
            else:
                return "Already at the top"
        elif target:
            if not self.has_profile(target):
                return f"Page '{target}' does not exist"
            if nav == "open" or self.is_folder(target):
                if target != client.active_profile_id:
                    client.nav_stack.append(client.active_profile_id)
                    del client.nav_stack[:-16]
            else:
                client.nav_stack.clear()
            client.active_profile_id = target
        else:
            return None
        return None

    async def run_button(self, profile_id: str, btn: Dict[str, Any]) -> ActionResult:
        """Run a pad's action. A cycle pad runs its next step."""
        action = btn["action"]
        if action.get("type") != "cycle":
            return await self._with_picture(profile_id, btn["id"], await self.executor.execute(action))
        key, steps = f"{profile_id}/{btn['id']}", action["steps"]
        step = self.cycle_steps.get(key, 0) % len(steps)
        res = await self.executor.execute(steps[step]["action"])
        if res.ok:  # a failed step is retried on the next press
            self.cycle_steps[key] = (step + 1) % len(steps)
        return await self._with_picture(profile_id, btn["id"], res)

    async def _with_picture(self, profile_id: str, button_id: str, res: ActionResult) -> ActionResult:
        """Put a picture an action made (DummyTuber's avatar) on the pad that ran it."""
        _, btn = self.store.find_button(profile_id, button_id)  # again: the deck may have been saved meanwhile
        if not res.ok or res.image is None or btn is None:
            return res
        try:
            image_id = self.save_image(res.image)
        except ValueError as exc:
            res.ok, res.message = False, str(exc)
            return res
        old = btn.get("image")
        if image_id == old:
            return res
        btn["image"] = image_id
        btn.setdefault("image_mode", "fill")
        self.store.save()
        self._pad_pictures.add(image_id)
        if old in self._pad_pictures and old not in json.dumps(self.store.profiles):
            self._pad_pictures.discard(old)
            (self.images_dir / old).unlink(missing_ok=True)
        await self.broadcast_profiles_updated()
        return res

    async def press_from_app(self, profile_id: str, button_id: str) -> ActionResult:
        """Press a pad for another app (POST /api/press). Page and folder pads move every connected phone."""
        _, btn = self.store.find_button(profile_id, button_id)
        if btn is None:
            return ActionResult(False, "Button not found")
        if runs_dummytuber_rule(btn["action"]):
            return ActionResult(False, "This pad runs a DummyTuber rule, which could press it again without end")
        return await self._press_for_phones(profile_id, btn)

    async def _press_for_phones(self, profile_id: str, btn: Dict[str, Any]) -> ActionResult:
        res = await self.run_button(profile_id, btn)
        if res.ok and (res.switch_profile_id or res.nav):
            for client in list(self.clients):
                if not client.authenticated or client.kind != "phone":
                    continue
                error = self.navigate(client, res)
                if error and res.nav != "back":
                    return ActionResult(False, error)
                await self._send_page_or_drop(client)
        await self.push_button_steps()
        return res

    def _start(self, work: Any) -> None:
        task = asyncio.get_running_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run_target(self, target: Dict[str, Any]) -> ActionResult:
        if "button" not in target:
            return await self._show_page(target["page"])
        _, btn = self.store.find_button(target["page"], target["button"])
        return await self._press_for_phones(target["page"], btn) if btn else ActionResult(False, "its pad is gone")

    # ------------------------------------------------------------ triggers

    def _check_triggers(self) -> None:
        """Run the triggers of apps that just reported a change."""
        apps = {json.dumps(t["when"], sort_keys=True): t["when"] for t in self.config.get("triggers") or [] if t["when"]["op"] not in PRESSED}
        for key, when in apps.items():
            state = self.integrations.button_state(when)
            if state is None:
                continue  # not connected: keep what it was
            before, self._trigger_states[key] = self._trigger_states.get(key), state
            if before is not None and before != state:  # the first report is just how things are
                self._fire(when, "start" if state else "stop")

    def combo_pressed(self, combo: str, app: str = "dummypsc", op: str = "combo") -> None:
        self._fire({"type": app, "op": op, "combo": combo}, "start")

    def knob_turned(self, control: str, percent: int) -> None:
        for trigger in self.config.get("triggers") or []:
            if trigger["when"] == {"type": "midi", "op": "knob", "combo": control} and trigger["start"]:
                app = trigger["start"]["volume"]
                waiting = app in self._volumes
                self._volumes[app] = percent
                if not waiting:
                    self._start(self._set_volume(app))

    async def _set_volume(self, app: str) -> None:
        """A knob turns faster than the sound system reacts, so only set where it is by now."""
        done = None
        action = {"type": "music", "op": "app_set", "app": app} if app else {"type": "music", "op": "volume_set"}
        try:
            while (percent := self._volumes[app]) != done:
                res = await self.integrations.execute({**action, "percent": percent})
                if not res.ok:
                    log.warning("Volume knob: %s", res.message)
                done = percent
        finally:
            del self._volumes[app]

    def _fire(self, when: Dict[str, Any], which: str) -> None:
        for trigger in self.config.get("triggers") or []:
            if trigger["when"] == when and trigger[which]:
                self._start(self._run_trigger(when, trigger[which], which))

    async def _run_trigger(self, when: Dict[str, Any], target: Dict[str, Any], which: str) -> None:
        name = " ".join(when.values())
        now = time.monotonic()
        presses = [t for t in self._trigger_presses.get(name, []) if now - t < TRIGGER_WINDOW_S]
        self._trigger_presses[name] = presses
        if when["op"] not in PRESSED and len(presses) >= TRIGGER_LIMIT:
            log.warning("Trigger %s runs too often: does its pad set it off again? Skipped", name)
            return
        presses.append(now)
        res = await self._run_target(target)
        log.log(logging.INFO if res.ok else logging.WARNING, "Trigger %s (%s): %s", name, which, res.message)

    # ------------------------------------------------------------ games

    def game_changed(self, key: str, started: bool) -> None:
        self._start(self._apply_game_rule(key, started))

    def _game_rule(self, key: str) -> Optional[Dict[str, Any]]:
        """The rule for this game, or else the one for any game."""
        rules = self.config.get("game_rules") or []
        return next((r for r in rules if r["game"] != "*" and any(i.find(r["game"]) == key for i in self.integrations.launchers)), None) or next(
            (r for r in rules if r["game"] == "*"), None)

    async def _apply_game_rule(self, key: str, started: bool) -> None:
        async with self._game_lock:
            rule = self._game_rule(key)
            target = rule and rule["start" if started else "stop"]
            if not target:
                return
            if target.get("back"):
                if not self.integrations.running_game():  # not while another game runs
                    await self._leave_game_page()
                return
            phones = [c for c in self.clients if c.authenticated and c.kind == "phone"]
            before = {c: (c.active_profile_id, list(c.nav_stack)) for c in phones}
            res = await self._run_target(target)
            log.log(logging.INFO if res.ok else logging.WARNING, "Game %s %s: %s", key, "started" if started else "ended", res.message)
            for client in phones:
                page, stack = before[client]
                if not started:
                    client.before_game = None
                elif (client.active_profile_id, client.nav_stack) != (page, stack):
                    if client.before_game:  # a second game: still go back to where the first one started
                        page, stack = client.before_game[:2]
                    client.before_game = (page, stack, self._tab_of(client))

    @staticmethod
    def _tab_of(client: WsClient) -> str:
        return client.nav_stack[0] if client.nav_stack else client.active_profile_id

    async def _show_page(self, page: str) -> ActionResult:
        res = ActionResult(True, f"Switched to page '{page}'", switch_profile_id=page)
        for client in list(self.clients):
            if client.authenticated and client.kind == "phone":
                error = self.navigate(client, res)
                if error:
                    return ActionResult(False, error)
                await self._send_page_or_drop(client)
        return res

    async def _leave_game_page(self) -> None:
        """Back to where each phone was, unless someone has moved to another page since."""
        for client in list(self.clients):
            before, client.before_game = client.before_game, None
            if before and self._tab_of(client) == before[2] and self.has_profile(before[0]):
                client.active_profile_id = before[0]
                client.nav_stack = [p for p in before[1] if self.has_profile(p)]
                await self._send_page_or_drop(client)

    async def _send_page_or_drop(self, client: WsClient) -> None:
        try:
            await self.send_page(client)
        except OSError:
            self.clients.discard(client)

    async def push_button_states(self) -> None:
        states = self.compute_button_states()
        for client in list(self.clients):
            if not client.authenticated:
                continue
            diff: Dict[str, Optional[bool]] = {k: v for k, v in states.items() if client.button_states.get(k) != v}
            diff.update({k: None for k in client.button_states if k not in states})
            if not diff:
                continue
            client.button_states = dict(states)
            try:
                await client.send_json({"type": "button_states", "states": diff})
            except OSError:
                self.clients.discard(client)

    async def broadcast_profiles_updated(self) -> None:
        for client in list(self.clients):
            if not client.authenticated:
                continue
            if not self.has_profile(client.active_profile_id):
                client.active_profile_id = self.store.first_profile_id()
                client.nav_stack.clear()
            client.nav_stack = [pid for pid in client.nav_stack if self.has_profile(pid)]
            try:
                await client.send_json(
                    {
                        "type": "profiles_updated",
                        "profiles": self.store.profiles,
                        "active_profile_id": client.active_profile_id,
                    }
                )
            except OSError:
                self.clients.discard(client)

    # ------------------------------------------------------------ request checks

    def host_allowed(self, headers: Dict[str, str]) -> bool:
        """Reject DNS-rebinding: the Host must be an IP literal or a known name of this PC."""
        raw = headers.get("host", "")
        if not raw:
            return False
        host = _host_only(raw)
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return host in self.allowed_hostnames

    @staticmethod
    def origin_allowed(headers: Dict[str, str]) -> bool:
        """Reject cross-site browser requests. Native clients (Android) send no Origin."""
        origin = headers.get("origin")
        if origin is None:
            return True
        host = headers.get("host", "").strip().lower()
        return origin.strip().lower() in {f"http://{host}", f"https://{host}"}

    def pin_matches(self, supplied: str) -> bool:
        return bool(supplied) and secrets.compare_digest(supplied.encode(), self.pin.encode())

    def cast_key_matches(self, supplied: str) -> bool:
        key = str(self.config.get("cast_key", ""))
        return bool(supplied) and bool(key) and secrets.compare_digest(supplied.encode(), key.encode())

    def cast_deck_url(self, device_name: str, host: str = "") -> str:
        """Browser-deck link for a cast display. The key rides in the #fragment, so it is never sent in HTTP requests."""
        from urllib.parse import quote

        host = host.strip() or get_lan_ips()[0]
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        frag = f"cast={quote(str(self.config.get('cast_key', '')))}&name={quote(device_name)}"
        return f"http://{host}:{self.port}/deck#{frag}"

    def pair_links(self) -> List[Dict[str, str]]:
        """What the pairing QR codes say, one for each address of this PC. The PIN is in the #fragment, which browsers don't send."""
        return [{"ip": ip, "url": f"http://{ip}:{self.port}/pair#pin={self.pin}"} for ip in get_lan_ips()]

    @staticmethod
    def supplied_pin(headers: Dict[str, str]) -> str:
        pin = (headers.get("x-dummydeck-pin") or headers.get("x-opendeck-pin") or "").strip()
        if not pin:
            auth = headers.get("authorization", "").strip()
            if auth.lower().startswith("bearer "):
                pin = auth[7:].strip()
        return pin

    async def handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername")
        remote = f"{peer[0]}:{peer[1]}" if peer else "unknown"
        remote_ip = peer[0] if peer else ""

        try:
            header_bytes = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            writer.close()
            return

        header_text = header_bytes.decode("latin-1", errors="replace")
        lines = header_text.split("\r\n")
        if not lines or len(lines[0].split(" ")) < 2:
            writer.close()
            return

        request_line = lines[0].split(" ")
        method = request_line[0].upper()
        full_path = request_line[1]
        path = full_path.split("?", 1)[0]

        headers: Dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if not self.host_allowed(headers):
            log.warning("Rejected request from %s with Host %r", remote, headers.get("host"))
            await self._send_http_json(writer, 421, {"error": "Unrecognised Host header"}, close=True)
            return
        if not self.origin_allowed(headers):
            log.warning("Rejected cross-origin request from %s (Origin %r)", remote, headers.get("origin"))
            await self._send_http_json(writer, 403, {"error": "Cross-origin request refused"}, close=True)
            return

        if headers.get("upgrade", "").lower() == "websocket" and path == "/ws":
            await self._handle_websocket(reader, writer, headers, remote, remote_ip)
            return

        body = b""
        try:
            content_len = int(headers.get("content-length", "0") or "0")
            if content_len < 0:
                raise ValueError
        except ValueError:
            await self._send_http_json(writer, 400, {"error": "Bad Content-Length"}, close=True)
            return
        if content_len > 0:
            restoring = path == "/api/backup" and self.pin_matches(self.supplied_pin(headers))
            if content_len > (backup.MAX_BYTES if restoring else 2 * 1024 * 1024):
                await self._send_http_json(writer, 413, {"error": "Payload too large"}, close=True)
                return
            try:
                body = await asyncio.wait_for(reader.readexactly(content_len), timeout=60 if restoring else 10)
            except (asyncio.TimeoutError, asyncio.IncompleteReadError):
                writer.close()
                return

        await self._handle_http(writer, method, path, headers, body, remote_ip)

    async def _handle_websocket(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: Dict[str, str],
        remote: str,
        remote_ip: str,
    ) -> None:
        ws_key = headers.get("sec-websocket-key", "")
        if not ws_key:
            writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await writer.drain()
            writer.close()
            return

        accept = ws_accept_key(ws_key)
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        )
        writer.write(handshake.encode("ascii"))
        await writer.drain()

        client = WsClient(
            writer=writer,
            remote=remote,
            remote_ip=remote_ip,
            active_profile_id=self.store.first_profile_id(),
        )
        self.clients.add(client)
        log.info("WebSocket connected: %s", remote)

        frag_chunks: List[bytes] = []
        try:
            while True:
                if client.authenticated:
                    opcode, payload, fin = await ws_read_frame(reader, CLIENT_FRAME_LIMIT)
                else:
                    remaining = AUTH_TIMEOUT_S - (time.time() - client.connected_at)
                    try:
                        opcode, payload, fin = await asyncio.wait_for(
                            ws_read_frame(reader, CLIENT_FRAME_LIMIT), timeout=max(0.1, remaining)
                        )
                    except asyncio.TimeoutError:
                        await client.close(4001, "Authentication timeout")
                        break
                if opcode == OP_CLOSE:
                    await client.close(1000)
                    break
                if opcode == OP_PING:
                    writer.write(ws_encode_frame(payload, OP_PONG))
                    await writer.drain()
                    continue
                if opcode == OP_PONG:
                    continue
                if opcode == OP_TEXT or opcode == OP_CONT:
                    frag_chunks.append(payload)
                    if not fin:
                        continue
                    full_msg = b"".join(frag_chunks).decode("utf-8", errors="replace")
                    frag_chunks.clear()
                    try:
                        data = json.loads(full_msg)
                    except json.JSONDecodeError:
                        await client.send_json({"type": "error", "message": "Invalid JSON"})
                        continue
                    keep_open = await self._handle_ws_message(client, data)
                    if not keep_open:
                        break
        except (asyncio.IncompleteReadError, OSError, ValueError) as exc:
            log.debug("WebSocket %s disconnected: %s", remote, exc)
        finally:
            self.clients.discard(client)
            try:
                writer.close()
            except OSError:
                pass
            if client.authenticated and client.kind == "phone":
                await self.push_studio({"type": "clients", "clients": self.phones()})
            log.info("WebSocket closed: %s (%s)", remote, client.device_name)

    async def _handle_ws_message(self, client: WsClient, msg: Dict[str, Any]) -> bool:
        mtype = msg.get("type")

        if mtype == "ping":
            await client.send_json({"type": "pong", "ts": msg.get("ts", int(time.time() * 1000))})
            return True

        if mtype == "auth":
            wait = self.limiter.retry_after(client.remote_ip)
            if wait > 0:
                await client.send_json(
                    {
                        "type": "auth_error",
                        "code": "rate_limited",
                        "retry_after": int(wait) + 1,
                        "message": f"Too many wrong PINs. Try again in {int(wait) + 1}s.",
                    }
                )
                await client.close(4029, "Rate limited")
                return False
            cast_key = str(msg.get("cast_key", "")).strip()
            if cast_key:
                # Cast displays get the deck only: never Config Studio's live channel.
                ok = msg.get("client") != "studio" and self.cast_key_matches(cast_key)
            else:
                ok = self.pin_matches(str(msg.get("pin", "")).strip())
            if not ok:
                self.limiter.failure(client.remote_ip)
                await client.send_json(
                    {
                        "type": "auth_error",
                        "code": "invalid_pin",
                        "message": "This cast link is out of date. Cast again from DummyDeck." if cast_key else "Invalid pairing PIN",
                    }
                )
                await client.close(4001, "Invalid PIN")
                return False

            self.limiter.success(client.remote_ip)
            client.authenticated = True
            client.device_name = str(msg.get("device_name", "Android Device"))[:64]
            client.kind = "studio" if msg.get("client") == "studio" else "phone"
            requested = str(msg.get("active_profile_id", ""))
            if self.has_profile(requested):
                client.active_profile_id = requested
            log.info("Authenticated client %s (%s)", client.device_name, client.remote)
            await client.send_json(
                {
                    "type": "auth_ok",
                    "server_name": self.server_name,
                    "server_version": SERVER_VERSION,
                    "profiles": self.store.profiles,
                    "active_profile_id": client.active_profile_id,
                }
            )
            client.button_states = self.compute_button_states()
            if client.button_states:
                await client.send_json({"type": "button_states", "states": client.button_states})
            client.button_steps = self.compute_button_steps()
            if client.button_steps:
                await client.send_json({"type": "button_steps", "steps": client.button_steps})
            client.live = self.compute_live()
            if client.live["text"] or client.live["images"]:
                await client.send_json({"type": "live", **client.live})
            if client.kind == "studio":
                await client.send_json({"type": "clients", "clients": self.phones()})
                await client.send_json({"type": "integrations", "integrations": self.integrations.describe()})
            else:
                await self.push_studio({"type": "clients", "clients": self.phones()})
            return True

        if not client.authenticated:
            await client.send_json({"type": "auth_error", "message": "Authenticate first"})
            await client.close(4001, "Unauthenticated")
            return False

        if mtype == "press":
            profile_id = str(msg.get("profile_id", client.active_profile_id))
            button_id = str(msg.get("button_id", ""))
            _, btn = self.store.find_button(profile_id, button_id)
            if btn is None:
                await client.send_json(
                    {
                        "type": "action_result",
                        "button_id": button_id,
                        "ok": False,
                        "message": "Button not found",
                    }
                )
                return True

            log.info("[%s] Press %s/%s (%s)", client.device_name, profile_id, button_id, btn["label"])
            res = await self.run_button(profile_id, btn)
            if res.ok and (res.switch_profile_id or res.nav):
                before = (client.active_profile_id, len(client.nav_stack))
                error = self.navigate(client, res)
                if error:
                    res.ok, res.message = (res.nav == "back"), error
                if (client.active_profile_id, len(client.nav_stack)) != before:
                    await self.send_page(client)
            await client.send_json(
                {
                    "type": "action_result",
                    "button_id": button_id,
                    "ok": res.ok,
                    "message": res.message,
                }
            )
            await self.push_button_steps()
            return True

        if mtype == "set_profile":  # the phone picked a page tab: start a fresh trail
            target = str(msg.get("profile_id", ""))
            if self.has_profile(target):
                client.active_profile_id = target
                client.nav_stack.clear()
            return True

        if mtype == "back":  # the phone's Back button inside a folder
            if self.navigate(client, ActionResult(True, "", nav="back")) is None:
                await self.send_page(client)
            return True

        await client.send_json({"type": "error", "message": f"Unknown message type: {mtype!r}"})
        return True

    async def _authorize_http(
        self, writer: asyncio.StreamWriter, headers: Dict[str, str], remote_ip: str
    ) -> bool:
        """Every API call needs the PIN (X-DummyDeck-Pin or Authorization: Bearer).

        Requiring a custom header also means browsers must send a CORS preflight,
        which this server never approves, so other websites cannot call the API.
        """
        wait = self.limiter.retry_after(remote_ip)
        if wait > 0:
            await self._send_http_json(
                writer, 429, {"error": f"Too many wrong PINs. Try again in {int(wait) + 1}s."}
            )
            return False
        supplied = self.supplied_pin(headers)
        if self.pin_matches(supplied):
            self.limiter.success(remote_ip)
            return True
        if supplied:
            self.limiter.failure(remote_ip)
        await self._send_http_json(writer, 401, {"error": "PIN required"})
        return False

    @staticmethod
    def _is_json(headers: Dict[str, str]) -> bool:
        return headers.get("content-type", "").split(";")[0].strip().lower() == "application/json"

    async def _handle_http(
        self,
        writer: asyncio.StreamWriter,
        method: str,
        path: str,
        headers: Dict[str, str],
        body: bytes,
        remote_ip: str,
    ) -> None:
        try:
            if path == "/api/info" and method == "GET":
                # Public, read-only. The PIN is only revealed to a browser on this PC
                # (Host/Origin checks above stop other sites and DNS rebinding).
                is_local = remote_ip in LOCAL_IPS
                authed = is_local or self.pin_matches(self.supplied_pin(headers))
                payload: Dict[str, Any] = {
                    "server_name": self.server_name,
                    "server_version": SERVER_VERSION,
                    "port": self.port,
                    "lan_ips": get_lan_ips(),
                    "is_local": is_local,
                }
                if authed:
                    payload["connected_clients"] = self.phones()
                if is_local:
                    payload["pin"] = self.pin
                await self._send_http_json(writer, 200, payload)
                return

            if path.startswith("/api/") and not await self._authorize_http(writer, headers, remote_ip):
                return

            if method in {"PUT", "POST"} and path.startswith("/api/") and not self._is_json(headers):
                await self._send_http_json(writer, 415, {"error": "Content-Type must be application/json"})
                return

            if path == "/api/profiles" and method == "GET":
                await self._send_http_json(writer, 200, {"profiles": self.store.profiles})
                return

            if path == "/api/profiles" and method == "PUT":
                try:
                    data = json.loads(body.decode("utf-8"))
                    profiles = data.get("profiles", data) if isinstance(data, dict) else data
                    self.store.replace_all(profiles)
                    await self.broadcast_profiles_updated()
                    await self.push_button_states()
                    await self.push_button_steps()
                    await self.push_live()
                    await self._send_http_json(writer, 200, {"ok": True, "profiles": self.store.profiles})
                except (ValueError, TypeError, UnicodeDecodeError) as exc:
                    await self._send_http_json(writer, 400, {"error": str(exc)})
                return

            if path == "/api/pair" and method == "GET":
                codes = [{**link, "svg": qr.svg(link["url"])} for link in self.pair_links()]
                await self._send_http_json(writer, 200, {"codes": codes})
                return

            if path == "/api/backup" and method == "GET":
                await self._send_http_json(writer, 200, backup.export(self))
                return

            if path == "/api/backup" and method == "POST":
                try:
                    await backup.restore(self, json.loads(body.decode("utf-8")))
                except (ValueError, TypeError, KeyError, AttributeError, UnicodeDecodeError) as exc:
                    await self._send_http_json(writer, 400, {"error": str(exc) or "That backup is damaged"})
                    return
                self._trigger_states.clear()
                await self.broadcast_profiles_updated()
                await self.push_button_states()
                await self.push_button_steps()
                await self.push_live()
                await self._send_http_json(writer, 200, {"ok": True})
                return

            if path == "/api/test" and method == "POST":
                try:
                    data = json.loads(body.decode("utf-8"))
                    action = self.store._validate_action(data.get("action", {}))
                    res = await self.executor.execute(action)
                    if res.switch_profile_id and not self.has_profile(res.switch_profile_id):
                        res.ok, res.message = False, f"Page '{res.switch_profile_id}' does not exist"
                    elif res.nav and not res.switch_profile_id:
                        res.message += " (switches the phone that presses it)"
                    reply: Dict[str, Any] = {"ok": res.ok, "message": res.message}
                    if res.ok and res.image is not None:
                        reply["image"] = self.save_image(res.image)  # Config Studio puts it on the pad being edited
                    await self._send_http_json(writer, 200, reply)
                except (ValueError, TypeError, AttributeError, UnicodeDecodeError) as exc:
                    await self._send_http_json(writer, 400, {"error": str(exc)})
                return

            if path == "/api/press" and method == "POST":
                try:
                    data = json.loads(body.decode("utf-8"))
                    profile_id, button_id = str(data["profile_id"]), str(data["button_id"])
                except (ValueError, TypeError, KeyError, UnicodeDecodeError):
                    await self._send_http_json(writer, 400, {"error": "Send profile_id and button_id"})
                    return
                log.info("[%s] Press %s/%s", remote_ip, profile_id, button_id)
                res = await self.press_from_app(profile_id, button_id)
                await self._send_http_json(writer, 200, {"ok": res.ok, "message": res.message})
                return

            if path == "/api/game-rules" and method in {"GET", "PUT"}:
                if method == "PUT":
                    try:
                        self.config["game_rules"] = clean_game_rules(json.loads(body.decode("utf-8"))["rules"])
                    except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
                        await self._send_http_json(writer, 400, {"error": str(exc)})
                        return
                    self.save_config(self.config)
                await self._send_http_json(writer, 200, {"rules": self.config.get("game_rules") or []})
                return

            if path == "/api/triggers" and method in {"GET", "PUT"}:
                if method == "PUT":
                    try:
                        self.config["triggers"] = clean_triggers(json.loads(body.decode("utf-8"))["triggers"])
                    except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
                        await self._send_http_json(writer, 400, {"error": str(exc)})
                        return
                    self.save_config(self.config)
                    self._trigger_states.clear()
                    self._check_triggers()  # learn how things are now, without pressing anything
                await self._send_http_json(writer, 200, {"triggers": self.config.get("triggers") or []})
                return

            if path.startswith("/api/integrations"):
                await self._handle_integrations_api(writer, method, path, body)
                return

            if path == "/api/images" and method == "POST":
                try:
                    data = json.loads(body.decode("utf-8"))
                    image_id = self.save_image(base64.b64decode(str(data.get("data", "")), validate=True))
                    await self._send_http_json(writer, 200, {"ok": True, "id": image_id})
                except (ValueError, TypeError, UnicodeDecodeError, base64.binascii.Error) as exc:
                    await self._send_http_json(writer, 400, {"error": str(exc) or "Bad image"})
                return

            if path == "/api/button-states" and method == "GET":
                await self._send_http_json(writer, 200, {"states": self.compute_button_states()})
                return

            if path.startswith("/api/"):
                await self._send_http_json(writer, 404, {"error": "Unknown API endpoint"})
                return

            if method == "GET" and path.startswith("/images/"):
                # Content-addressed ids are unguessable, so pads' images load without the PIN
                # (Host/Origin checks above still apply).
                image_id = path[len("/images/"):]
                target = self.images_dir / image_id
                if image_id in self._live_images:
                    await self._send_http_bytes(writer, 200, self._live_images[image_id], IMAGE_TYPES[image_id.rsplit(".", 1)[1]],
                                                cache="public, max-age=31536000, immutable")
                    return
                if not IMAGE_ID_RE.match(image_id) or not target.is_file():
                    await self._send_http_json(writer, 404, {"error": "No such image"})
                    return
                await self._send_http_bytes(writer, 200, target.read_bytes(), IMAGE_TYPES[image_id.rsplit(".", 1)[1]],
                                            cache="public, max-age=31536000, immutable")
                return

            if method == "GET":
                rel = {"/": "index.html", "/deck": "deck.html", "/pair": "pair.html"}.get(path, path.lstrip("/"))
                target = (self.static_dir / rel).resolve()
                if not target.is_relative_to(self.static_dir.resolve()) or not target.is_file():
                    await self._send_http_json(writer, 404, {"error": "Not found"})
                    return
                ctype, _ = mimetypes.guess_type(str(target))
                await self._send_http_bytes(
                    writer,
                    200,
                    target.read_bytes(),
                    ctype or "application/octet-stream",
                )
                return

            await self._send_http_json(writer, 405, {"error": "Method not allowed"})
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except OSError:
                pass

    def save_image(self, data: bytes) -> str:
        """Store an uploaded pad image (content-addressed) and return its id."""
        image_id = image_name(data)
        target = self.images_dir / image_id
        if not target.exists():
            self.images_dir.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, target)
        return image_id

    async def _handle_integrations_api(
        self, writer: asyncio.StreamWriter, method: str, path: str, body: bytes
    ) -> None:
        parts = [p for p in path.split("/") if p][2:]  # after "api", "integrations"
        mgr = self.integrations
        if not parts:
            if method == "GET":
                await self._send_http_json(writer, 200, {"integrations": mgr.describe()})
            else:
                await self._send_http_json(writer, 405, {"error": "Method not allowed"})
            return
        name, sub = parts[0], (parts[1] if len(parts) > 1 else "")
        inst = mgr.instances.get(name)
        if inst is None:
            await self._send_http_json(writer, 404, {"error": f"Unknown integration {name!r}"})
            return
        try:
            if sub == "" and method == "GET":
                await self._send_http_json(writer, 200, inst.describe())
            elif sub == "" and method == "PUT":
                data = json.loads(body.decode("utf-8") or "{}")
                enabled = data.get("enabled")
                inst = await mgr.update(name, None if enabled is None else bool(enabled), data.get("settings") or {})
                await self._send_http_json(writer, 200, inst.describe())
            elif sub == "options" and method == "GET":
                opts = await asyncio.wait_for(inst.options(), 8)
                await self._send_http_json(writer, 200, {"options": opts})
            elif sub == "login" and method == "POST":
                result = await inst.login()
                await self._send_http_json(writer, 200, {"ok": True, **result, "integration": inst.describe()})
            elif sub == "logout" and method == "POST":
                await inst.logout()
                await self._send_http_json(writer, 200, {"ok": True, "integration": inst.describe()})
            else:
                await self._send_http_json(writer, 404, {"error": "Unknown integration endpoint"})
        except (ValueError, TypeError, UnicodeDecodeError) as exc:
            await self._send_http_json(writer, 400, {"error": str(exc)})
        except asyncio.TimeoutError:
            await self._send_http_json(writer, 504, {"error": f"{inst.title} did not answer in time"})
        except Exception as exc:  # IntegrationError and connection problems
            await self._send_http_json(writer, 502, {"error": str(exc) or exc.__class__.__name__})

    async def _send_http_json(
        self, writer: asyncio.StreamWriter, status: int, obj: Dict[str, Any], close: bool = False
    ) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        await self._send_http_bytes(writer, status, raw, "application/json; charset=utf-8")
        if close:
            try:
                writer.close()
            except OSError:
                pass

    async def _send_http_bytes(
        self, writer: asyncio.StreamWriter, status: int, body: bytes, content_type: str, cache: str = "no-store"
    ) -> None:
        reason = {
            200: "OK",
            400: "Bad Request",
            401: "Unauthorized",
            404: "Not Found",
            405: "Method Not Allowed",
            403: "Forbidden",
            413: "Payload Too Large",
            415: "Unsupported Media Type",
            421: "Misdirected Request",
            429: "Too Many Requests",
            502: "Bad Gateway",
            504: "Gateway Timeout",
        }.get(status, "Error")
        header = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Cache-Control: {cache}\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            "X-Frame-Options: DENY\r\n"
            "Content-Security-Policy: frame-ancestors 'none'\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(header + body)
        await writer.drain()


async def run_server(args: argparse.Namespace) -> None:
    base_dir = Path(__file__).resolve().parent
    static_dir = base_dir / "static"
    data_dir = Path(args.data_dir).expanduser() if args.data_dir else None
    if data_dir is not None:
        # Packaged installs (the AppImage) keep settings outside the read-only app folder.
        data_dir.mkdir(parents=True, exist_ok=True)
        default_dir = data_dir
    else:
        default_dir = base_dir
    config_path = Path(args.config) if args.config else default_dir / "config.json"
    profiles_path = Path(args.profiles) if args.profiles else default_dir / "profiles.json"
    if not args.images and data_dir is not None:
        args.images = str(data_dir / "images")
    if not profiles_path.exists() and (base_dir / "profiles.json").exists() and profiles_path != base_dir / "profiles.json":
        # First start with a fresh data folder: begin from the sample deck.
        profiles_path.parent.mkdir(parents=True, exist_ok=True)
        profiles_path.write_bytes((base_dir / "profiles.json").read_bytes())

    config = load_or_create_config(config_path, reset_pin=args.reset_pin)
    store = ProfileStore(profiles_path)

    def save_config(cfg: Dict[str, Any]) -> None:
        write_private(config_path, cfg)

    app = DummyDeckServer(
        host=args.host,
        port=args.port,
        config=config,
        store=store,
        static_dir=static_dir,
        images_dir=Path(args.images) if args.images else None,
        allowed_hosts=args.allowed_host,
        save_config=save_config,
    )

    server = await asyncio.start_server(app.handle_connection, host=args.host, port=args.port)
    discovery = await start_discovery_responder(
        server_name=app.server_name,
        ws_port=args.port,
        discovery_port=args.discovery_port,
    )

    lan_ips = get_lan_ips()
    print("\n" + "=" * 54)
    print(f"  DummyDeck Server — {app.server_name}")
    print("=" * 54)
    print(f"  Config Studio : http://localhost:{args.port}")
    print(f"  Browser deck  : http://localhost:{args.port}/deck  (no phone needed)")
    for ip in lan_ips:
        print(f"  Phones        : {ip}:{args.port}")
    print(f"  Pairing PIN   : {app.pin}")
    print("=" * 54 + "\n")

    await app.integrations.start_all()
    enabled = [i.title for i in app.integrations.instances.values() if i.enabled]
    if enabled:
        print("  Integrations  : " + ", ".join(enabled) + "\n")
    try:
        async with server:
            await server.serve_forever()
    finally:
        await app.integrations.stop_all()
        if discovery is not None:
            discovery.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DummyDeck open-source Stream Deck server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8790, help="HTTP & WebSocket port (default: 8790)")
    parser.add_argument(
        "--discovery-port",
        type=int,
        default=DISCOVERY_PORT,
        help=f"UDP discovery port (default: {DISCOVERY_PORT})",
    )
    parser.add_argument(
        "--data-dir",
        default=os.environ.get("DUMMYDECK_DATA") or None,
        help="Folder for config.json, profiles.json and images (default: next to this script; env DUMMYDECK_DATA)",
    )
    parser.add_argument("--config", default=None, help="Path to config.json")
    parser.add_argument("--profiles", default=None, help="Path to profiles.json")
    parser.add_argument("--images", default=None, help="Folder for pad images (default: desktop/images)")
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        metavar="NAME",
        help="Extra hostname the Config Studio may be opened under (repeatable)",
    )
    parser.add_argument("--reset-pin", action="store_true", help="Regenerate pairing PIN on start")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    return parser.parse_args()


if __name__ == "__main__":
    cli_args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if cli_args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        asyncio.run(run_server(cli_args))
    except KeyboardInterrupt:
        print("\nDummyDeck server stopped.")
