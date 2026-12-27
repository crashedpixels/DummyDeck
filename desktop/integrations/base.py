"""Shared plumbing for DummyDeck app integrations."""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, AsyncIterator, Dict, List, Optional

from actions import USER_AGENT, ActionResult

if TYPE_CHECKING:  # pragma: no cover
    from . import IntegrationManager

SECRET_MASK = "••••••••"
EVENTS_QUIET_SECONDS = 20.0


@dataclass
class Field:
    """A setting shown in Config Studio's Integrations panel."""

    key: str
    label: str
    default: Any = ""
    kind: str = "text"  # text | number | password | checkbox
    help: str = ""

    @property
    def secret(self) -> bool:
        return self.kind == "password"


@dataclass
class Param:
    """A parameter of an action, e.g. which OBS scene."""

    key: str
    label: str
    options: str = ""  # key into options() for a dropdown; "" means free text
    choices: List[str] = field(default_factory=list)  # fixed choices
    kind: str = "text"  # text | number
    default: Any = ""
    optional: bool = False


@dataclass
class Op:
    label: str
    params: List[Param] = field(default_factory=list)
    stateful: bool = False  # the button can show on/off


MODE_PARAM = Param("mode", "Mode", choices=["toggle", "on", "off"], default="toggle")


class IntegrationError(Exception):
    pass


class EventsRefused(Exception):
    """The app answered, but not with events."""

    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status


class Integration:
    """One external app. Subclasses implement session(), execute_op() and friends.

    run() keeps a session alive: it calls session() (connect, then serve until
    the link drops) and retries with backoff. State that buttons can display is
    kept in self.state; call self.changed() after updating it.
    """

    name = ""
    title = ""
    description = ""
    fields: List[Field] = []
    ops: Dict[str, Op] = {}
    live: Dict[str, str] = {}  # live text for labels: "{battery}" -> what it shows
    triggers: Dict[str, str] = {}  # stateful ops without choices that can press pads: op -> "Muted in Discord"
    on_by_default = False
    required: List[str] = []  # settings that must be set before connecting
    retry_min = 2.0
    retry_max = 30.0

    def __init__(self, manager: "IntegrationManager", settings: Dict[str, Any]) -> None:
        self.manager = manager
        self.settings: Dict[str, Any] = {f.key: f.default for f in self.fields}
        self.settings.update(settings or {})
        self.enabled = bool(self.settings.pop("enabled", self.on_by_default))
        self.status = "disabled"
        self.status_message = ""
        self.state: Dict[str, Any] = {}
        self.log = logging.getLogger(f"dummydeck.{self.name}")
        self._task: Optional[asyncio.Task] = None
        self._ids = itertools.count(1)

    # ------------------------------------------------------------------ lifecycle

    def missing_settings(self) -> List[str]:
        return [k for k in self.required if not str(self.settings.get(k, "")).strip()]

    def start(self) -> None:
        if (self._task is None or self._task.done()) and self.enabled:
            self._task = asyncio.get_running_loop().create_task(self.run(), name=f"integration-{self.name}")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        await self.cleanup()
        self.state = {}
        self.set_status("disabled" if not self.enabled else "stopped")

    async def cleanup(self) -> None:
        """Close sockets etc. Called when stopping and after each session."""

    async def run(self) -> None:
        delay = self.retry_min
        while True:
            missing = self.missing_settings()
            if missing:
                self.set_status("needs setup", "Missing: " + ", ".join(missing))
                return
            self.set_status("connecting")
            started = asyncio.get_running_loop().time()
            try:
                await self.session()
                self.set_status("disconnected", "Connection closed")
            except asyncio.CancelledError:
                raise
            except IntegrationError as exc:
                self.set_status("error", str(exc))
            except Exception as exc:  # network errors, refused connections, protocol errors
                self.set_status("disconnected", self._describe(exc))
                self.log.debug("session ended", exc_info=True)
            finally:
                await self.cleanup()
                if self.state:
                    self.state = {}
                    self.changed()
            if asyncio.get_running_loop().time() - started > 60:
                delay = self.retry_min
            await asyncio.sleep(delay)
            delay = min(self.retry_max, delay * 2)

    async def session(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    @staticmethod
    def _describe(exc: BaseException) -> str:
        if isinstance(exc, ConnectionRefusedError):
            return "Not running (connection refused)"
        if isinstance(exc, asyncio.TimeoutError):
            return "Timed out"
        return str(exc) or exc.__class__.__name__

    def set_status(self, status: str, message: str = "") -> None:
        if (status, message) != (self.status, self.status_message):
            self.status, self.status_message = status, message
            if status in {"error", "disconnected", "needs setup"} and message:
                self.log.info("%s: %s", status, message)
            self.manager.status_changed(self)

    def changed(self) -> None:
        self.manager.state_changed(self)

    def save_settings(self, **updates: Any) -> None:
        """Persist values the integration learned itself (e.g. tokens)."""
        self.settings.update(updates)
        self.manager.save()

    @property
    def connected(self) -> bool:
        return self.status == "connected"

    def next_id(self) -> str:
        return f"dd{next(self._ids)}"

    # ------------------------------------------------------------------ actions

    async def execute(self, action: Dict[str, Any]) -> ActionResult:
        op = str(action.get("op", ""))
        if op not in self.ops:
            return ActionResult(False, f"{self.title}: unknown action '{op}'")
        if not self.enabled:
            return ActionResult(False, f"{self.title} is turned off in DummyDeck's Integrations")
        if not self.connected:
            detail = f" ({self.status_message})" if self.status_message else ""
            return ActionResult(False, f"{self.title} is not connected{detail}")
        for p in self.ops[op].params:
            if not p.optional and str(action.get(p.key, p.default)).strip() == "":
                return ActionResult(False, f"{self.title}: '{p.label}' is not set")
        try:
            return await self.execute_op(op, action)
        except (IntegrationError, ValueError) as exc:
            return ActionResult(False, f"{self.title}: {exc}")
        except asyncio.TimeoutError:
            return ActionResult(False, f"{self.title} did not answer in time")
        except Exception as exc:
            self.log.exception("action %s failed", op)
            return ActionResult(False, f"{self.title}: {self._describe(exc)}")

    async def execute_op(self, op: str, action: Dict[str, Any]) -> ActionResult:  # pragma: no cover
        raise NotImplementedError

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        """Whether a stateful button is 'on'. None when unknown (not connected)."""
        return None

    def live_value(self, token: str) -> Optional[str]:
        """The text for one of self.live's tokens. None when there's nothing to show."""
        return None

    def live_picture(self, action: Dict[str, Any]) -> Optional[bytes]:
        """An image for a pad with this action, used while the pad has none of its own."""
        return None

    async def options(self) -> Dict[str, List[str]]:
        """Dropdown choices for Config Studio, e.g. {'scenes': [...]}."""
        return {}

    async def login(self) -> Dict[str, Any]:
        raise IntegrationError("This integration has no sign-in step")

    async def logout(self) -> None:
        raise IntegrationError("This integration has no sign-in step")

    # ------------------------------------------------------------------ description

    def describe(self) -> Dict[str, Any]:
        settings = {}
        for f in self.fields:
            value = self.settings.get(f.key, f.default)
            settings[f.key] = (SECRET_MASK if value else "") if f.secret else value
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "enabled": self.enabled,
            "status": self.status,
            "status_message": self.status_message,
            "settings": settings,
            "fields": [vars(f) | {"secret": f.secret} for f in self.fields],
            "ops": {
                k: {"label": o.label, "stateful": o.stateful, "params": [vars(p) for p in o.params]}
                for k, o in self.ops.items()
            },
            "live": self.live,
            "triggers": self.triggers,
            "has_login": type(self).login is not Integration.login,
            "extra": self.describe_extra(),
        }

    def describe_extra(self) -> Dict[str, Any]:
        return {}


def mode_target(mode: str, current: Optional[bool]) -> bool:
    """Resolve toggle/on/off against the current state."""
    mode = (mode or "toggle").lower()
    if mode == "on":
        return True
    if mode == "off":
        return False
    return not bool(current)


class WsRequester:
    """Correlates request ids with responses on a WebSocket read loop."""

    def __init__(self) -> None:
        self.pending: Dict[str, asyncio.Future] = {}

    def expect(self, request_id: str) -> asyncio.Future:
        fut = asyncio.get_running_loop().create_future()
        self.pending[request_id] = fut
        return fut

    def resolve(self, request_id: Any, value: Any) -> bool:
        fut = self.pending.pop(str(request_id), None)
        if fut is not None and not fut.done():
            fut.set_result(value)
            return True
        return False

    def fail_all(self, exc: Exception) -> None:
        for fut in self.pending.values():
            if not fut.done():
                fut.set_exception(exc)
        self.pending.clear()


async def events(host: str, port: int, path: str = "/api/events", headers: Optional[Dict[str, str]] = None) -> AsyncIterator[Dict[str, Any]]:
    """What DummyController and DummyTuber say when something changes (server-sent events), so nothing has to ask.

    Not http_json: its thread couldn't be interrupted, and would hold up DummyDeck closing.
    """
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 5)
    try:
        lines = "".join(f"{k}: {v}\r\n" for k, v in {"Host": host, "Accept": "text/event-stream", **(headers or {})}.items())
        writer.write(f"GET {path} HTTP/1.0\r\n{lines}\r\n".encode())
        head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), EVENTS_QUIET_SECONDS)).split(b"\r\n", 1)[0]
        status = int(head.split()[1])
        if status != 200:
            raise EventsRefused(status)
        while line := await asyncio.wait_for(reader.readline(), EVENTS_QUIET_SECONDS):  # it says something every 5 seconds
            if line.startswith(b"data: "):
                yield json.loads(line[6:])
        raise ConnectionError("it closed the connection")
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, IndexError, ValueError) as exc:
        raise ConnectionError("it sent an answer that makes no sense") from exc
    finally:
        writer.close()


def http_json(
    method: str,
    url: str,
    body: Any = None,
    headers: Optional[Dict[str, str]] = None,
    form: Optional[Dict[str, str]] = None,
    timeout: float = 8.0,
) -> tuple:
    """Blocking HTTP helper (run it with asyncio.to_thread). Returns (status, parsed JSON or text)."""
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    hdrs.update(headers or {})
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    text = raw.decode("utf-8", errors="replace")
    try:
        return status, json.loads(text) if text else None
    except ValueError:
        return status, text
