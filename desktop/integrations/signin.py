"""Signing in with a short code on another page (OAuth's device flow), as Twitch and Google offer it."""

from __future__ import annotations

import asyncio
import calendar
import time
import urllib.parse
from typing import Any, Dict, List, Optional

from .base import Integration, IntegrationError, http_json


class CodeSignIn(Integration):
    """Subclasses fill in the addresses and api_headers(). Tokens are kept in the settings."""

    SERVICE = ""
    DEVICE_URL = TOKEN_URL = REVOKE_URL = ""
    SCOPES: List[str] = []
    SCOPE_KEY = "scope"
    VERIFY_URL = ""  # when the service doesn't say where to enter the code
    REVOKES = "access_token"  # the token to hand back when signing out
    EXPIRED_HINT = "press Sign in again"

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self.login_name = ""
        self.device: Optional[Dict[str, Any]] = None
        self._login_task: Optional[asyncio.Task] = None

    def missing_settings(self) -> List[str]:
        missing = super().missing_settings()
        if not self.settings.get("access_token"):
            missing.append(f"{self.SERVICE} sign-in (press Sign in)")
        return missing

    def client(self, secret: bool = True) -> Dict[str, str]:
        """How this app identifies itself."""
        found = {"client_id": self.settings["client_id"]}
        if secret and self.settings.get("client_secret"):
            found["client_secret"] = self.settings["client_secret"]
        return found

    async def _post(self, url: str, form: Dict[str, str]) -> tuple:
        return await asyncio.to_thread(http_json, "POST", url, None, None, form)

    @staticmethod
    def _err(data: Any) -> str:
        if isinstance(data, dict):
            error = data.get("error")
            if isinstance(error, dict):
                return str(error.get("message") or error)
            return str(data.get("message") or data.get("error_description") or error or data)
        return str(data)

    async def login(self) -> Dict[str, Any]:
        absent = super().missing_settings()
        if absent:
            raise IntegrationError(f"Enter {' and '.join(absent).replace('_', ' ')} and save first")
        scopes = " ".join(self.SCOPES)
        status, data = await self._post(self.DEVICE_URL, {**self.client(secret=False), self.SCOPE_KEY: scopes})
        if status != 200 or not isinstance(data, dict):
            raise IntegrationError(f"{self.SERVICE} refused the sign-in request: {self._err(data)}")
        page = data.get("verification_uri") or data.get("verification_url") or self.VERIFY_URL
        self.device = {"user_code": data["user_code"], "verification_uri": page,
                       "expires_at": time.time() + int(data.get("expires_in", 1800))}
        if self._login_task is not None:
            self._login_task.cancel()
        self._login_task = asyncio.get_running_loop().create_task(self._poll_device(data["device_code"], int(data.get("interval", 5))))
        self.set_status("waiting", f"Go to {page} and enter {data['user_code']}")
        return {"user_code": data["user_code"], "verification_uri": page}

    async def _poll_device(self, device_code: str, interval: int) -> None:
        assert self.device is not None
        while time.time() < self.device["expires_at"]:
            await asyncio.sleep(interval)
            try:
                status, data = await self._post(self.TOKEN_URL, {
                    **self.client(), self.SCOPE_KEY: " ".join(self.SCOPES), "device_code": device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
            except OSError as exc:  # the network may be back for the next question
                self.log.debug("sign-in: %s", exc)
                continue
            if status == 200 and isinstance(data, dict) and data.get("access_token"):
                self.device = None
                self._store_tokens(data)
                await self.stop()
                self.start()
                return
            message = self._err(data)
            code = str(data.get("error") or "") if isinstance(data, dict) else ""
            if "pending" in f"{code} {message}".lower():
                continue
            if "slow" in f"{code} {message}".lower():
                interval += 5
                continue
            self.device = None
            self.set_status("error", f"Sign-in failed: {message}")
            return
        self.device = None
        self.set_status("needs setup", "Sign-in code expired; press Sign in again")

    def _store_tokens(self, data: Dict[str, Any]) -> None:
        self.save_settings(access_token=data["access_token"], refresh_token=data.get("refresh_token") or self.settings.get("refresh_token", ""))

    async def logout(self) -> None:
        token = self.settings.get(self.REVOKES)
        if token and self.REVOKE_URL:
            await self._post(self.REVOKE_URL, {"client_id": self.settings["client_id"], "token": token})
        self.save_settings(access_token="", refresh_token="")
        await self.stop()
        self.start()

    async def _refresh(self) -> None:
        refresh_token = self.settings.get("refresh_token")
        status, data = 0, None
        if refresh_token:
            status, data = await self._post(self.TOKEN_URL, {**self.client(), "grant_type": "refresh_token", "refresh_token": refresh_token})
            if status >= 500:
                raise IntegrationError(f"{self.SERVICE} can't renew the sign-in right now")
        if status != 200 or not isinstance(data, dict) or not data.get("access_token"):
            self.save_settings(access_token="", refresh_token="")
            raise IntegrationError(f"{self.SERVICE} sign-in expired; {self.EXPIRED_HINT}")
        self._store_tokens(data)

    def api_headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.settings.get('access_token', '')}"}

    async def call_api(self, method: str, url: str, query: Optional[Dict[str, Any]] = None, body: Any = None) -> Any:
        if query:
            url += "?" + urllib.parse.urlencode(query)
        for attempt in range(2):
            status, data = await asyncio.to_thread(http_json, method, url, body, self.api_headers())
            if status == 401 and attempt == 0:
                await self._refresh()
                continue
            if status >= 400:
                raise IntegrationError(self._err(data))
            return data
        raise IntegrationError(f"{self.SERVICE} sign-in expired")

    def describe_extra(self) -> Dict[str, Any]:
        extra: Dict[str, Any] = {"signed_in_as": self.login_name if self.connected else ""}
        if self.device:
            extra.update(user_code=self.device["user_code"], verification_uri=self.device["verification_uri"])
        return extra


def split_answers(text: Any, default: str, most: int, length: int) -> List[str]:
    """'Yes / No' -> ['Yes', 'No'], for a poll."""
    answers = [a.strip()[:length] for a in str(text or default).split("/") if a.strip()]
    if not 2 <= len(answers) <= most:
        raise ValueError(f"give 2 to {most} answers, separated by /")
    return answers


def uptime(started_at: Any) -> Optional[str]:
    """'2026-01-01T10:00:00Z' -> '1:23' (hours and minutes)"""
    try:
        start = calendar.timegm(time.strptime(str(started_at)[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None
    minutes = max(0, int(time.time() - start) // 60)
    return f"{minutes // 60}:{minutes % 60:02}"
