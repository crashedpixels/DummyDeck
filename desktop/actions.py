"""Runs the pads' own actions. App actions go to the integrations.

DummyDeck only controls apps it has an integration for: it never presses keys, runs commands or sends requests
to other addresses.
"""

from __future__ import annotations

import asyncio
import logging
import urllib.parse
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
    def __init__(self, integrations: Any = None) -> None:
        self.integrations = integrations  # IntegrationManager, for app action types

    async def execute(self, action: Dict[str, Any], _depth: int = 0) -> ActionResult:
        action_type = str(action.get("type", "")).strip().lower()
        value = action.get("value", "")

        try:
            if action_type == "url":
                return await asyncio.to_thread(self._exec_url, str(value))
            if action_type == "none":
                if action.get("was"):
                    return ActionResult(False, f"DummyDeck no longer does this: {action['was']}. Choose another action")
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

    def _exec_url(self, url: str) -> ActionResult:
        parsed = urllib.parse.urlparse(url.strip())
        if parsed.scheme not in {"http", "https"}:
            return ActionResult(False, "Only http:// and https:// URLs are allowed")
        if not webbrowser.open(url.strip()):
            return ActionResult(False, "No web browser available")
        return ActionResult(True, f"Opened {parsed.netloc}")
