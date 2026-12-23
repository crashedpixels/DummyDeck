"""OBS Studio via obs-websocket v5 (built into OBS 28+, Tools > WebSocket Server Settings)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import time
from typing import Any, Dict, List, Optional

import wsproto
from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, WsRequester, mode_target

# Event subscription bits: Scenes(4) | Inputs(8) | Filters(32) | Outputs(64) | SceneItems(128)
EVENT_SUBS = 4 | 8 | 32 | 64 | 128
MEDIA_ACTIONS = {"play": "RESTART", "stop": "STOP", "pause": "PAUSE", "continue": "PLAY"}


def obs_auth(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()


class OBSIntegration(Integration):
    name = "obs"
    title = "OBS Studio"
    description = "Scenes, sources, sound, filters, media, text, recording and streaming. In OBS: Tools > WebSocket Server Settings > Enable."
    fields = [
        Field("host", "Host", "127.0.0.1"),
        Field("port", "Port", 4455, "number"),
        Field("password", "Password", "", "password", "Shown in OBS under Tools > WebSocket Server Settings > Show Connect Info"),
    ]
    ops = {
        "scene": Op("Switch scene", [Param("scene", "Scene", options="scenes")], stateful=True),
        "mute": Op("Mute audio source", [Param("input", "Audio source", options="inputs"), MODE_PARAM], stateful=True),
        "source": Op(
            "Show/hide source",
            [Param("scene", "Scene", options="scenes"), Param("source", "Source", options="sources"), MODE_PARAM],
            stateful=True,
        ),
        "filter": Op(
            "Filter on/off",
            [Param("source", "Source or scene", options="filtered"), Param("filter", "Filter", options="filters"), MODE_PARAM],
            stateful=True,
        ),
        "volume": Op("Set volume", [Param("input", "Audio source", options="inputs"), Param("db", "Volume in dB (0 = full, -20 = quieter)", kind="number", default=0)]),
        "media": Op("Play media source", [Param("input", "Media source", options="media"), Param("media", "Do", choices=list(MEDIA_ACTIONS), default="play")]),
        "text": Op("Change text source", [Param("input", "Text source", options="texts"), Param("text", "Text (empty: clear it)", optional=True)]),
        "screenshot": Op("Save a screenshot of the scene"),
        "record": Op("Recording", [MODE_PARAM], stateful=True),
        "record_pause": Op("Pause recording", [MODE_PARAM], stateful=True),
        "chapter": Op("Chapter mark in the recording", [Param("chapter", "Name", optional=True)]),
        "stream": Op("Streaming", [MODE_PARAM], stateful=True),
        "replay": Op("Replay buffer", [MODE_PARAM], stateful=True),
        "replay_save": Op("Save replay"),
        "virtualcam": Op("Virtual camera", [MODE_PARAM], stateful=True),
        "studio_transition": Op("Studio mode: transition"),
    }

    live = {"scene": "OBS scene"}
    triggers = {"stream": "Streaming in OBS", "record": "Recording in OBS", "virtualcam": "Virtual camera on in OBS"}

    def live_value(self, token: str) -> Optional[str]:
        return self.state.get("scene")

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.ws: Optional[wsproto.WebSocketConnection] = None
        self.req = WsRequester()

    async def cleanup(self) -> None:
        self.req.fail_all(ConnectionError("OBS disconnected"))
        if self.ws is not None:
            await self.ws.close()
            self.ws = None

    async def request(self, request_type: str, data: Optional[Dict[str, Any]] = None, check: bool = True) -> Dict[str, Any]:
        if self.ws is None:
            raise IntegrationError("not connected")
        rid = self.next_id()
        fut = self.req.expect(rid)
        msg: Dict[str, Any] = {"op": 6, "d": {"requestType": request_type, "requestId": rid}}
        if data:
            msg["d"]["requestData"] = data
        await self.ws.send_json(msg)
        resp = await asyncio.wait_for(fut, 5)
        status = resp.get("requestStatus", {})
        if check and not status.get("result"):
            raise IntegrationError(status.get("comment") or f"{request_type} failed (code {status.get('code')})")
        return resp.get("responseData") or {}

    async def session(self) -> None:
        url = f"ws://{self.settings['host']}:{int(self.settings['port'])}"
        self.ws = await wsproto.connect(url)
        hello = await asyncio.wait_for(self.ws.recv_json(), 5)
        if hello.get("op") != 0:
            raise IntegrationError("Unexpected first message from OBS")
        identify: Dict[str, Any] = {"rpcVersion": 1, "eventSubscriptions": EVENT_SUBS}
        auth = hello.get("d", {}).get("authentication")
        if auth:
            if not self.settings.get("password"):
                raise IntegrationError("OBS asks for a password; enter it in DummyDeck's Integrations")
            identify["authentication"] = obs_auth(self.settings["password"], auth["salt"], auth["challenge"])
        await self.ws.send_json({"op": 1, "d": identify})
        try:
            msg = await asyncio.wait_for(self.ws.recv_json(), 5)
        except wsproto.WebSocketClosed as exc:
            if "4009" in str(exc):
                raise IntegrationError("Wrong OBS WebSocket password") from None
            raise
        if msg.get("op") != 2:
            raise IntegrationError("OBS did not accept the connection")

        reader = asyncio.get_running_loop().create_task(self._read_loop())
        try:
            await self._load_state()
            self.set_status("connected")
            await reader
        finally:
            reader.cancel()

    async def _read_loop(self) -> None:
        assert self.ws is not None
        while True:
            msg = await self.ws.recv_json()
            op, d = msg.get("op"), msg.get("d") or {}
            if op == 7:
                self.req.resolve(d.get("requestId"), d)
            elif op == 5:
                self._on_event(d.get("eventType", ""), d.get("eventData") or {})

    async def _load_state(self) -> None:
        st: Dict[str, Any] = {"mutes": {}, "items": {}, "filters": {}, "media": [], "texts": []}
        scenes = await self.request("GetSceneList")
        st["scene"] = scenes.get("currentProgramSceneName")
        st["scenes"] = [s.get("sceneName") for s in reversed(scenes.get("scenes", []))]
        inputs = await self.request("GetInputList")
        st["inputs"] = []
        for inp in inputs.get("inputs", []):
            name, kind = inp.get("inputName"), str(inp.get("inputKind") or "")
            if kind.startswith(("ffmpeg_source", "vlc_source")):
                st["media"].append(name)
            elif kind.startswith("text_"):
                st["texts"].append(name)
            try:
                st["mutes"][name] = (await self.request("GetInputMute", {"inputName": name})).get("inputMuted")
                st["inputs"].append(name)  # only inputs that have audio answer GetInputMute
            except IntegrationError:
                pass
        for scene in st["scenes"]:
            items = await self.request("GetSceneItemList", {"sceneName": scene}, check=False)
            for it in items.get("sceneItems", []) or []:
                st["items"][(scene, it.get("sourceName"))] = [it.get("sceneItemId"), it.get("sceneItemEnabled")]
        for source in [*st["scenes"], *(inp.get("inputName") for inp in inputs.get("inputs", []))]:
            filters = await self.request("GetSourceFilterList", {"sourceName": source}, check=False)
            for f in filters.get("filters") or []:
                st["filters"][(source, f.get("filterName"))] = f.get("filterEnabled")
        for key, req in (
            ("record", "GetRecordStatus"),
            ("stream", "GetStreamStatus"),
            ("replay", "GetReplayBufferStatus"),
            ("virtualcam", "GetVirtualCamStatus"),
        ):
            try:
                data = await self.request(req)
                st[key] = bool(data.get("outputActive"))
                if key == "record":
                    st["record_pause"] = bool(data.get("outputPaused"))
            except IntegrationError:
                st[key] = None  # e.g. replay buffer not enabled in OBS settings
        self.state = st
        self.changed()

    def _on_event(self, event: str, d: Dict[str, Any]) -> None:
        st = self.state
        if not st:
            return
        if event == "CurrentProgramSceneChanged":
            st["scene"] = d.get("sceneName")
        elif event == "InputMuteStateChanged":
            st["mutes"][d.get("inputName")] = d.get("inputMuted")
        elif event == "RecordStateChanged":
            st["record"] = bool(d.get("outputActive"))
            if d.get("outputState") == "OBS_WEBSOCKET_OUTPUT_PAUSED":
                st["record_pause"] = True
            elif d.get("outputState") in {"OBS_WEBSOCKET_OUTPUT_RESUMED", "OBS_WEBSOCKET_OUTPUT_STOPPED", "OBS_WEBSOCKET_OUTPUT_STARTED"}:
                st["record_pause"] = False
        elif event == "StreamStateChanged":
            st["stream"] = bool(d.get("outputActive"))
        elif event == "ReplayBufferStateChanged":
            st["replay"] = bool(d.get("outputActive"))
        elif event == "VirtualcamStateChanged":
            st["virtualcam"] = bool(d.get("outputActive"))
        elif event == "SceneItemEnableStateChanged":
            for key, val in st["items"].items():
                if key[0] == d.get("sceneName") and val[0] == d.get("sceneItemId"):
                    val[1] = d.get("sceneItemEnabled")
        elif event == "SourceFilterEnableStateChanged":
            st["filters"][(d.get("sourceName"), d.get("filterName"))] = d.get("filterEnabled")
        elif event in {"SourceFilterCreated", "SourceFilterRemoved", "SourceFilterNameChanged", "SceneListChanged", "InputCreated", "InputRemoved", "InputNameChanged",
                       "SceneItemCreated", "SceneItemRemoved", "SceneNameChanged"}:
            asyncio.get_running_loop().create_task(self._reload())
            return
        else:
            return
        self.changed()

    async def _reload(self) -> None:
        try:
            await self._load_state()
        except Exception:
            self.log.debug("reload failed", exc_info=True)

    # ------------------------------------------------------------------ actions

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        st, op = self.state, action.get("op")
        if not st:
            return None
        if op == "scene":
            return st.get("scene") == action.get("scene")
        if op == "mute":
            return st["mutes"].get(action.get("input"))
        if op == "source":
            item = st["items"].get((action.get("scene"), action.get("source")))
            return None if item is None else bool(item[1])
        if op == "filter":
            return st["filters"].get((action.get("source"), action.get("filter")))
        if op in {"record", "record_pause", "stream", "replay", "virtualcam"}:
            return st.get(op)
        return None

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        st = self.state
        mode = str(a.get("mode", "toggle"))
        if op == "scene":
            await self.request("SetCurrentProgramScene", {"sceneName": a["scene"]})
            return ActionResult(True, f"Scene: {a['scene']}")
        if op == "mute":
            target = mode_target(mode, st.get("mutes", {}).get(a["input"]))
            await self.request("SetInputMute", {"inputName": a["input"], "inputMuted": target})
            return ActionResult(True, f"{a['input']} {'muted' if target else 'unmuted'}")
        if op == "source":
            key = (a["scene"], a["source"])
            item = st.get("items", {}).get(key)
            if item is None:
                data = await self.request("GetSceneItemId", {"sceneName": a["scene"], "sourceName": a["source"]})
                enabled = (await self.request(
                    "GetSceneItemEnabled", {"sceneName": a["scene"], "sceneItemId": data["sceneItemId"]}
                )).get("sceneItemEnabled")
                item = [data["sceneItemId"], enabled]
            target = mode_target(mode, item[1])
            await self.request(
                "SetSceneItemEnabled",
                {"sceneName": a["scene"], "sceneItemId": item[0], "sceneItemEnabled": target},
            )
            return ActionResult(True, f"{a['source']} {'shown' if target else 'hidden'}")
        if op == "filter":
            key = (a["source"], a["filter"])
            if key not in st.get("filters", {}):
                return ActionResult(False, f"OBS: '{key[0]}' has no filter '{key[1]}'")
            target = mode_target(mode, st["filters"][key])
            await self.request("SetSourceFilterEnabled", {"sourceName": key[0], "filterName": key[1], "filterEnabled": target})
            return ActionResult(True, f"{key[1]} {'on' if target else 'off'}")
        if op == "volume":
            db = max(-100.0, min(26.0, float(a.get("db", 0))))  # OBS's own limits
            await self.request("SetInputVolume", {"inputName": a["input"], "inputVolumeDb": db})
            return ActionResult(True, f"{a['input']}: {db:g} dB")
        if op == "media":
            verb = str(a.get("media", "play"))
            if verb not in MEDIA_ACTIONS:
                raise IntegrationError(f"unknown media action '{verb}'")
            await self.request("TriggerMediaInputAction", {"inputName": a["input"], "mediaAction": f"OBS_WEBSOCKET_MEDIA_INPUT_ACTION_{MEDIA_ACTIONS[verb]}"})
            return ActionResult(True, f"{a['input']}: {verb}")
        if op == "text":
            await self.request("SetInputSettings", {"inputName": a["input"], "inputSettings": {"text": str(a.get("text") or "")}, "overlay": True})
            return ActionResult(True, f"{a['input']} changed")
        if op == "screenshot":
            folder = (await self.request("GetRecordDirectory"))["recordDirectory"]
            path = f"{folder.rstrip('/')}/Screenshot {time.strftime('%Y-%m-%d %H-%M-%S')}.png"
            await self.request("SaveSourceScreenshot", {"sourceName": st["scene"], "imageFormat": "png", "imageFilePath": path})
            return ActionResult(True, f"Saved in {folder}")
        if op == "chapter":
            name = str(a.get("chapter") or "").strip()
            try:
                await self.request("CreateRecordChapter", {"chapterName": name} if name else None)
            except IntegrationError as exc:
                raise IntegrationError(f"no chapter marked. It needs OBS 30.2 or newer, recording as Hybrid MP4 ({exc})") from None
            return ActionResult(True, "Chapter marked")
        outputs = {
            "record": ("StartRecord", "StopRecord", "Recording"),
            "record_pause": ("PauseRecord", "ResumeRecord", "Recording pause"),
            "stream": ("StartStream", "StopStream", "Stream"),
            "replay": ("StartReplayBuffer", "StopReplayBuffer", "Replay buffer"),
            "virtualcam": ("StartVirtualCam", "StopVirtualCam", "Virtual camera"),
        }
        if op in outputs:
            start, stop, label = outputs[op]
            target = mode_target(mode, st.get(op))
            if st.get(op) is not None and target == st.get(op):
                return ActionResult(True, f"{label} already {'on' if target else 'off'}")
            await self.request(start if target else stop)
            return ActionResult(True, f"{label} {'started' if target else 'stopped'}" if op != "record_pause"
                                else f"Recording {'paused' if target else 'resumed'}")
        if op == "replay_save":
            await self.request("SaveReplayBuffer")
            return ActionResult(True, "Replay saved")
        if op == "studio_transition":
            await self.request("TriggerStudioModeTransition")
            return ActionResult(True, "Transitioned")
        return ActionResult(False, f"Unsupported OBS action {op}")

    async def options(self) -> Dict[str, List[str]]:
        st = self.state or {}
        sources = sorted({src for (_scene, src) in st.get("items", {})})
        return {"scenes": st.get("scenes", []), "inputs": st.get("inputs", []), "sources": sources,
                "media": st.get("media", []), "texts": st.get("texts", []),
                "filtered": sorted({source for source, _ in st.get("filters", {})}),
                "filters": sorted({name for _, name in st.get("filters", {})})}
