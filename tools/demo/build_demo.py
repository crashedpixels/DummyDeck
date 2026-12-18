#!/usr/bin/env python3
"""Build a self-contained, clickable demo of Config Studio (no server needed).

    python3 tools/demo/build_demo.py [output.html]

The demo is the real desktop/static/index.html with an in-page stand-in backend
(demo_backend.js). Integration descriptions come from the real integration code,
so the demo always matches what the server would show.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))

from integrations import IntegrationManager  # noqa: E402

# Sample state for the demo: which apps look connected, and with what settings.
DEMO_STATUS = {
    "obs": ("connected", "", {"password": "x"}, {}),
    "dummytuber": ("connected", "", {}, {}),
    "twitch": ("connected", "Signed in as crashdummy", {"client_id": "a1b2c3d4e5"}, {"signed_in_as": "crashdummy"}),
    "discord": ("connected", "Signed in as crashdummy", {"client_id": "1188000000000000000", "client_secret": "x"}, {"signed_in_as": "crashdummy"}),
    "vts": ("disconnected", "Not running (connection refused)", {}, {}),
}


def integrations_json() -> list:
    mgr = IntegrationManager({}, save=lambda _d: None)
    out = []
    for name, inst in mgr.instances.items():
        status, message, settings, extra = DEMO_STATUS.get(name, ("disabled", "", {}, {}))
        inst.enabled = status != "disabled"
        inst.settings.update(settings)
        d = inst.describe()
        d.update(status=status, status_message=message, extra=extra)
        out.append(d)
    return out


def build(out_path: Path) -> None:
    page = (ROOT / "desktop/static/index.html").read_text(encoding="utf-8")
    profiles = json.loads((ROOT / "desktop/profiles.json").read_text(encoding="utf-8"))
    backend = (Path(__file__).parent / "demo_backend.js").read_text(encoding="utf-8")
    backend = backend.replace("__INTEGRATIONS__", json.dumps(integrations_json(), ensure_ascii=False))
    backend = backend.replace("__PROFILES__", json.dumps(profiles, ensure_ascii=False))
    banner = (
        '<div style="position:fixed;left:16px;bottom:18px;z-index:40;font-size:13px;color:#9a9fa7;'
        'background:#16181b;border:1px solid #2b3036;border-radius:999px;padding:8px 14px">'
        "Demo with sample data: buttons and apps are simulated</div>"
    )
    marker = "<script>\n{\nconst PIN_KEY"
    assert marker in page, "Studio script marker not found"
    page = page.replace(marker, f"{banner}\n<script>\n{backend}\n</script>\n{marker}", 1)
    page = page.replace("<title>DummyDeck Config Studio</title>", "<title>DummyDeck Studio demo</title>", 1)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page, encoding="utf-8")
    print(f"wrote {out_path} ({len(page) // 1024} KB)")


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist/demo/index.html")
