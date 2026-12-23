"""A small D-Bus client (standard library only) for the Linux desktop's session bus and the system bus.

Values are plain Python ones, following the D-Bus signature: "s" str, "as" list, "a{sv}" dict, "(ss)" tuple.
A variant is written as (signature, value) and read as just the value.
"""

from __future__ import annotations

import asyncio
import os
import struct
import urllib.parse
from typing import Any, Dict, List, NamedTuple, Optional

CALL, REPLY, ERROR, SIGNAL = 1, 2, 3, 4
MAX_MESSAGE = 128 * 1024 * 1024  # the limit in the D-Bus specification
BUS = "org.freedesktop.DBus"
_NUMBERS = {"y": "B", "n": "h", "q": "H", "i": "i", "u": "I", "x": "q", "t": "Q", "d": "d", "h": "I"}
_FIELDS = {1: "path", 2: "interface", 3: "member", 4: "error", 5: "reply_to", 6: "destination", 7: "sender", 8: "signature"}
_FIELD_CODES = {name: code for code, name in _FIELDS.items()}
_FIELD_TYPES = {"path": "o", "signature": "g", "reply_to": "u"}


class DBusError(Exception):
    """An app or the bus answered with an error."""


class Message(NamedTuple):
    kind: int
    serial: int
    fields: Dict[str, Any]
    body: List[Any]


def split_signature(signature: str) -> List[str]:
    """'sa{sv}as' -> ['s', 'a{sv}', 'as']"""
    types, start, depth = [], 0, 0
    for i, c in enumerate(signature):
        depth += (c in "({") - (c in ")}")
        if depth == 0 and c != "a":
            types.append(signature[start:i + 1])
            start = i + 1
    return types


def _alignment(kind: str) -> int:
    c = kind[0]
    if c in _NUMBERS:
        return struct.calcsize("=" + _NUMBERS[c])
    return {"g": 1, "v": 1, "(": 8, "{": 8}.get(c, 4)


def _pack_into(out: bytearray, kind: str, value: Any) -> None:
    out.extend(bytes(-len(out) % _alignment(kind)))
    c = kind[0]
    if c in _NUMBERS:
        out += struct.pack("<" + _NUMBERS[c], value)
    elif c == "b":
        out += struct.pack("<I", bool(value))
    elif c in "sog":
        data = value.encode("utf-8")
        out += (bytes([len(data)]) if c == "g" else struct.pack("<I", len(data))) + data + b"\0"
    elif c == "v":
        _pack_into(out, "g", value[0])
        _pack_into(out, value[0], value[1])
    elif c in "({":
        for part, item in zip(split_signature(kind[1:-1]), value):
            _pack_into(out, part, item)
    elif c == "a":
        at = len(out)
        out += bytes(4)
        out.extend(bytes(-len(out) % _alignment(kind[1:])))
        start = len(out)
        for item in value.items() if isinstance(value, dict) else value:
            _pack_into(out, kind[1:], item)
        struct.pack_into("<I", out, at, len(out) - start)
    else:
        raise ValueError(f"unknown D-Bus type {kind!r}")


def pack(signature: str, values: Any) -> bytes:
    out = bytearray()
    for kind, value in zip(split_signature(signature), values):
        _pack_into(out, kind, value)
    return bytes(out)


class _Reader:
    def __init__(self, data: bytes, order: str) -> None:
        self.data, self.order, self.at = data, order, 0

    def _align(self, size: int) -> None:
        self.at += -self.at % size

    def _number(self, code: str) -> Any:
        size = struct.calcsize("=" + code)
        self._align(size)
        value = struct.unpack_from(self.order + code, self.data, self.at)[0]
        self.at += size
        return value

    def value(self, kind: str) -> Any:
        c = kind[0]
        if c in _NUMBERS:
            return self._number(_NUMBERS[c])
        if c == "b":
            return bool(self._number("I"))
        if c in "sog":
            size = self._number("B" if c == "g" else "I")
            text = self.data[self.at:self.at + size].decode("utf-8", "replace")
            self.at += size + 1
            return text
        if c == "v":
            return self.value(self.value("g"))
        if c in "({":
            self._align(8)
            return tuple(self.value(part) for part in split_signature(kind[1:-1]))
        if c == "a":
            end = self._number("I")
            self._align(_alignment(kind[1:]))
            end += self.at
            if end > len(self.data):
                raise ValueError("D-Bus array is longer than its message")
            items = []
            while self.at < end:
                items.append(self.value(kind[1:]))
            return dict(items) if kind[1] == "{" else items
        raise ValueError(f"unknown D-Bus type {kind!r}")

    def values(self, signature: str) -> List[Any]:
        return [self.value(kind) for kind in split_signature(signature)]


def encode(kind: int, serial: int, signature: str = "", body: Any = (), **fields: Any) -> bytes:
    if signature:
        fields["signature"] = signature
    data = pack(signature, body)
    header = [(_FIELD_CODES[k], (_FIELD_TYPES.get(k, "s"), v)) for k, v in fields.items()]
    head = pack("yyyyuua(yv)", (ord("l"), kind, 0, 1, len(data), serial, header))
    return head + bytes(-len(head) % 8) + data


async def read_message(reader: asyncio.StreamReader) -> Message:
    start = await reader.readexactly(16)
    order = "<" if start[:1] == b"l" else ">"
    body_size, serial, fields_size = struct.unpack(order + "III", start[4:])
    fields_size += -fields_size % 8
    if body_size + fields_size > MAX_MESSAGE:
        raise ConnectionError("D-Bus message too large")
    head = _Reader(start + await reader.readexactly(fields_size), order)
    head.at = 12
    fields = {_FIELDS[code]: value for code, value in head.value("a(yv)") if code in _FIELDS}
    body = _Reader(await reader.readexactly(body_size), order).values(fields.get("signature", ""))
    return Message(start[1], serial, fields, body)


def bus_paths(system: bool = False) -> List[str]:
    """Socket paths of a bus. One starting with a zero byte is an "abstract" socket, without a file."""
    paths = []
    for address in os.environ.get("DBUS_SYSTEM_BUS_ADDRESS" if system else "DBUS_SESSION_BUS_ADDRESS", "").split(";"):
        transport, _, rest = address.partition(":")
        options = dict(part.split("=", 1) for part in rest.split(",") if "=" in part)
        if transport == "unix" and "path" in options:
            paths.append(urllib.parse.unquote(options["path"]))
        elif transport == "unix" and "abstract" in options:
            paths.append("\0" + urllib.parse.unquote(options["abstract"]))
    return paths or ["/run/dbus/system_bus_socket" if system else f"/run/user/{os.getuid()}/bus"]


class Bus:
    """One connection. Signals that were asked for with match() arrive in `signals`, None when it closes."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader, self._writer = reader, writer
        self.name = ""  # our own address, like ":1.42"
        self._serial = 0
        self._pending: Dict[int, asyncio.Future] = {}
        self.signals: "asyncio.Queue[Optional[Message]]" = asyncio.Queue()
        self._task: Optional[asyncio.Task] = None

    @classmethod
    async def connect(cls, system: bool = False) -> "Bus":
        """The desktop's session bus, or the system's."""
        error: Exception = OSError("no message bus")
        for path in bus_paths(system):
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(path), 5)
            except (OSError, asyncio.TimeoutError) as exc:
                error = exc
                continue
            bus = cls(reader, writer)
            try:
                writer.write(b"\0AUTH EXTERNAL " + str(os.getuid()).encode().hex().encode() + b"\r\n")
                answer = await asyncio.wait_for(reader.readline(), 5)
                if not answer.startswith(b"OK "):
                    raise ConnectionError("the message bus refused the connection")
                writer.write(b"BEGIN\r\n")
                bus._task = asyncio.get_running_loop().create_task(bus._read_loop())
                bus.name = (await bus.ask("Hello"))[0]
            except BaseException:
                await bus.close()
                raise
            return bus
        if isinstance(error, (FileNotFoundError, ConnectionRefusedError)):
            raise ConnectionError(f"This PC's {'system' if system else 'desktop'} message bus (D-Bus) isn't running")
        raise error

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
        self._writer.close()

    async def _read_loop(self) -> None:
        try:
            while True:
                msg = await read_message(self._reader)
                if msg.kind == SIGNAL:
                    self.signals.put_nowait(msg)
                elif msg.kind in (REPLY, ERROR):
                    reply = self._pending.get(msg.fields.get("reply_to", 0))
                    if reply is not None and not reply.done():
                        if msg.kind == REPLY:
                            reply.set_result(msg.body)
                        else:
                            text = msg.body[0] if msg.body and isinstance(msg.body[0], str) else ""
                            reply.set_exception(DBusError(text or msg.fields.get("error", "failed")))
        except (OSError, EOFError, ValueError, IndexError, KeyError, struct.error):
            pass  # closed, or not something we can read: the connection can't be used any more
        finally:
            for reply in self._pending.values():
                if not reply.done():
                    reply.set_exception(ConnectionError("the message bus closed the connection"))
            self.signals.put_nowait(None)

    async def call(self, destination: str, path: str, interface: str, member: str,
                   signature: str = "", *args: Any, timeout: float = 5) -> List[Any]:
        """Call a method and return its answer's values."""
        if self._task is None or self._task.done():
            raise ConnectionError("not connected to the message bus")
        self._serial += 1
        serial = self._serial
        reply = self._pending[serial] = asyncio.get_running_loop().create_future()
        try:
            self._writer.write(encode(CALL, serial, signature, args, path=path, destination=destination,
                                      interface=interface, member=member))
            await self._writer.drain()
            return await asyncio.wait_for(reply, timeout)
        finally:
            del self._pending[serial]

    async def ask(self, member: str, signature: str = "", *args: Any) -> List[Any]:
        """Call a method of the bus itself."""
        return await self.call(BUS, "/org/freedesktop/DBus", BUS, member, signature, *args)

    async def match(self, rule: str) -> None:
        await self.ask("AddMatch", "s", rule)
