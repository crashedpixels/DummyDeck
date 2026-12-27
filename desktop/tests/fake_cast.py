"""A Cast display that speaks the real protocol: TLS, and length-prefixed messages with JSON in them."""

from __future__ import annotations

import asyncio
import json
import ssl
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import castproto

BACKDROP = {"appId": "E8C28D3C", "sessionId": "idle", "transportId": "idle"}  # the photo frame


class FakeDisplay:
    def __init__(self, name: str) -> None:
        self.name = name
        self.app: Dict[str, Any] = dict(BACKDROP)
        self.volume = 0.6
        self.loaded: List[str] = []
        self.volumes: List[float] = []
        self.refuse = False
        self.launches = 0
        self.stops = 0
        self.pongs = 0
        self.writers: List[asyncio.StreamWriter] = []

    async def start(self) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        with tempfile.TemporaryDirectory() as folder:
            key, cert = Path(folder, "key.pem"), Path(folder, "cert.pem")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "2",
                            "-subj", "/CN=cast"], check=True, capture_output=True)
            context.load_cert_chain(cert, key)
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0, ssl=context)
        self.port = self.server.sockets[0].getsockname()[1]

    def close(self) -> None:
        self.server.close()
        self.hang_up()

    def hang_up(self) -> None:
        for writer in self.writers:
            writer.close()

    def display(self) -> castproto.Display:
        return castproto.Display(self.name, "127.0.0.1", self.port)

    @staticmethod
    def _send(writer, source: str, namespace: str, data: Dict[str, Any]) -> None:
        writer.write(castproto.encode(source, "*", namespace, json.dumps(data)))

    def _status(self, number: int = 0) -> None:
        apps = [self.app] if self.app else []
        for writer in self.writers:
            self._send(writer, castproto.DEVICE, castproto.RECEIVER, {
                "type": "RECEIVER_STATUS", "requestId": number, "status": {"applications": apps, "volume": {"level": self.volume}}})

    def show(self, app: Dict[str, Any]) -> None:
        """Somebody opens something else on it."""
        self.app = dict(app)
        self._status()

    async def _client(self, reader, writer) -> None:
        self.writers.append(writer)
        connected = set()  # what this client said hello to
        self._send(writer, castproto.DEVICE, castproto.HEARTBEAT, {"type": "PING"})
        try:
            while True:
                fields = castproto.decode(await reader.readexactly(struct.unpack(">I", await reader.readexactly(4))[0]))
                target, namespace, data = fields[3], fields[4], json.loads(fields[6])
                kind = data.get("type")
                if kind == "CONNECT":
                    connected.add(target)
                    continue
                assert target in connected or namespace == castproto.HEARTBEAT, f"{target} was never connected"
                if kind == "PING":
                    self._send(writer, target, castproto.HEARTBEAT, {"type": "PONG"})
                elif kind == "PONG":
                    self.pongs += 1
                elif namespace == castproto.PAGE:
                    assert target == self.app["transportId"] and data["sessionId"] == self.app["sessionId"]
                    assert data["force"] is True, "the deck refuses iframes, so DashCast must load it as the page"
                    self.loaded.append(data["url"])
                elif kind == "LAUNCH" and self.refuse:
                    self._send(writer, castproto.DEVICE, castproto.RECEIVER, {"type": "LAUNCH_ERROR", "requestId": data["requestId"], "reason": "NOT_ALLOWED"})
                else:
                    if kind == "LAUNCH":
                        self.launches += 1
                        self.app = {"appId": data["appId"], "sessionId": f"s{self.launches}", "transportId": f"web-{self.launches}"}
                    elif kind == "STOP":
                        assert data["sessionId"] == self.app["sessionId"]
                        self.stops += 1
                        self.app = {}
                    elif kind == "SET_VOLUME":
                        self.volume = data["volume"]["level"]
                        self.volumes.append(self.volume)
                    self._status(data["requestId"])
        except (EOFError, OSError):
            pass
        finally:
            self.writers.remove(writer)
            writer.close()
