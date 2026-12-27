"""Google Cast, as far as showing a web page needs it: find displays (mDNS), and talk to one (TLS, port 8009).

Every message is a small protobuf with JSON in it. Only its few text fields matter here, so they're read and
written by hand, which keeps DummyDeck free of packages to install.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import socket
import ssl
import struct
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional, Tuple

DASHCAST = "84912283"  # a public Cast app that opens a web page
CONNECTION = "urn:x-cast:com.google.cast.tp.connection"
HEARTBEAT = "urn:x-cast:com.google.cast.tp.heartbeat"
RECEIVER = "urn:x-cast:com.google.cast.receiver"
PAGE = "urn:x-cast:com.madmod.dashcast"
ME, DEVICE = "sender-dummydeck", "receiver-0"
PING_SECONDS = 5.0
QUIET_SECONDS = 20.0  # without a word for this long, it's gone
MAX_MESSAGE = 1 << 20
MDNS = ("224.0.0.251", 5353)
SERVICE = "_googlecast._tcp.local"
PTR, TXT, SRV, A = 12, 16, 33, 1


class CastError(Exception):
    pass


# ---------------------------------------------------------------- messages

def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 0x7F:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def _read_varint(data: bytes, at: int) -> Tuple[int, int]:
    value = shift = 0
    while True:
        value |= (data[at] & 0x7F) << shift
        at += 1
        if data[at - 1] < 0x80:
            return value, at
        shift += 7


def encode(source: str, target: str, namespace: str, payload: str) -> bytes:
    body = b"\x08\x00"  # field 1: protocol version 0
    for number, text in ((2, source), (3, target), (4, namespace)):
        raw = text.encode()
        body += bytes([number << 3 | 2]) + _varint(len(raw)) + raw
    raw = payload.encode()
    body += b"\x28\x00" + b"\x32" + _varint(len(raw)) + raw  # field 5: it's text. Field 6: the text
    return struct.pack(">I", len(body)) + body


def decode(body: bytes) -> Dict[int, str]:
    """The text fields by number: 2 source, 3 target, 4 namespace, 6 payload."""
    fields: Dict[int, str] = {}
    at = 0
    try:
        while at < len(body):
            key, at = _read_varint(body, at)
            if key & 7 == 0:
                _, at = _read_varint(body, at)
            elif key & 7 == 2:
                size, at = _read_varint(body, at)
                if at + size > len(body):
                    raise IndexError
                fields[key >> 3] = body[at:at + size].decode("utf-8", "replace")
                at += size
            else:
                raise CastError("The display sent something that isn't Cast")
    except IndexError:
        raise CastError("The display sent half a message") from None
    return fields


# ---------------------------------------------------------------- finding displays

class Display(NamedTuple):
    name: str
    host: str
    port: int


def _name(data: bytes, at: int) -> Tuple[str, int]:
    """A DNS name, which may continue somewhere earlier in the packet."""
    labels, end = [], 0
    for _ in range(128):  # a broken packet could point in circles
        size = data[at]
        if size >= 0xC0:
            end = end or at + 2
            at = (size & 0x3F) << 8 | data[at + 1]
        elif size:
            labels.append(data[at + 1:at + 1 + size].decode("utf-8", "replace"))
            at += 1 + size
        else:
            return ".".join(labels), end or at + 1
    raise ValueError("endless name")


def _records(data: bytes) -> Iterator[Tuple[str, int, int, int]]:
    """(name, type, where its data starts, where it ends) of everything in an answer."""
    _, flags, questions, *counts = struct.unpack_from(">6H", data)
    if not flags & 0x8000:
        return  # a question, maybe our own
    at = 12
    for _ in range(questions):
        at = _name(data, at)[1] + 4
    for _ in range(sum(counts)):
        name, at = _name(data, at)
        kind, _, _, size = struct.unpack_from(">HHIH", data, at)
        at += 10
        yield name, kind, at, at + size
        at += size


def read_answer(data: bytes, sender: str) -> List[Display]:
    names: Dict[str, str] = {}
    ports: Dict[str, Tuple[str, int]] = {}
    addresses: Dict[str, str] = {}
    try:
        for name, kind, at, end in _records(data):
            if kind == A:
                addresses[name.lower()] = socket.inet_ntoa(data[at:end])
            elif not name.lower().endswith(SERVICE):
                continue
            elif kind == SRV:
                ports[name] = (_name(data, at + 6)[0].lower(), struct.unpack_from(">H", data, at + 4)[0])
            elif kind == TXT:
                while at < end:
                    entry = data[at + 1:at + 1 + data[at]]
                    at += 1 + data[at]
                    if entry.startswith(b"fn="):
                        names[name] = entry[3:].decode("utf-8", "replace")
    except (IndexError, ValueError, struct.error, OSError):
        return []  # not for us, or broken
    return [Display(names[k], addresses.get(host, sender), port) for k, (host, port) in ports.items() if names.get(k)]


def question() -> bytes:
    labels = b"".join(bytes([len(part)]) + part.encode() for part in SERVICE.split("."))
    return struct.pack(">6H", 0, 0, 1, 0, 0, 0) + labels + b"\0" + struct.pack(">HH", PTR, 1)


def _mdns_sockets() -> List[socket.socket]:
    """One per network. They share port 5353 with the system's own service: firewalls that let mDNS in expect it there."""
    found = []
    for index, name in socket.if_nameindex():
        if name == "lo":
            continue
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setblocking(False)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            here = struct.pack("4s4si", socket.inet_aton(MDNS[0]), b"\0" * 4, index)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, here)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, here)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            sock.bind(MDNS)
            found.append(sock)
        except OSError:  # a network without multicast, such as some VPNs
            sock.close()
    return found


class _Finder(asyncio.DatagramProtocol):
    def __init__(self, found: Callable[[Display], None]) -> None:
        self.found = found

    def datagram_received(self, data: bytes, addr: Any) -> None:
        for display in read_answer(data, addr[0]):
            self.found(display)

    def error_received(self, exc: Exception) -> None:
        pass


async def discover(name: str = "", timeout: float = 5.0) -> List[Display]:
    """The displays that answer, or just the one with this name as soon as it does."""
    loop = asyncio.get_running_loop()
    displays: Dict[str, Display] = {}
    done = asyncio.Event()

    def found(display: Display) -> None:
        displays[display.name] = display
        if name and display.name.casefold() == name.casefold():
            done.set()

    links = []
    try:
        for sock in _mdns_sockets():
            links.append((await loop.create_datagram_endpoint(lambda: _Finder(found), sock=sock))[0])
        if not links:
            raise CastError("This PC isn't on a network")
        until = loop.time() + timeout
        for pause in (0.5, 1.5, timeout):  # asked again, because Wi-Fi loses some
            for link in links:
                link.sendto(question(), MDNS)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(done.wait(), max(0.0, min(pause, until - loop.time())))
                break
    finally:
        for link in links:
            link.close()
    return sorted(displays.values(), key=lambda d: d.name.casefold())


# ---------------------------------------------------------------- one display

class Cast:
    """A connection to a display. It says by itself when something else opens on it: on_change() is called then."""

    def __init__(self, on_change: Callable[[], None]) -> None:
        self.on_change = on_change
        self.app: Dict[str, Any] = {}  # what's open: appId, sessionId, transportId
        self.volume: Optional[float] = None
        self.lost = asyncio.Event()
        self._writer: Optional[asyncio.StreamWriter] = None
        self._tasks: List[asyncio.Task] = []
        self._ids = itertools.count(1)
        self._answers: Dict[int, asyncio.Future] = {}

    @property
    def app_id(self) -> str:
        return str(self.app.get("appId") or "")

    async def connect(self, host: str, port: int, timeout: float = 10.0) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        # Displays make their own certificate, new every few days, so there's nothing to compare it with
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        reader, self._writer = await asyncio.wait_for(asyncio.open_connection(host, port, ssl=context), timeout)
        self._tasks = [asyncio.create_task(self._listen(reader)), asyncio.create_task(self._ping())]
        self._send(DEVICE, CONNECTION, {"type": "CONNECT"})
        await self._ask({"type": "GET_STATUS"}, timeout)

    async def close(self) -> None:
        tasks, self._tasks = self._tasks, []
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()
            with contextlib.suppress(OSError, asyncio.TimeoutError):
                await asyncio.wait_for(writer.wait_closed(), 2)

    async def show_page(self, url: str) -> None:
        await self._ask({"type": "LAUNCH", "appId": DASHCAST}, 20)
        if self.app_id != DASHCAST or not self.app.get("transportId"):
            raise CastError("The display didn't open the page")
        target = self.app["transportId"]
        self._send(target, CONNECTION, {"type": "CONNECT"})
        # force: as the whole page. Otherwise it's a frame inside DashCast, which the deck refuses
        self._send(target, PAGE, {"url": url, "force": True, "reload": False, "reload_time": 0, "sessionId": self.app["sessionId"]})
        await self._flush()

    async def stop_app(self) -> None:
        if self.app:
            await self._ask({"type": "STOP", "sessionId": self.app.get("sessionId")})

    async def set_volume(self, level: float) -> None:
        await self._ask({"type": "SET_VOLUME", "volume": {"level": level}})

    # -- the connection

    def _send(self, target: str, namespace: str, data: Dict[str, Any]) -> None:
        if self._writer is None or self.lost.is_set():
            raise ConnectionError("The display closed the connection")
        self._writer.write(encode(ME, target, namespace, json.dumps(data)))

    async def _flush(self) -> None:
        if self._writer is not None:
            await self._writer.drain()

    async def _ask(self, data: Dict[str, Any], timeout: float = 8.0) -> None:
        number = next(self._ids)
        answer = self._answers[number] = asyncio.get_running_loop().create_future()
        try:
            self._send(DEVICE, RECEIVER, {**data, "requestId": number})
            reply = await asyncio.wait_for(answer, timeout)
        finally:
            del self._answers[number]
        if reply.get("type") != "RECEIVER_STATUS":
            raise CastError(f"The display refused: {reply.get('reason') or reply.get('type')}")

    async def _ping(self) -> None:
        with contextlib.suppress(OSError):
            while True:
                await asyncio.sleep(PING_SECONDS)
                self._send(DEVICE, HEARTBEAT, {"type": "PING"})

    async def _listen(self, reader: asyncio.StreamReader) -> None:
        try:
            while True:
                size = struct.unpack(">I", await asyncio.wait_for(reader.readexactly(4), QUIET_SECONDS))[0]
                if size > MAX_MESSAGE:
                    raise CastError("The display sent something that isn't Cast")
                fields = decode(await asyncio.wait_for(reader.readexactly(size), QUIET_SECONDS))
                try:
                    data = json.loads(fields.get(6) or "{}")
                except ValueError:
                    continue
                if isinstance(data, dict):
                    self._receive(fields, data)
        except (OSError, EOFError, asyncio.TimeoutError, CastError):
            pass
        finally:
            self.lost.set()
            for answer in self._answers.values():
                if not answer.done():
                    answer.set_exception(ConnectionError("The display closed the connection"))
            self.on_change()

    def _receive(self, fields: Dict[int, str], data: Dict[str, Any]) -> None:
        kind = data.get("type")
        if kind == "PING":
            self._send(fields.get(2) or DEVICE, HEARTBEAT, {"type": "PONG"})
        elif kind == "RECEIVER_STATUS":
            status = data.get("status") or {}
            self.app = next(iter(status.get("applications") or []), {})
            self.volume = (status.get("volume") or {}).get("level", self.volume)
            self.on_change()
        answer = self._answers.get(data.get("requestId") or 0)
        if answer is not None and not answer.done():
            answer.set_result(data)
