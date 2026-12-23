"""Twitch via the Helix API, signed in with the device-code flow (no client secret needed).

Setup: register an application at https://dev.twitch.tv/console/apps with
Client Type "Public" and OAuth Redirect URL http://localhost, then paste its
Client ID into DummyDeck and press "Sign in".
"""

from __future__ import annotations

import asyncio
import calendar
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Set

from actions import ActionResult

from .base import MODE_PARAM, Field, Integration, IntegrationError, Op, Param, http_json, mode_target

SCOPES = [
    "clips:edit",
    "channel:manage:broadcast",
    "channel:edit:commercial",
    "channel:manage:raids",
    "user:write:chat",
    "moderator:manage:shoutouts",
    "moderator:manage:chat_settings",
    "channel:manage:polls",
    "channel:manage:predictions",
    "moderator:manage:announcements",
    "moderator:manage:shield_mode",
]
NEEDS = {  # added later: earlier sign-ins lack these
    "poll": "channel:manage:polls",
    "poll_end": "channel:manage:polls",
    "prediction": "channel:manage:predictions",
    "prediction_end": "channel:manage:predictions",
    "announce": "moderator:manage:announcements",
    "shield": "moderator:manage:shield_mode",
}
POLL_SECONDS = 30
CHAT_MODES = {
    "emote_mode": "Emote-only",
    "follower_mode": "Followers-only",
    "slow_mode": "Slow mode",
    "subscriber_mode": "Subscribers-only",
    "unique_chat_mode": "Unique chat",
}


def uptime(started_at: Any) -> Optional[str]:
    """'2026-01-01T10:00:00Z' -> '1:23' (hours and minutes)"""
    try:
        start = calendar.timegm(time.strptime(str(started_at), "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:
        return None
    minutes = max(0, int(time.time() - start) // 60)
    return f"{minutes // 60}:{minutes % 60:02}"


class TwitchIntegration(Integration):
    name = "twitch"
    title = "Twitch"
    description = "Clips, markers, chat, title/category, ads, raids, shoutouts, chat modes, polls, predictions, announcements and Shield Mode. Needs a free Twitch app (Client ID) and a one-time sign-in."
    fields = [
        Field("client_id", "Client ID", "", "text", "From dev.twitch.tv/console/apps (Client Type: Public)"),
    ]
    required = ["client_id"]
    ops = {
        "clip": Op("Create clip"),
        "marker": Op("Stream marker", [Param("description", "Description", optional=True)]),
        "chat": Op("Send chat message", [Param("message", "Message")]),
        "title": Op("Set stream title", [Param("title", "Title")]),
        "category": Op("Set category", [Param("category", "Category (game name)")]),
        "category_game": Op("Set category to the running game", [Param("fallback", "When no game runs", default="Just Chatting", optional=True)]),
        "ad": Op("Run ad", [Param("length", "Length (seconds)", choices=["30", "60", "90", "120", "150", "180"], default="30")]),
        "raid": Op("Raid", [Param("channel", "Channel to raid")]),
        "shoutout": Op("Shoutout", [Param("channel", "Channel")]),
        "chat_mode": Op("Chat mode", [Param("chat_mode", "Mode", choices=list(CHAT_MODES), default="emote_mode"), MODE_PARAM], stateful=True),
        "announce": Op("Highlighted announcement in chat", [
            Param("message", "Message"), Param("color", "Color", choices=["primary", "blue", "green", "orange", "purple"], default="primary")]),
        "poll": Op("Start poll (Affiliate/Partner)", [
            Param("title", "Question"), Param("choices", "2-5 answers, separated by /", default="Yes / No"),
            Param("seconds", "Seconds (15-1800)", kind="number", default=60)]),
        "poll_end": Op("End poll now"),
        "prediction": Op("Start prediction (Affiliate/Partner)", [
            Param("title", "Question"), Param("choices", "2-10 outcomes, separated by /", default="Win / Lose"),
            Param("seconds", "Seconds to vote (30-1800)", kind="number", default=120)]),
        "prediction_end": Op("End prediction", [
            Param("result", "Result", choices=["outcome 1", "outcome 2", "stop voting", "cancel and refund"], default="outcome 1")]),
        "shield": Op("Shield Mode", [MODE_PARAM], stateful=True),
        "live": Op("On-air light (shows when live)", stateful=True),
    }

    live = {"viewers": "Twitch viewers", "uptime": "Time live on Twitch"}
    triggers = {"live": "Live on Twitch"}

    AUTH_URL = "https://id.twitch.tv/oauth2"
    API_URL = "https://api.twitch.tv/helix"

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.user_id = ""
        self.login_name = ""
        self.expires_at = 0.0
        self.scopes: List[str] = []
        self.device: Optional[Dict[str, Any]] = None
        self._login_task: Optional[asyncio.Task] = None

    def missing_settings(self) -> List[str]:
        missing = super().missing_settings()
        if not self.settings.get("access_token"):
            missing.append("Twitch sign-in (press Sign in)")
        return missing

    # ------------------------------------------------------------------ auth

    async def login(self) -> Dict[str, Any]:
        if not self.settings.get("client_id"):
            raise IntegrationError("Enter your Twitch Client ID and save first")
        status, data = await asyncio.to_thread(
            http_json, "POST", f"{self.AUTH_URL}/device", None, None,
            {"client_id": self.settings["client_id"], "scopes": " ".join(SCOPES)},
        )
        if status != 200 or not isinstance(data, dict):
            raise IntegrationError(f"Twitch refused the sign-in request: {self._err(data)}")
        self.device = {
            "user_code": data["user_code"],
            "verification_uri": data.get("verification_uri", "https://www.twitch.tv/activate"),
            "expires_at": time.time() + int(data.get("expires_in", 1800)),
        }
        if self._login_task is not None:
            self._login_task.cancel()
        self._login_task = asyncio.get_running_loop().create_task(
            self._poll_device(data["device_code"], int(data.get("interval", 5)))
        )
        self.set_status("waiting", f"Go to {self.device['verification_uri']} and enter {data['user_code']}")
        return {"user_code": data["user_code"], "verification_uri": self.device["verification_uri"]}

    async def _poll_device(self, device_code: str, interval: int) -> None:
        assert self.device is not None
        while time.time() < self.device["expires_at"]:
            await asyncio.sleep(interval)
            status, data = await asyncio.to_thread(
                http_json, "POST", f"{self.AUTH_URL}/token", None, None,
                {
                    "client_id": self.settings["client_id"],
                    "scopes": " ".join(SCOPES),
                    "device_code": device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
            )
            if status == 200 and isinstance(data, dict) and data.get("access_token"):
                self.device = None
                self.save_settings(access_token=data["access_token"], refresh_token=data.get("refresh_token", ""))
                await self.stop()
                self.start()
                return
            message = self._err(data)
            if "pending" in message.lower():
                continue
            if "slow" in message.lower():
                interval += 5
                continue
            self.device = None
            self.set_status("error", f"Sign-in failed: {message}")
            return
        self.device = None
        self.set_status("needs setup", "Sign-in code expired; press Sign in again")

    async def logout(self) -> None:
        token = self.settings.get("access_token")
        if token:
            await asyncio.to_thread(
                http_json, "POST", f"{self.AUTH_URL}/revoke", None, None,
                {"client_id": self.settings["client_id"], "token": token},
            )
        self.save_settings(access_token="", refresh_token="")
        await self.stop()
        self.start()

    @staticmethod
    def _err(data: Any) -> str:
        if isinstance(data, dict):
            return str(data.get("message") or data.get("error") or data)
        return str(data)

    async def _refresh(self) -> None:
        rt = self.settings.get("refresh_token")
        if not rt:
            raise IntegrationError("Twitch sign-in expired; press Sign in again")
        status, data = await asyncio.to_thread(
            http_json, "POST", f"{self.AUTH_URL}/token", None, None,
            {"client_id": self.settings["client_id"], "grant_type": "refresh_token", "refresh_token": rt},
        )
        if status != 200 or not isinstance(data, dict) or not data.get("access_token"):
            self.save_settings(access_token="", refresh_token="")
            raise IntegrationError("Twitch sign-in expired; press Sign in again")
        self.save_settings(access_token=data["access_token"], refresh_token=data.get("refresh_token", rt))

    async def _validate(self) -> None:
        for attempt in range(2):
            status, data = await asyncio.to_thread(
                http_json, "GET", f"{self.AUTH_URL}/validate", None,
                {"Authorization": f"OAuth {self.settings.get('access_token', '')}"},
            )
            if status == 200 and isinstance(data, dict):
                self.user_id = str(data.get("user_id", ""))
                self.login_name = str(data.get("login", ""))
                self.expires_at = time.time() + int(data.get("expires_in", 3600) or 3600)
                self.scopes = list(data.get("scopes") or [])
                missing = sorted(set(SCOPES) - set(self.scopes))
                if missing:
                    self.log.warning("Twitch token lacks scopes: %s", ", ".join(missing))
                return
            if attempt == 0:
                await self._refresh()
        raise IntegrationError("Twitch rejected the sign-in; press Sign in again")

    async def api(self, method: str, path: str, query: Optional[Dict[str, Any]] = None, body: Any = None) -> Any:
        url = f"{self.API_URL}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self.settings.get('access_token', '')}", "Client-Id": self.settings["client_id"]}
            status, data = await asyncio.to_thread(http_json, method, url, body, headers)
            if status == 401 and attempt == 0:
                await self._refresh()
                continue
            if status >= 400:
                raise IntegrationError(self._err(data))
            return data
        raise IntegrationError("Twitch sign-in expired")

    # ------------------------------------------------------------------ session

    async def session(self) -> None:
        await self._validate()
        self.set_status("connected", f"Signed in as {self.login_name}")
        while True:
            if self.expires_at - time.time() < 300:
                await self._refresh()
                await self._validate()
            await self._poll()
            await asyncio.sleep(POLL_SECONDS)

    async def _poll(self) -> None:
        new: Dict[str, Any] = {}
        streams = await self.api("GET", "/streams", {"user_id": self.user_id})
        rows = (streams or {}).get("data") or []
        new["live"] = bool(rows)
        new["viewers"] = rows[0].get("viewer_count") if rows else None
        new["uptime"] = uptime(rows[0].get("started_at")) if rows else None
        try:
            settings = await self.api("GET", "/chat/settings", {"broadcaster_id": self.user_id, "moderator_id": self.user_id})
            row = ((settings or {}).get("data") or [{}])[0]
            new["chat"] = {k: bool(row.get(k)) for k in CHAT_MODES}
        except IntegrationError:
            new["chat"] = {}
        if NEEDS["shield"] in self.scopes:
            try:
                row = ((await self.api("GET", "/moderation/shield_mode", {"broadcaster_id": self.user_id, "moderator_id": self.user_id}) or {}).get("data") or [{}])[0]
                new["shield"] = row.get("is_active")
            except IntegrationError as exc:
                self.log.debug("shield mode: %s", exc)
        if new != self.state:
            self.state = new
            self.changed()

    def is_active(self, action: Dict[str, Any]) -> Optional[bool]:
        if not self.state:
            return None
        if action.get("op") == "live":
            return self.state.get("live")
        if action.get("op") == "shield":
            return self.state.get("shield")
        if action.get("op") == "chat_mode":
            return self.state.get("chat", {}).get(action.get("chat_mode", "emote_mode"))
        return None

    def live_value(self, token: str) -> Optional[str]:
        value = self.state.get(token)
        return None if value is None else str(value)

    async def _category_for(self, title: str) -> Dict[str, Any]:
        """Twitch's category for a game, whose store title may be a little different."""
        plain = " ".join(re.sub(r"[™®©]", " ", title).split())
        rows = (await self.api("GET", "/games", {"name": plain}) or {}).get("data") or []
        if not rows:
            # Only a category the title starts with, such as "Hades" for "Hades - Deluxe Edition", or the same
            # name written differently. The search also returns unrelated games.
            found = (await self.api("GET", "/search/categories", {"query": plain, "first": 20}) or {}).get("data") or []

            def words(name: str) -> List[str]:
                return re.findall(r"\w+", name.casefold())

            wanted = words(plain)
            rows = sorted((c for c in found if words(c["name"]) and wanted[:len(words(c["name"]))] == words(c["name"])),
                          key=lambda c: -len(words(c["name"])))
        if not rows:
            raise IntegrationError(f"no category called '{plain}'")
        return rows[0]

    async def _user_id(self, login: str) -> str:
        data = await self.api("GET", "/users", {"login": login.strip().lstrip("@").lower()})
        rows = (data or {}).get("data") or []
        if not rows:
            raise IntegrationError(f"no Twitch channel called '{login}'")
        return rows[0]["id"]

    async def _start_vote(self, op: str, a: Dict[str, Any]) -> ActionResult:
        poll = op == "poll"
        most = 5 if poll else 10
        choices = [c.strip()[:25] for c in str(a.get("choices") or ("Yes / No" if poll else "Win / Lose")).split("/") if c.strip()]
        if not 2 <= len(choices) <= most:
            raise ValueError(f"give 2 to {most} answers, separated by /")
        seconds = max(15 if poll else 30, min(1800, int(float(a.get("seconds") or (60 if poll else 120)))))
        body = {"broadcaster_id": self.user_id, "title": str(a["title"])[:60 if poll else 45]}
        rows = [{"title": c} for c in choices]
        if poll:
            await self.api("POST", "/polls", body={**body, "choices": rows, "duration": seconds})
        else:
            await self.api("POST", "/predictions", body={**body, "outcomes": rows, "prediction_window": seconds})
        return ActionResult(True, "Poll started" if poll else "Prediction started")

    async def _current_vote(self, path: str, statuses: Set[str]) -> Dict[str, Any]:
        rows = (await self.api("GET", path, {"broadcaster_id": self.user_id, "first": 1}) or {}).get("data") or []
        if not rows or rows[0].get("status") not in statuses:
            raise IntegrationError(f"no {'poll' if path == '/polls' else 'prediction'} is running")
        return rows[0]

    async def _end_prediction(self, result: str) -> ActionResult:
        running = await self._current_vote("/predictions", {"ACTIVE", "LOCKED"})
        body = {"broadcaster_id": self.user_id, "id": running["id"]}
        if result == "stop voting":
            body["status"] = "LOCKED"
            message = "Voting closed"
        elif result == "cancel and refund":
            body["status"] = "CANCELED"
            message = "Prediction canceled, points refunded"
        elif result in {"outcome 1", "outcome 2"}:
            outcome = running["outcomes"][int(result[-1]) - 1]
            body.update(status="RESOLVED", winning_outcome_id=outcome["id"])
            message = f"Prediction result: {outcome.get('title')}"
        else:
            raise IntegrationError(f"unknown result '{result}'")
        await self.api("PATCH", "/predictions", body=body)
        return ActionResult(True, message)

    async def execute_op(self, op: str, a: Dict[str, Any]) -> ActionResult:
        me = self.user_id
        if op in NEEDS and NEEDS[op] not in self.scopes:
            return ActionResult(False, "Twitch hasn't allowed this yet: in Integrations > Twitch, press Sign out, then Sign in")
        if op == "announce":
            await self.api("POST", "/chat/announcements", {"broadcaster_id": me, "moderator_id": me},
                           {"message": str(a["message"])[:500], "color": a.get("color", "primary")})
            return ActionResult(True, "Announcement sent")
        if op in {"poll", "prediction"}:
            return await self._start_vote(op, a)
        if op == "poll_end":
            running = await self._current_vote("/polls", {"ACTIVE"})
            await self.api("PATCH", "/polls", body={"broadcaster_id": me, "id": running["id"], "status": "TERMINATED"})
            return ActionResult(True, "Poll ended")
        if op == "prediction_end":
            return await self._end_prediction(str(a.get("result", "outcome 1")))
        if op == "shield":
            target = mode_target(str(a.get("mode", "toggle")), self.state.get("shield"))
            await self.api("PUT", "/moderation/shield_mode", {"broadcaster_id": me, "moderator_id": me}, {"is_active": target})
            self.state["shield"] = target
            self.changed()
            return ActionResult(True, f"Shield Mode {'on' if target else 'off'}")
        if op == "clip":
            data = await self.api("POST", "/clips", {"broadcaster_id": me})
            clip = ((data or {}).get("data") or [{}])[0]
            return ActionResult(True, f"Clip created ({clip.get('id', '?')})")
        if op == "marker":
            await self.api("POST", "/streams/markers", body={"user_id": me, "description": str(a.get("description", ""))[:140]})
            return ActionResult(True, "Marker added")
        if op == "chat":
            data = await self.api("POST", "/chat/messages", body={"broadcaster_id": me, "sender_id": me, "message": a["message"]})
            row = ((data or {}).get("data") or [{}])[0]
            if row.get("is_sent") is False:
                reason = (row.get("drop_reason") or {}).get("message", "dropped")
                return ActionResult(False, f"Chat message not sent: {reason}")
            return ActionResult(True, "Chat message sent")
        if op == "title":
            await self.api("PATCH", "/channels", {"broadcaster_id": me}, {"title": a["title"]})
            return ActionResult(True, "Title updated")
        if op == "category":
            games = await self.api("GET", "/games", {"name": a["category"]})
            rows = (games or {}).get("data") or []
            if not rows:
                raise IntegrationError(f"no category called '{a['category']}'")
            await self.api("PATCH", "/channels", {"broadcaster_id": me}, {"game_id": rows[0]["id"]})
            return ActionResult(True, f"Category: {rows[0].get('name')}")
        if op == "category_game":
            title = self.manager.instances["dummylauncher"].running_title() or str(a.get("fallback") or "").strip()
            if not title:
                return ActionResult(True, "No game is running: category unchanged")
            category = await self._category_for(title)
            await self.api("PATCH", "/channels", {"broadcaster_id": me}, {"game_id": category["id"]})
            return ActionResult(True, f"Category: {category['name']}")
        if op == "ad":
            await self.api("POST", "/channels/commercial", body={"broadcaster_id": me, "length": int(a.get("length", 30))})
            return ActionResult(True, "Ad started")
        if op == "raid":
            target = await self._user_id(a["channel"])
            await self.api("POST", "/raids", {"from_broadcaster_id": me, "to_broadcaster_id": target})
            return ActionResult(True, f"Raiding {a['channel']}")
        if op == "shoutout":
            target = await self._user_id(a["channel"])
            await self.api("POST", "/chat/shoutouts", {"from_broadcaster_id": me, "to_broadcaster_id": target, "moderator_id": me})
            return ActionResult(True, f"Shoutout to {a['channel']}")
        if op == "chat_mode":
            key = a.get("chat_mode", "emote_mode")
            if key not in CHAT_MODES:
                raise IntegrationError(f"unknown chat mode '{key}'")
            target = mode_target(str(a.get("mode", "toggle")), self.state.get("chat", {}).get(key))
            await self.api("PATCH", "/chat/settings", {"broadcaster_id": me, "moderator_id": me}, {key: target})
            self.state.setdefault("chat", {})[key] = target
            self.changed()
            return ActionResult(True, f"{CHAT_MODES[key]} {'on' if target else 'off'}")
        if op == "live":
            return ActionResult(True, "Live" if self.state.get("live") else "Offline")
        return ActionResult(False, f"Unsupported Twitch action {op}")

    def describe_extra(self) -> Dict[str, Any]:
        extra: Dict[str, Any] = {"signed_in_as": self.login_name if self.connected else ""}
        if self.device:
            extra.update(user_code=self.device["user_code"], verification_uri=self.device["verification_uri"])
        return extra
