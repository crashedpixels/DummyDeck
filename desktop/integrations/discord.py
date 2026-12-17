"""Discord voice controls through the desktop client's local RPC (IPC socket).

Discord only grants RPC to approved apps or to up to 50 testers listed on the
app, so each user creates their own (free) Discord application:

1. https://discord.com/developers/applications > New Application.
2. OAuth2: copy the Client ID and Client Secret; add the redirect http://localhost.
3. App Testers: add your own Discord account (and accept the email invite).
4. Paste the ID and secret into DummyDeck, enable, and press "Sign in";
   Discord shows an Authorize popup once.

Discord resets the voice settings an app changed when that app disconnects,
so DummyDeck keeps the connection open while it runs.
"""

from __future__ import annotations

import asyncio
import json
import os
import struct
import sys
import uuid
from typing import Any, Dict, List, Optional

from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, http_json, mode_target

OP_HANDSHAKE, OP_FRAME, OP_CLOSE, OP_PING, OP_PONG = 0, 1, 2, 3, 4
SCOPES = ["rpc", "rpc.voice.read", "rpc.voice.write"]


def ipc_paths() -> List[str]:
    if sys.platform == "win32":
        return [rf"\\?\pipe\discord-ipc-{i}" for i in range(10)]
    bases = [os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP")] + ["/tmp"]
    subdirs = ["", "app/com.discordapp.Discord", "snap.discord", ".flatpak/com.discordapp.Discord/xdg-run"]
    seen, paths = set(), []
    for base in bases:
        if not base:
            continue
        for sub in subdirs:
            d = os.path.join(base, sub)
            if d in seen:
                continue
            seen.add(d)
            paths.extend(os.path.join(d, f"discord-ipc-{i}") for i in range(10))
    return paths


async def open_ipc(path: str):
    if sys.platform == "win32":  # pragma: no cover - Windows only
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        transport, _ = await loop.create_pipe_connection(lambda: protocol, path)  # type: ignore[attr-defined]
        writer = asyncio.StreamWriter(transport, protocol, reader, loop)
        return reader, writer
    return await asyncio.open_unix_connection(path)


def encode(op: int, payload: Dict[str, Any]) -> bytes:
    data = json.dumps(payload).encode()
    return struct.pack("<II", op, len(data)) + data


async def read_packet(reader: asyncio.StreamReader) -> tuple:
    op, length = struct.unpack("<II", await reader.readexactly(8))
    return op, json.loads(await reader.readexactly(length) or b"{}")


class DiscordIntegration(Integration):
    name = "discord"
    title = "Discord"
    description = "Mute, deafen, push-to-talk, volume and voice channels via Discord's local RPC. Needs your own Discord app with you listed as a tester (see the setup guide)."
    fields = [
        Field("client_id", "Client ID", ""),
        Field("client_secret", "Client Secret", "", "password"),
        Field("redirect_uri", "Redirect URL", "http://localhost", help="Must also be listed under OAuth2 > Redirects in your Discord app"),
    ]
    required = ["client_id", "client_secret"]
    ops = {
        "mute": Op("Mute", [MODE_PARAM], stateful=True),
        "deafen": Op("Deafen", [MODE_PARAM], stateful=True),
        "ptt": Op("Push-to-talk mode", [MODE_PARAM], stateful=True),
        "input_volume": Op("Mic volume", [Param("value", "Volume (0-100)", kind="number", default="100")]),
        "output_volume": Op("Output volume", [Param("value", "Volume (0-200)", kind="number", default="100")]),
        "join_voice": Op("Join voice channel", [Param("channel_id", "Channel ID (Developer Mode > Copy ID)")], stateful=True),
        "leave_voice": Op("Leave voice channel"),
    }
    TOKEN_URL = "https://discord.com/api/oauth2/token"

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self.pending: Dict[str, asyncio.Future] = {}
        self.authed = asyncio.Event()
        self.user = ""
        self.paths = ipc_paths  # overridable in tests

    async def cleanup(self) -> None:
        for fut in self.pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("Discord disconnected"))
        self.pending.clear()
        self.authed = asyncio.Event()
        if self.writer is not None:
            try:
                self.writer.close()
            except (OSError, RuntimeError):
                pass
            self.writer = None

    async def command(self, cmd: str, args: Optional[Dict[str, Any]] = None, evt: Optional[str] = None, timeout: float = 5) -> Dict[str, Any]:
        if self.writer is None:
            raise IntegrationError("Discord is not running")
        nonce = str(uuid.uuid4())
        fut = asyncio.get_running_loop().create_future()
        self.pending[nonce] = fut
        payload: Dict[str, Any] = {"cmd": cmd, "args": args or {}, "nonce": nonce}
        if evt:
            payload["evt"] = evt
        self.writer.write(encode(OP_FRAME, payload))
        await self.writer.drain()
        msg = await asyncio.wait_for(fut, timeout)
        if msg.get("evt") == "ERROR":
            data = msg.get("data") or {}
            raise IntegrationError(f"{data.get('message', 'error')} (code {data.get('code')})")
        return msg.get("data") or {}

    async def _connect(self) -> None:
        last: Optional[Exception] = None
        for path in self.paths():
            if sys.platform != "win32" and not os.path.exists(path):
                continue
            try:
                self.reader, self.writer = await open_ipc(path)
            except OSError as exc:
                last = exc
                continue
            self.writer.write(encode(OP_HANDSHAKE, {"v": 1, "client_id": str(self.settings["client_id"])}))
            await self.writer.drain()
            op, msg = await asyncio.wait_for(read_packet(self.reader), 5)
            if op == OP_CLOSE:
                raise IntegrationError(f"Discord refused the app: {msg.get('message', msg)}")
            if msg.get("evt") == "READY":
                return
            raise IntegrationError("Unexpected handshake reply from Discord")
        raise ConnectionRefusedError(f"Discord desktop app is not running{f' ({last})' if last else ''}")

    async def _read_loop(self) -> None:
        assert self.reader is not None
        while True:
            op, msg = await read_packet(self.reader)
            if op == OP_PING and self.writer is not None:
                self.writer.write(encode(OP_PONG, msg))
                continue
            if op == OP_CLOSE:
                raise ConnectionError(f"Discord closed the connection: {msg.get('message', '')}")
            nonce = msg.get("nonce")
            if nonce and nonce in self.pending:
                fut = self.pending.pop(nonce)
                if not fut.done():
                    fut.set_result(msg)
            elif msg.get("cmd") == "DISPATCH" and msg.get("evt") == "VOICE_SETTINGS_UPDATE":
                self._apply_voice(msg.get("data") or {})
            elif msg.get("cmd") == "DISPATCH" and msg.get("evt") == "VOICE_CHANNEL_SELECT":
                self.state["channel_id"] = (msg.get("data") or {}).get("channel_id")
                self.changed()

    def _apply_voice(self, data: Dict[str, Any]) -> None:
        self.state.update(
            mute=bool(data.get("mute")),
            deaf=bool(data.get("deaf")),
            ptt=(data.get("mode") or {}).get("type") == "PUSH_TO_TALK",
        )
        self.changed()

    async def _exchange(self, **form: str) -> None:
        body = {"client_id": str(self.settings["client_id"]), "client_secret": str(self.settings["client_secret"]), **form}
        status, data = await asyncio.to_thread(http_json, "POST", self.TOKEN_URL, None, None, body)
        if status != 200 or not isinstance(data, dict) or "access_token" not in data:
            detail = data.get("error_description") or data.get("error") if isinstance(data, dict) else data
            raise IntegrationError(f"Discord token request failed: {detail}")
        self.save_settings(access_token=data["access_token"], refresh_token=data.get("refresh_token", ""))

    async def _authenticate(self) -> None:
        for attempt in range(2):
            try:
                data = await self.command("AUTHENTICATE", {"access_token": self.settings.get("access_token", "")})
                self.user = ((data.get("user") or {}).get("username")) or ""
                self.authed.set()
                return
            except IntegrationError:
                if attempt == 0 and self.settings.get("refresh_token"):
                    try:
                        await self._exchange(grant_type="refresh_token", refresh_token=self.settings["refresh_token"])
                        continue
                    except IntegrationError:
                        pass
                self.save_settings(access_token="", refresh_token="")
                raise IntegrationError("Discord sign-in expired; press Sign in again") from None

    async def session(self) -> None:
        self.authed = asyncio.Event()
        await self._connect()
        reader = asyncio.get_running_loop().create_task(self._read_loop())
        try:
            if self.settings.get("access_token"):
                await self._authenticate()
            else:
                self.set_status("waiting", "Press Sign in, then click Authorize in Discord")
                waiter = asyncio.get_running_loop().create_task(self.authed.wait())
                await asyncio.wait({reader, waiter}, return_when=asyncio.FIRST_COMPLETED)
                waiter.cancel()
                if reader.done():
                    reader.result()
            self._apply_voice(await self.command("GET_VOICE_SETTINGS"))
            await self.command("SUBSCRIBE", evt="VOICE_SETTINGS_UPDATE")
            try:
                await self.command("SUBSCRIBE", evt="VOICE_CHANNEL_SELECT")
                channel = await self.command("GET_SELECTED_VOICE_CHANNEL")
                self.state["channel_id"] = (channel or {}).get("id")
            except IntegrationError:
                pass
            self.set_status("connected", f"Signed in as {self.user}" if self.user else "")
            await reader
        finally:
            reader.cancel()

    async def login(self) -> Dict[str, Any]:
        if self.writer is None:
            raise IntegrationError("Enable Discord here and make sure the Discord desktop app is running")
        data = await self.command(
            "AUTHORIZE", {"client_id": str(self.settings["client_id"]), "scopes": SCOPES}, timeout=180
        )
        code = data.get("code")
        if not code:
            raise IntegrationError("Discord did not return an authorization code")
        await self._exchange(grant_type="authorization_code", code=code, redirect_uri=str(self.settings.get("redirect_uri") or "http://localhost"))
        await self._authenticate()
        return {"ok": True, "user": self.user}

    async def logout(self) -> None:
        self.save_settings(access_token="", refresh_token="")
        await self.stop()
        self.start()

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if not self.state:
            return None
        op = action.get("op")
        if op == "mute":
            return self.state.get("mute")
        if op == "deafen":
            return self.state.get("deaf")
        if op == "ptt":
            return self.state.get("ptt")
        if op == "join_voice":
            return str(self.state.get("channel_id") or "") == str(action.get("channel_id"))
        return None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        mode = str(a.get("mode", "toggle"))
        if op in {"mute", "deafen"}:
            key = "mute" if op == "mute" else "deaf"
            target = mode_target(mode, self.state.get(key))
            self._apply_voice(await self.command("SET_VOICE_SETTINGS", {key: target}))
            return ActionResult(True, f"{'Muted' if op == 'mute' else 'Deafened'}" if target else f"Un{'muted' if op == 'mute' else 'deafened'}")
        if op == "ptt":
            target = mode_target(mode, self.state.get("ptt"))
            mode_type = "PUSH_TO_TALK" if target else "VOICE_ACTIVITY"
            self._apply_voice(await self.command("SET_VOICE_SETTINGS", {"mode": {"type": mode_type}}))
            return ActionResult(True, "Push-to-talk" if target else "Voice activity")
        if op in {"input_volume", "output_volume"}:
            limit = 100 if op == "input_volume" else 200
            value = max(0, min(limit, int(float(a.get("value", 100)))))
            key = "input" if op == "input_volume" else "output"
            await self.command("SET_VOICE_SETTINGS", {key: {"volume": value}})
            return ActionResult(True, f"{'Mic' if key == 'input' else 'Output'} volume {value}")
        if op == "join_voice":
            await self.command("SELECT_VOICE_CHANNEL", {"channel_id": str(a["channel_id"]), "force": True})
            self.state["channel_id"] = str(a["channel_id"])
            self.changed()
            return ActionResult(True, "Joined voice channel")
        if op == "leave_voice":
            await self.command("SELECT_VOICE_CHANNEL", {"channel_id": None})
            self.state["channel_id"] = None
            self.changed()
            return ActionResult(True, "Left voice channel")
        return ActionResult(False, f"Unsupported Discord action {op}")

    def describe_extra(self) -> Dict[str, Any]:
        return {"signed_in_as": self.user if self.connected else ""}
