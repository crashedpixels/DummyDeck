"""YouTube Live through the YouTube Data API, signed in with a code (Google's flow for TVs and similar devices).

Google gives each project 10,000 "units" of requests a day. Following a stream uses roughly 1,500 an hour with
Super Chats and members, and 240 without.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Dict, List, Optional

from actions import ActionResult

from .base import Field, IntegrationError, Op, Param
from .signin import CodeSignIn, split_answers, uptime

POLL_SECONDS = 30
IDLE_SECONDS = 60
CHAT_SECONDS = 15
LIGHT_SECONDS = 10  # how long the pads light up for an event
GIFTS = {"superChatEvent": "superchat", "superStickerEvent": "superchat", "giftEvent": "superchat",
         "newSponsorEvent": "member", "memberMilestoneChatEvent": "member", "membershipGiftingEvent": "member"}


class YouTubeIntegration(CodeSignIn):
    name = "youtube"
    title = "YouTube"
    description = "Go live, chat, title, polls, ads, viewers, Super Chats and members. Needs your own free Google project (see the setup guide) and a one-time sign-in."
    fields = [
        Field("client_id", "Client ID", "", "text", "From console.cloud.google.com, type: TVs and Limited Input devices"),
        Field("client_secret", "Client secret", "", "password", "Shown next to the Client ID"),
        Field("follow_chat", "Follow Super Chats and members", True, "checkbox", "Uses most of Google's daily request limit: about 6 hours of streaming a day"),
    ]
    required = ["client_id", "client_secret"]
    ops = {
        "chat": Op("Send chat message", [Param("message", "Message")]),
        "title": Op("Set stream title", [Param("title", "Title")]),
        "start": Op("Go live (your next scheduled stream)"),
        "end": Op("End stream"),
        "ad": Op("Run ad (monetized channels)", [Param("length", "Length (seconds)", choices=["30", "60", "90", "120"], default="60")]),
        "poll": Op("Start poll in chat", [Param("title", "Question"), Param("choices", "2-4 answers, separated by /", default="Yes / No")]),
        "poll_end": Op("End poll"),
        "live": Op("On-air light (shows when live)", stateful=True),
        "superchat": Op("Super Chat light (10 seconds)", stateful=True),
        "member": Op("New member light (10 seconds)", stateful=True),
    }
    live = {"ytviewers": "YouTube viewers", "ytlikes": "Likes on the stream", "ytuptime": "Time live on YouTube"}
    triggers = {"live": "Live on YouTube", "superchat": "Super Chat or Sticker on YouTube", "member": "New or gifted YouTube membership"}

    SERVICE = "YouTube"
    DEVICE_URL = "https://oauth2.googleapis.com/device/code"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    REVOKE_URL = "https://oauth2.googleapis.com/revoke"
    API_URL = "https://www.googleapis.com/youtube/v3"
    SCOPES = ["https://www.googleapis.com/auth/youtube"]
    VERIFY_URL = "https://www.google.com/device"
    REVOKES = "refresh_token"
    EXPIRED_HINT = "press Sign in again. If this happens every week, set your Google project to \"In production\""

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._broadcast: Optional[Dict[str, Any]] = None  # the one that's live
        self._poll_id = ""
        self._lights: Dict[str, asyncio.TimerHandle] = {}

    async def cleanup(self) -> None:
        for timer in self._lights.values():
            timer.cancel()
        self._lights = {}
        self._broadcast, self._poll_id = None, ""

    @staticmethod
    def _err(data: Any) -> str:
        return re.sub(r"<[^>]*>", "", CodeSignIn._err(data))  # Google puts links in some messages

    async def api(self, method: str, path: str, query: Optional[Dict[str, Any]] = None, body: Any = None) -> Any:
        return await self.call_api(method, self.API_URL + path, query, body) or {}

    async def session(self) -> None:
        rows = (await self.api("GET", "/channels", {"part": "snippet", "mine": "true"})).get("items") or []
        if not rows:
            raise IntegrationError("this Google account has no YouTube channel")
        self.login_name = rows[0]["snippet"]["title"]
        self.state = {"live": False}
        await self._look()
        self.set_status("connected", f"Signed in as {self.login_name}")
        self.changed()
        chat, page, next_look, next_chat = "", "", 0.0, 0.0
        while True:
            now = time.monotonic()
            if now >= next_look:
                await self._look()
                next_look = now + (POLL_SECONDS if self._broadcast else IDLE_SECONDS)
            wanted = self._chat_id() if self.settings.get("follow_chat") else ""
            if wanted != chat:
                chat, page, next_chat = wanted, "", 0.0
            if chat and now >= next_chat:
                try:
                    page, wait = await self._read_chat(chat, page)
                except IntegrationError as exc:  # e.g. chat is switched off: the rest still works
                    self.log.info("chat: %s", exc)
                    page, wait = "", 120.0
                next_chat = now + max(CHAT_SECONDS, wait)
            await asyncio.sleep(1)

    def _chat_id(self) -> str:
        return str(((self._broadcast or {}).get("snippet") or {}).get("liveChatId") or "")

    async def _broadcasts(self, status: str) -> List[Dict[str, Any]]:
        return (await self.api("GET", "/liveBroadcasts", {"part": "snippet,status", "broadcastStatus": status, "maxResults": 10})).get("items") or []

    async def _look(self) -> None:
        """What's live now."""
        active = await self._broadcasts("active")
        self._broadcast = active[0] if active else None
        new = {"live": bool(active), "superchat": self.state.get("superchat", False), "member": self.state.get("member", False)}
        if active:
            videos = await self.api("GET", "/videos", {"part": "liveStreamingDetails,statistics", "id": active[0]["id"]})
            video = (videos.get("items") or [{}])[0]
            details = video.get("liveStreamingDetails") or {}
            new.update(ytviewers=details.get("concurrentViewers"), ytlikes=(video.get("statistics") or {}).get("likeCount"),
                       ytuptime=uptime(details.get("actualStartTime")))
        if new != self.state:
            self.state = new
            self.changed()

    async def _read_chat(self, chat: str, page: str) -> tuple:
        query = {"liveChatId": chat, "part": "snippet", "maxResults": 2000}
        if page:
            query["pageToken"] = page
        data = await self.api("GET", "/liveChat/messages", query)
        if page:  # the first answer is what was said before
            for item in data.get("items") or []:
                light = GIFTS.get(str((item.get("snippet") or {}).get("type")))
                if light:
                    self._light_up(light)
        return data.get("nextPageToken") or "", float(data.get("pollingIntervalMillis") or 0) / 1000

    def _light_up(self, light: str) -> None:
        def off() -> None:
            self.state[light] = False
            self.changed()

        if light in self._lights:
            self._lights[light].cancel()
        self._lights[light] = asyncio.get_running_loop().call_later(LIGHT_SECONDS, off)
        self.state[light] = True
        self.changed()

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        op = action.get("op")
        return bool(self.state.get(op)) if op in self.triggers and self.state else None

    def live_value(self, token: str) -> Optional[str]:
        value = self.state.get(token)
        return None if value is None else str(value)

    async def _current(self) -> Dict[str, Any]:
        if self._broadcast is None:
            await self._look()
        if self._broadcast is None:
            raise IntegrationError("you aren't live")
        return self._broadcast

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        if op in self.triggers:
            return ActionResult(True, "Live" if self.state.get("live") else "Offline") if op == "live" else ActionResult(True, "This pad only lights up")
        if op == "start":
            return await self._go_live()
        if op == "title":
            broadcast = self._broadcast or await self._next()
            old = broadcast["snippet"]
            # YouTube clears what an update leaves out
            snippet = {k: old[k] for k in ("description", "scheduledStartTime", "scheduledEndTime") if old.get(k)}
            snippet["title"] = str(a["title"])[:100]
            await self.api("PUT", "/liveBroadcasts", {"part": "snippet"}, {"id": broadcast["id"], "snippet": snippet})
            old["title"] = snippet["title"]
            return ActionResult(True, "Title updated")
        broadcast = await self._current()
        if op == "end":
            await self.api("POST", "/liveBroadcasts/transition", {"broadcastStatus": "complete", "id": broadcast["id"], "part": "status"})
            await self._look()
            return ActionResult(True, "Stream ended")
        if op == "ad":
            await self.api("POST", "/liveBroadcasts/cuepoint", {"id": broadcast["id"]}, {"cueType": "cueTypeAd", "durationSecs": int(a.get("length", 60))})
            return ActionResult(True, "Ad started")
        chat = self._chat_id()
        if not chat:
            raise IntegrationError("this stream has no live chat")
        if op == "chat":
            await self._say(chat, {"type": "textMessageEvent", "textMessageDetails": {"messageText": str(a["message"])[:200]}})
            return ActionResult(True, "Chat message sent")
        if op == "poll":
            options = [{"optionText": c} for c in split_answers(a.get("choices"), "Yes / No", 4, 35)]
            made = await self._say(chat, {"type": "pollEvent", "pollDetails": {"metadata": {"questionText": str(a["title"])[:100], "options": options}}})
            self._poll_id = str(made.get("id") or "")
            return ActionResult(True, "Poll started")
        if op == "poll_end":
            if not self._poll_id:
                data = await self.api("GET", "/liveChat/messages", {"liveChatId": chat, "part": "snippet", "maxResults": 200})
                self._poll_id = str((data.get("activePollItem") or {}).get("id") or "")
            if not self._poll_id:
                raise IntegrationError("no poll is running")
            poll, self._poll_id = self._poll_id, ""
            await self.api("POST", "/liveChat/messages/transition", {"id": poll, "status": "closed"})
            return ActionResult(True, "Poll ended")
        return ActionResult(False, f"Unsupported YouTube action {op}")

    async def _say(self, chat: str, snippet: Dict[str, Any]) -> Dict[str, Any]:
        return await self.api("POST", "/liveChat/messages", {"part": "snippet"}, {"snippet": {"liveChatId": chat, **snippet}})

    async def _next(self) -> Dict[str, Any]:
        """The scheduled stream that comes first."""
        rows = await self._broadcasts("upcoming")
        if not rows:
            raise IntegrationError("no stream is scheduled in YouTube Studio")
        return min(rows, key=lambda b: str(b["snippet"].get("scheduledStartTime") or "9"))

    async def _go_live(self) -> ActionResult:
        await self._look()
        if self._broadcast is not None:
            return ActionResult(True, "Already live")
        broadcast = await self._next()
        try:
            await self.api("POST", "/liveBroadcasts/transition", {"broadcastStatus": "live", "id": broadcast["id"], "part": "status"})
        except IntegrationError as exc:
            raise IntegrationError(f"couldn't go live. Start streaming in OBS first, then wait a few seconds ({exc})") from None
        return ActionResult(True, f"Going live: {broadcast['snippet'].get('title', '')}")
