"""Minimal RFC 6455 WebSocket framing plus an asyncio client (standard library only).

Used by the DummyDeck server (server side) and by integrations that talk to
OBS, VTube Studio, Streamer.bot, GoXLR Utility and Home Assistant (client side).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import ssl
import struct
import urllib.parse
from typing import Any, Dict, Optional, Tuple

# RFC 6455 section 1.3 magic GUID.
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA
MAX_FRAME = 16 * 1024 * 1024


def accept_key(ws_key: str) -> str:
    return base64.b64encode(hashlib.sha1((ws_key + WS_GUID).encode("ascii")).digest()).decode("ascii")


def encode_frame(payload: bytes, opcode: int = OP_TEXT, mask: bool = False) -> bytes:
    """Encode one final frame. Clients must mask; servers must not."""
    header = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    mask_bit = 0x80 if mask else 0
    if length < 126:
        header.append(mask_bit | length)
    elif length < 65536:
        header.append(mask_bit | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(mask_bit | 127)
        header.extend(struct.pack("!Q", length))
    if mask:
        key = os.urandom(4)
        header.extend(key)
        payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return bytes(header) + payload


async def read_frame(reader: asyncio.StreamReader, max_len: int = MAX_FRAME) -> Tuple[int, bytes, bool]:
    """Read one frame. Returns (opcode, payload, fin)."""
    head = await reader.readexactly(2)
    fin = bool(head[0] & 0x80)
    opcode = head[0] & 0x0F
    masked = bool(head[1] & 0x80)
    length = head[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]
    if length > max_len:
        raise ValueError(f"WebSocket frame exceeds {max_len} bytes")
    mask_key = await reader.readexactly(4) if masked else b""
    data = await reader.readexactly(length) if length else b""
    if masked:
        data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
    return opcode, data, fin


class WebSocketClosed(ConnectionError):
    pass


class WebSocketConnection:
    """A message-level WebSocket over asyncio streams (either side)."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, is_client: bool) -> None:
        self.reader = reader
        self.writer = writer
        self.is_client = is_client
        self.closed = False
        self._send_lock = asyncio.Lock()

    async def send_text(self, text: str) -> None:
        await self._send(text.encode("utf-8"), OP_TEXT)

    async def send_json(self, obj: Any) -> None:
        await self.send_text(json.dumps(obj, ensure_ascii=False))

    async def _send(self, payload: bytes, opcode: int) -> None:
        if self.closed:
            raise WebSocketClosed("WebSocket is closed")
        async with self._send_lock:
            self.writer.write(encode_frame(payload, opcode, mask=self.is_client))
            await self.writer.drain()

    async def recv_text(self) -> str:
        """Next text message. Answers pings; raises WebSocketClosed at the end."""
        chunks = []
        while True:
            try:
                opcode, payload, fin = await read_frame(self.reader)
            except (asyncio.IncompleteReadError, ConnectionError, OSError) as exc:
                self.closed = True
                raise WebSocketClosed(str(exc) or "connection lost") from None
            if opcode == OP_PING:
                await self._send(payload, OP_PONG)
                continue
            if opcode == OP_PONG:
                continue
            if opcode == OP_CLOSE:
                code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 1005
                reason = payload[2:].decode("utf-8", errors="replace")
                if not self.closed:
                    try:
                        await self._send(payload[:2], OP_CLOSE)
                    except (OSError, WebSocketClosed):
                        pass
                self.closed = True
                self._close_transport()
                raise WebSocketClosed(f"closed by peer ({code}{': ' + reason if reason else ''})")
            if opcode in (OP_TEXT, OP_BINARY, OP_CONT):
                chunks.append(payload)
                if fin:
                    return b"".join(chunks).decode("utf-8", errors="replace")

    async def recv_json(self) -> Any:
        while True:
            text = await self.recv_text()
            try:
                return json.loads(text)
            except ValueError:
                continue

    async def close(self, code: int = 1000) -> None:
        if not self.closed:
            try:
                await self._send(struct.pack("!H", code), OP_CLOSE)
            except (OSError, WebSocketClosed):
                pass
        self.closed = True
        self._close_transport()

    def _close_transport(self) -> None:
        try:
            self.writer.close()
        except (OSError, RuntimeError):
            pass


async def connect(
    url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 5.0
) -> WebSocketConnection:
    """Open a ws:// or wss:// connection."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in {"ws", "wss"}:
        raise ValueError(f"Not a WebSocket URL: {url!r}")
    tls = ssl.create_default_context() if parts.scheme == "wss" else None
    host = parts.hostname or "127.0.0.1"
    port = parts.port or (443 if tls else 80)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port, ssl=tls), timeout)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    host_header = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    lines = [
        f"GET {path} HTTP/1.1",
        f"Host: {host_header}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {key}",
        "Sec-WebSocket-Version: 13",
    ]
    for k, v in (headers or {}).items():
        lines.append(f"{k}: {v}")
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"))
    await writer.drain()
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        writer.close()
        raise ConnectionError("Server closed the connection during the WebSocket handshake") from None
    text = head.decode("latin-1")
    status_line, *header_lines = text.split("\r\n")
    if " 101 " not in status_line + " ":
        writer.close()
        raise ConnectionError(f"WebSocket handshake refused: {status_line.strip()}")
    got = {}
    for line in header_lines:
        if ":" in line:
            k, v = line.split(":", 1)
            got[k.strip().lower()] = v.strip()
    if got.get("sec-websocket-accept") != accept_key(key):
        writer.close()
        raise ConnectionError("WebSocket handshake failed: bad Sec-WebSocket-Accept")
    return WebSocketConnection(reader, writer, is_client=True)


async def server_handshake(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, timeout: float = 10.0
) -> Tuple[Optional[WebSocketConnection], str, Dict[str, str]]:
    """Accept an incoming WebSocket upgrade. Returns (connection or None, request target, headers)."""
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
    except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        writer.close()
        return None, "", {}
    lines = head.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ")
    target = parts[1] if len(parts) > 1 else ""
    headers: Dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    key = headers.get("sec-websocket-key", "")
    if headers.get("upgrade", "").lower() != "websocket" or not key:
        writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()
        return None, target, headers
    writer.write(
        (
            "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_key(key)}\r\n\r\n"
        ).encode("ascii")
    )
    await writer.drain()
    return WebSocketConnection(reader, writer, is_client=False), target, headers
