"""The deck and its settings as one file, to keep or to move to another PC.

Passwords, tokens, sign-ins and the PIN are left out, so apps that need them have to be connected again on a new PC.
"""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Any, Dict, Set

if TYPE_CHECKING:
    from dummydeck_server import DummyDeckServer

MAX_BYTES = 64 * 1024 * 1024


def _images(value: Any) -> Set[str]:
    """Every picture used by these pages, also by their "on" looks and cycle steps."""
    if isinstance(value, list):
        return set().union(*map(_images, value))
    if isinstance(value, dict):
        own = {value["image"]} if isinstance(value.get("image"), str) else set()
        return own.union(*map(_images, value.values()))
    return set()


def export(server: "DummyDeckServer") -> Dict[str, Any]:
    images = {}
    for name in sorted(_images(server.store.profiles)):
        try:
            images[name] = base64.b64encode((server.images_dir / name).read_bytes()).decode()
        except OSError:
            pass  # deleted by hand; the pad shows its icon
    apps = {}
    for name, inst in server.integrations.instances.items():
        settings = {f.key: inst.settings[f.key] for f in inst.fields if not f.secret and f.key in inst.settings}
        if inst.enabled or settings:
            apps[name] = {"enabled": inst.enabled, "settings": settings}
    return {"app": "DummyDeck", "pages": server.store.profiles, "images": images, "apps": apps,
            "game_rules": server.config.get("game_rules") or [], "triggers": server.config.get("triggers") or []}


async def restore(server: "DummyDeckServer", data: Any) -> None:
    """Replace the deck. ValueError if something is wrong with the file, and then nothing has changed."""
    from dummydeck_server import clean_game_rules, clean_triggers, image_name

    if not isinstance(data, dict) or data.get("app") != "DummyDeck":
        raise ValueError("That isn't a DummyDeck backup")
    pages = server.store.validate_profiles(data.get("pages"))
    rules, triggers = clean_game_rules(data.get("game_rules") or []), clean_triggers(data.get("triggers") or [])
    raw_images, apps = data.get("images") or {}, data.get("apps") or {}
    if not isinstance(raw_images, dict) or not isinstance(apps, dict):
        raise ValueError("That backup is damaged")
    pictures = [base64.b64decode(str(value), validate=True) for value in raw_images.values()]
    for picture in pictures:
        image_name(picture)  # checks its kind and size
    for name, app in apps.items():
        if not isinstance(app, dict) or not isinstance(app.get("settings") or {}, dict):
            raise ValueError("That backup is damaged")
        server.integrations.check_settings(name, app.get("settings") or {})

    for picture in pictures:
        server.save_image(picture)
    server.store.replace_all(pages)
    server.config.update(game_rules=rules, triggers=[t for t in triggers if t["when"]["type"] in server.integrations.instances])
    server.save_config(server.config)
    for name, app in apps.items():
        if name in server.integrations.instances:
            await server.integrations.update(name, app.get("enabled") is True, app.get("settings") or {})
