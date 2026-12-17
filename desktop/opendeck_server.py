#!/usr/bin/env python3
"""OpenDeck Desktop Server — Zero-dependency async HTTP + RFC 6455 WebSocket server.

Run:
    python3 opendeck_server.py
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import logging
import mimetypes
import secrets
import socket
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from actions import ActionExecutor
from discovery import DISCOVERY_PORT, start_discovery_responder
from profiles import ProfileStore

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0C85B11"
OP_CONT = 0x0
OP_TEXT = 0x1
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA

log = logging.getLogger("opendeck.server")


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


def load_or_create_config(path: Path, reset_pin: bool = False) -> Dict[str, Any]:
    config: Dict[str, Any] = {}
    if path.exists():
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            config = {}

    changed = False
    if "server_name" not in config:
        config["server_name"] = socket.gethostname() or "OpenDeck-PC"
        changed = True
    if reset_pin or not str(config.get("pin", "")).strip():
        config["pin"] = f"{secrets.randbelow(900000) + 100000}"
        changed = True

    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config


def ws_encode_frame(payload: bytes, opcode: int = OP_TEXT) -> bytes:
    """Encode an unmasked server-to-client RFC 6455 frame."""
    header = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    return bytes(header) + payload


async def ws_read_frame(reader: asyncio.StreamReader) -> Tuple[int, bytes, bool]:
    """Read a single RFC 6455 frame. Returns (opcode, payload, fin)."""
    head = await reader.readexactly(2)
    fin = bool(head[0] & 0x80)
    opcode = head[0] & 0x0F
    masked = bool(head[1] & 0x80)
    length = head[1] & 0x7F

    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]

    if length > 4 * 1024 * 1024:
        raise ValueError("WebSocket frame exceeds 4MB limit")

    mask_key = await reader.readexactly(4) if masked else b""
    data = await reader.readexactly(length) if length else b""

    if masked:
        data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
    return opcode, data, fin


@dataclass(eq=False)
class WsClient:
    writer: asyncio.StreamWriter
    remote: str
    authenticated: bool = False
    device_name: str = "Unknown device"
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


class OpenDeckServer:
    def __init__(
        self,
        host: str,
        port: int,
        config: Dict[str, Any],
        store: ProfileStore,
        static_dir: Path,
        allow_shell: bool = False,
    ) -> None:
        self.host = host
        self.port = port
        self.config = config
        self.store = store
        self.static_dir = static_dir
        self.allow_shell = allow_shell
        self.active_profile_id = store.first_profile_id()
        self.clients: Set[WsClient] = set()
        self.executor = ActionExecutor(
            allow_shell=allow_shell,
            on_switch_profile=self.broadcast_profile_switch,
        )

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

    async def broadcast_profile_switch(self, profile_id: str) -> None:
        self.active_profile_id = profile_id
        await self.broadcast({"type": "set_profile", "profile_id": profile_id})

    async def broadcast_profiles_updated(self) -> None:
        valid_ids = {p["id"] for p in self.store.profiles}
        if self.active_profile_id not in valid_ids:
            self.active_profile_id = self.store.first_profile_id()
        await self.broadcast(
            {
                "type": "profiles_updated",
                "profiles": self.store.profiles,
                "active_profile_id": self.active_profile_id,
            }
        )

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

        if headers.get("upgrade", "").lower() == "websocket" and path == "/ws":
            await self._handle_websocket(reader, writer, headers, remote)
            return

        body = b""
        content_len = int(headers.get("content-length", "0") or "0")
        if content_len > 0:
            if content_len > 2 * 1024 * 1024:
                await self._send_http_json(writer, 413, {"error": "Payload too large"})
                return
            body = await asyncio.wait_for(reader.readexactly(content_len), timeout=10)

        await self._handle_http(writer, method, path, headers, body, remote_ip)

    async def _handle_websocket(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: Dict[str, str],
        remote: str,
    ) -> None:
        ws_key = headers.get("sec-websocket-key", "")
        if not ws_key:
            writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await writer.drain()
            writer.close()
            return

        accept = base64.b64encode(
            hashlib.sha1((ws_key + WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        )
        writer.write(handshake.encode("ascii"))
        await writer.drain()

        client = WsClient(writer=writer, remote=remote)
        self.clients.add(client)
        log.info("WebSocket connected: %s", remote)

        frag_chunks: List[bytes] = []
        try:
            while True:
                opcode, payload, fin = await ws_read_frame(reader)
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
        except (asyncio.IncompleteReadError, ConnectionResetError, OSError, ValueError) as exc:
            log.debug("WebSocket %s disconnected: %s", remote, exc)
        finally:
            self.clients.discard(client)
            try:
                writer.close()
            except OSError:
                pass
            log.info("WebSocket closed: %s (%s)", remote, client.device_name)

    async def _handle_ws_message(self, client: WsClient, msg: Dict[str, Any]) -> bool:
        mtype = msg.get("type")

        if mtype == "ping":
            await client.send_json({"type": "pong", "ts": msg.get("ts", int(time.time() * 1000))})
            return True

        if mtype == "auth":
            supplied_pin = str(msg.get("pin", "")).strip()
            if not secrets.compare_digest(supplied_pin, self.pin):
                await client.send_json({"type": "auth_error", "message": "Invalid pairing PIN"})
                await client.close(4001, "Invalid PIN")
                return False

            client.authenticated = True
            client.device_name = str(msg.get("device_name", "Android Device"))[:64]
            log.info("Authenticated client %s (%s)", client.device_name, client.remote)
            await client.send_json(
                {
                    "type": "auth_ok",
                    "server_name": self.server_name,
                    "shell_enabled": self.allow_shell,
                    "profiles": self.store.profiles,
                    "active_profile_id": self.active_profile_id,
                }
            )
            return True

        if not client.authenticated:
            await client.send_json({"type": "auth_error", "message": "Authenticate first"})
            await client.close(4001, "Unauthenticated")
            return False

        if mtype == "press":
            profile_id = str(msg.get("profile_id", self.active_profile_id))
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
            res = await self.executor.execute(btn["action"])
            await client.send_json(
                {
                    "type": "action_result",
                    "button_id": button_id,
                    "ok": res.ok,
                    "message": res.message,
                }
            )
            return True

        if mtype == "set_profile":
            target = str(msg.get("profile_id", ""))
            if any(p["id"] == target for p in self.store.profiles):
                self.active_profile_id = target
            return True

        return True

    def _is_authorized_http(self, headers: Dict[str, str], remote_ip: str) -> bool:
        if remote_ip in {"127.0.0.1", "::1"}:
            return True
        supplied = headers.get("x-opendeck-pin", "").strip()
        return bool(supplied) and secrets.compare_digest(supplied, self.pin)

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
                is_local = remote_ip in {"127.0.0.1", "::1"}
                payload: Dict[str, Any] = {
                    "server_name": self.server_name,
                    "port": self.port,
                    "lan_ips": get_lan_ips(),
                    "shell_enabled": self.allow_shell,
                    "connected_clients": [
                        {"device_name": c.device_name, "remote": c.remote}
                        for c in self.clients
                        if c.authenticated
                    ],
                }
                if is_local:
                    payload["pin"] = self.pin
                await self._send_http_json(writer, 200, payload)
                return

            if path == "/api/profiles" and method == "GET":
                if not self._is_authorized_http(headers, remote_ip):
                    await self._send_http_json(writer, 401, {"error": "PIN required"})
                    return
                await self._send_http_json(writer, 200, {"profiles": self.store.profiles})
                return

            if path == "/api/profiles" and method == "PUT":
                if not self._is_authorized_http(headers, remote_ip):
                    await self._send_http_json(writer, 401, {"error": "PIN required"})
                    return
                try:
                    data = json.loads(body.decode("utf-8"))
                    profiles = data.get("profiles", data) if isinstance(data, dict) else data
                    self.store.replace_all(profiles)
                    await self.broadcast_profiles_updated()
                    await self._send_http_json(writer, 200, {"ok": True, "profiles": self.store.profiles})
                except (ValueError, json.JSONDecodeError) as exc:
                    await self._send_http_json(writer, 400, {"error": str(exc)})
                return

            if path == "/api/test" and method == "POST":
                if not self._is_authorized_http(headers, remote_ip):
                    await self._send_http_json(writer, 401, {"error": "PIN required"})
                    return
                try:
                    data = json.loads(body.decode("utf-8"))
                    res = await self.executor.execute(data.get("action", {}))
                    await self._send_http_json(
                        writer, 200, {"ok": res.ok, "message": res.message}
                    )
                except (ValueError, json.JSONDecodeError) as exc:
                    await self._send_http_json(writer, 400, {"error": str(exc)})
                return

            if method == "GET":
                rel = "index.html" if path in {"/", "/index.html"} else path.lstrip("/")
                target = (self.static_dir / rel).resolve()
                if not str(target).startswith(str(self.static_dir.resolve())) or not target.is_file():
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
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except OSError:
                pass

    async def _send_http_json(
        self, writer: asyncio.StreamWriter, status: int, obj: Dict[str, Any]
    ) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        await self._send_http_bytes(writer, status, raw, "application/json; charset=utf-8")

    async def _send_http_bytes(
        self, writer: asyncio.StreamWriter, status: int, body: bytes, content_type: str
    ) -> None:
        reason = {
            200: "OK",
            400: "Bad Request",
            401: "Unauthorized",
            404: "Not Found",
            405: "Method Not Allowed",
            413: "Payload Too Large",
        }.get(status, "OK")
        header = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(header + body)
        await writer.drain()


async def run_server(args: argparse.Namespace) -> None:
    base_dir = Path(__file__).resolve().parent
    config_path = Path(args.config) if args.config else base_dir / "config.json"
    profiles_path = Path(args.profiles) if args.profiles else base_dir / "profiles.json"
    static_dir = base_dir / "static"

    config = load_or_create_config(config_path, reset_pin=args.reset_pin)
    store = ProfileStore(profiles_path)
    app = OpenDeckServer(
        host=args.host,
        port=args.port,
        config=config,
        store=store,
        static_dir=static_dir,
        allow_shell=args.allow_shell,
    )

    server = await asyncio.start_server(app.handle_connection, host=args.host, port=args.port)
    discovery = await start_discovery_responder(
        server_name=app.server_name,
        ws_port=args.port,
        discovery_port=args.discovery_port,
    )

    lan_ips = get_lan_ips()
    print("\n" + "=" * 54)
    print(f"  OpenDeck Server — {app.server_name}")
    print("=" * 54)
    print(f"  Config Studio : http://localhost:{args.port}")
    for ip in lan_ips:
        print(f"  Android WS    : ws://{ip}:{args.port}/ws")
    print(f"  Pairing PIN   : {app.pin}")
    print(f"  Shell Actions : {'ENABLED' if args.allow_shell else 'disabled (use --allow-shell)'}")
    print("=" * 54 + "\n")

    try:
        async with server:
            await server.serve_forever()
    finally:
        if discovery is not None:
            discovery.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="OpenDeck open-source Stream Deck server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="HTTP & WebSocket port (default: 8765)")
    parser.add_argument(
        "--discovery-port",
        type=int,
        default=DISCOVERY_PORT,
        help=f"UDP discovery port (default: {DISCOVERY_PORT})",
    )
    parser.add_argument("--config", default=None, help="Path to config.json")
    parser.add_argument("--profiles", default=None, help="Path to profiles.json")
    parser.add_argument("--allow-shell", action="store_true", help="Enable shell command actions")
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
        print("\nOpenDeck server stopped.")
