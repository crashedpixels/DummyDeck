"""UDP broadcast discovery responder so the Android app finds the PC automatically."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
from typing import Optional

DISCOVERY_PORT = 42069
log = logging.getLogger("dummydeck.discovery")


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, server_name: str, ws_port: int, ws_path: str = "/ws") -> None:
        self.server_name = server_name
        self.ws_port = ws_port
        self.ws_path = ws_path
        self.transport: Optional[asyncio.DatagramTransport] = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]
        sock = transport.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return

        # "opendeck_discover" is the pre-rename probe, still sent by v1.1 apps.
        if payload.get("type") not in {"dummydeck_discover", "opendeck_discover"}:
            return

        reply = json.dumps(
            {
                "type": "opendeck_announce" if payload.get("type") == "opendeck_discover" else "dummydeck_announce",
                "version": 1,
                "name": self.server_name,
                "ws_port": self.ws_port,
                "ws_path": self.ws_path,
                "requires_pin": True,
            }
        ).encode("utf-8")

        if self.transport is not None:
            self.transport.sendto(reply, addr)
            log.debug("Answered discovery probe from %s:%s", addr[0], addr[1])


async def start_discovery_responder(
    server_name: str,
    ws_port: int,
    discovery_port: int = DISCOVERY_PORT,
) -> Optional[asyncio.DatagramTransport]:
    """Bind UDP discovery socket; returns None if the port is unavailable."""
    loop = asyncio.get_running_loop()
    try:
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _DiscoveryProtocol(server_name=server_name, ws_port=ws_port),
            local_addr=("0.0.0.0", discovery_port),
            reuse_port=False,
        )
        log.info("UDP discovery responder listening on port %d", discovery_port)
        return transport
    except OSError as exc:
        log.warning("Could not bind UDP discovery port %d: %s", discovery_port, exc)
        return None
