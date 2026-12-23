"""Runs the pads' own actions. App actions go to the integrations.

DummyDeck never presses keys or types into other apps: it only controls apps it has an integration for.
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from typing import Any, Dict, Optional

log = logging.getLogger("dummydeck.actions")

MAX_MULTI_DEPTH = 4
USER_AGENT = "DummyDeck"


@dataclass
class ActionResult:
    ok: bool
    message: str
    switch_profile_id: Optional[str] = None
    # Page navigation the server resolves per phone: "open" (into a folder), "next", "prev", "back", "home".
    nav: Optional[str] = None
    image: Optional[bytes] = None  # a new picture for the pad that ran this


# --------------------------------------------------------------------------- executor


class ActionExecutor:
    def __init__(self, allow_shell: bool = False, integrations: Any = None) -> None:
        self.allow_shell = allow_shell
        self.integrations = integrations  # IntegrationManager, for app action types

    async def execute(self, action: Dict[str, Any], _depth: int = 0) -> ActionResult:
        action_type = str(action.get("type", "")).strip().lower()
        value = action.get("value", "")

        try:
            if action_type == "url":
                return await asyncio.to_thread(self._exec_url, str(value))
            if action_type == "webhook":
                return await asyncio.to_thread(self._exec_webhook, action)
            if action_type == "shell":
                return await asyncio.to_thread(self._exec_shell, str(value))
            if action_type == "none":
                if action.get("was"):
                    return ActionResult(False, f"DummyDeck no longer presses keys ({action['was']}). Choose another action")
                return ActionResult(False, "Choose an action for this pad")
            if action_type == "delay":
                ms = max(0, min(int(value or 0), 30000))
                await asyncio.sleep(ms / 1000.0)
                return ActionResult(True, f"Waited {ms}ms")
            if action_type == "page":
                to = str(action.get("to", "") or "").strip().lower()
                if to:
                    labels = {"next": "Next page", "prev": "Previous page", "back": "Back", "home": "Home page"}
                    return ActionResult(True, labels.get(to, to), nav=to)
                target = str(value).strip()
                if not target:
                    return ActionResult(False, "Missing target page")
                return ActionResult(True, f"Switched to page '{target}'", switch_profile_id=target)
            if action_type == "folder":
                target = str(value).strip()
                if not target:
                    return ActionResult(False, "Missing folder")
                return ActionResult(True, "Opened folder", switch_profile_id=target, nav="open")
            if action_type == "cycle":
                # The server runs one step per press (it knows which); run directly, do the first step.
                steps = action.get("steps") or []
                if not steps:
                    return ActionResult(False, "Cycle has no steps")
                return await self.execute(steps[0].get("action", {}), _depth + 1)
            if action_type == "multi":
                if _depth >= MAX_MULTI_DEPTH:
                    return ActionResult(False, "Multi actions nested too deeply")
                steps = action.get("steps", [])
                if not isinstance(steps, list) or not steps:
                    return ActionResult(False, "Multi action has no steps")
                last_switch, last_nav, image = None, None, None
                skipped = []
                for i, step in enumerate(steps, 1):
                    res = await self.execute(step, _depth + 1)
                    if res.switch_profile_id or res.nav:
                        last_switch, last_nav = res.switch_profile_id, res.nav
                    image = res.image or image
                    if not res.ok and step.get("optional"):
                        skipped.append(f"step {i} failed: {res.message}")
                    elif not res.ok:
                        return ActionResult(False, f"Step {i} failed: {res.message}", last_switch, last_nav)
                message = f"Ran {len(steps)} steps" + (f" ({'; '.join(skipped)})" if skipped else "")
                return ActionResult(True, message, switch_profile_id=last_switch, nav=last_nav, image=image)
            if self.integrations is not None and self.integrations.handles(action_type):
                return await self.integrations.execute(action)
            return ActionResult(False, f"Unsupported action type: {action_type or '(none)'}")
        except ValueError as exc:  # bad configuration
            log.warning("Action %s rejected: %s", action_type, exc)
            return ActionResult(False, str(exc))
        except Exception as exc:
            log.exception("Action execution failed for %s", action_type)
            return ActionResult(False, str(exc) or exc.__class__.__name__)

    # ---- url / webhook

    def _exec_url(self, url: str) -> ActionResult:
        parsed = urllib.parse.urlparse(url.strip())
        if parsed.scheme not in {"http", "https"}:
            return ActionResult(False, "Only http:// and https:// URLs are allowed")
        if not webbrowser.open(url.strip()):
            return ActionResult(False, "No web browser available")
        return ActionResult(True, f"Opened {parsed.netloc}")

    def _exec_webhook(self, action: Dict[str, Any]) -> ActionResult:
        url = str(action.get("url") or action.get("value") or "").strip()
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return ActionResult(False, "Webhook requires an http:// or https:// URL")

        method = str(action.get("method", "POST")).upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            method = "POST"

        headers = {"User-Agent": USER_AGENT}
        body_raw = action.get("body")
        data = None
        if body_raw is not None and method != "GET":
            if isinstance(body_raw, (dict, list)):
                data = json.dumps(body_raw).encode("utf-8")
                headers["Content-Type"] = "application/json"
            elif str(body_raw).strip():
                text = str(body_raw)
                data = text.encode("utf-8")
                try:
                    json.loads(text)
                    headers["Content-Type"] = "application/json"
                except ValueError:
                    headers["Content-Type"] = "text/plain; charset=utf-8"
        extra = action.get("headers") or {}
        if isinstance(extra, dict):
            for k, v in extra.items():
                headers[str(k)] = str(v)

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return ActionResult(True, f"{method} {parsed.netloc} -> HTTP {resp.status}")
        except urllib.error.HTTPError as exc:
            return ActionResult(False, f"{method} {parsed.netloc} -> HTTP {exc.code}")
        except urllib.error.URLError as exc:
            return ActionResult(False, f"Webhook unreachable: {exc.reason}")
        except TimeoutError:
            return ActionResult(False, "Webhook timed out")

    # ---- shell

    def _exec_shell(self, command: str) -> ActionResult:
        if not self.allow_shell:
            return ActionResult(False, "Shell actions are disabled. Restart the server with --allow-shell.")
        cmd = command.strip()
        if not cmd:
            return ActionResult(False, "Empty shell command")
        try:
            proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            return ActionResult(False, "Command timed out after 10s")
        if proc.returncode == 0:
            return ActionResult(True, "Command exited 0")
        err = (proc.stderr or proc.stdout).strip()[:120]
        return ActionResult(False, f"Exit {proc.returncode}: {err}")
