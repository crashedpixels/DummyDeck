#!/usr/bin/env python3
"""Build a self-contained, clickable demo of Config Studio (no server needed).

    python3 tools/demo/build_demo.py [output.html] [screenshots_dir]

With screenshots_dir (android/app/build/screenshots, made by ./gradlew testDebugUnitTest),
the demo gets a "Phone app" tab with the real Android renders, saved next to the page as WebP.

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


# A generic artwork for the demo's image pad (an SVG, so no binary files are needed).
DEMO_IMAGE = "data:image/svg+xml;base64," + __import__("base64").b64encode(b"""<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 120 120'>
<defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='#ff7a18'/><stop offset='1' stop-color='#d4145a'/></linearGradient></defs>
<rect width='120' height='120' fill='url(#g)'/><circle cx='60' cy='52' r='26' fill='none' stroke='#fff' stroke-width='7'/>
<path d='M52 39l22 13-22 13z' fill='#fff'/><rect x='18' y='92' width='84' height='8' rx='4' fill='#fff' opacity='.85'/>
<rect x='18' y='92' width='50' height='8' rx='4' fill='#fff'/></svg>""").decode()


PHONE_SHOTS = [
    ("deck_landscape", "Deck in landscape", "Pads size themselves to fit; app pads carry a tag (OBS, TW, DC) and light up with ON while they're on."),
    ("deck_portrait", "Deck in portrait", "Page tabs move to their own row on narrow screens."),
    ("tablet_fit", "Tablet, Fit to screen", "A 10-inch tablet with large pads: all 24 pads of a bigger page on one screen. Chosen per device under the gear button."),
    ("phone_custom", "Phone, custom 3 × 3", "The same kind of page on a phone set to 3 × 3: the rest is one swipe away (see the dots)."),
    ("layout_panel", "Layout settings", "As designed, Fit to screen with a pad size, or your own rows × columns for portrait and landscape."),
    ("pads_images_cycles", "Images, looks and cycles", "A full-bleed image pad, an image as icon, a mic showing its \"Muted\" look while on, a cycle pad on step 2 of 3, and a folder pad."),
    ("folder_open", "Inside a folder", "Folders get a Back button (and the phone's back gesture) and stay out of the page tabs."),
    ("connect", "Pairing", "PCs on the same Wi-Fi are found automatically; enter the PIN once."),
    ("deck_reconnecting", "Wi-Fi dropped", "The deck stays on screen, dimmed, while it reconnects by itself."),
]


def phone_section(shots_dir: Path, out_dir: Path) -> str:
    from PIL import Image

    figures = []
    for name, title, caption in PHONE_SHOTS:
        src = shots_dir / f"{name}.png"
        if not src.exists():
            continue
        img = Image.open(src).convert("RGB")
        img.thumbnail((1400, 1400))
        img.save(out_dir / f"{name}.webp", "WEBP", quality=84)
        wide = img.width > img.height
        figures.append(
            f'<figure class="shot{" wide" if wide else ""}"><img src="{name}.webp" alt="{title}" '
            f'width="{img.width}" height="{img.height}" loading="lazy"><figcaption><b>{title}.</b> {caption}</figcaption></figure>'
        )
    if not figures:
        return ""
    return f"""
<style>
#phone-view{{max-width:1400px;margin:0 auto;padding:22px max(16px,3vw) 80px}}
#phone-view h1{{margin:0;font-size:clamp(26px,3vw,36px);line-height:1.05;font-weight:800;letter-spacing:-.02em}}
#phone-view p.lead{{margin:6px 0 20px;color:var(--muted);max-width:68ch}}
.shots{{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,260px),1fr));gap:20px;align-items:start}}
.shot{{margin:0;background:var(--panel);border:1px solid var(--line);border-radius:20px;padding:12px}}
.shot.wide{{grid-column:1/-1}}
.shot img{{display:block;width:100%;height:auto;border-radius:12px}}
.shot.wide img{{max-width:980px;margin:0 auto}}
.shot:not(.wide) img{{max-width:320px;margin:0 auto}}
.shot figcaption{{color:var(--muted);font-size:14px;margin-top:10px}}
.shot figcaption b{{color:var(--ink)}}
</style>
<section id="phone-view" hidden>
  <h1>Phone app</h1>
  <p class="lead">Real renders of the Android app's own code (Jetpack Compose, drawn by Robolectric), showing the same sample deck.</p>
  <div class="shots">{''.join(figures)}</div>
</section>
<script>
{{
  const nav = document.querySelector(".side-nav");
  const btn = document.createElement("button");
  btn.id = "nav-phone"; btn.className = "nav"; btn.textContent = "Phone app"; btn.setAttribute("role", "tab");
  nav.appendChild(btn);
  const views = ["deck-view", "int-view"];
  const showPhone = (on) => {{
    document.getElementById("phone-view").hidden = !on;
    btn.classList.toggle("on", on);
    if (on) {{
      views.forEach((id) => (document.getElementById(id).hidden = true));
      document.querySelectorAll(".side-nav button:not(#nav-phone)").forEach((b) => b.classList.remove("on"));
    }}
  }};
  btn.onclick = () => {{ history.replaceState(null, "", "#phone"); showPhone(true); }};
  document.getElementById("tabs").addEventListener("click", () => showPhone(false));
  document.getElementById("nav-int").addEventListener("click", () => showPhone(false));
  const fromHash = () => {{ if (location.hash === "#phone" && !document.getElementById("top").hidden) showPhone(true); }};
  addEventListener("hashchange", fromHash); setTimeout(fromHash, 400);
}}
</script>
"""


def with_icons(page: str) -> str:
    """The demo is a single file, so the pad icons go into the page."""
    icons = (ROOT / "desktop/static/icons.js").read_text(encoding="utf-8")
    return page.replace('<script src="icons.js"></script>', f"<script>\n{icons}</script>", 1)


def build(out_path: Path, shots_dir: "Path | None" = None) -> None:
    page = with_icons((ROOT / "desktop/static/index.html").read_text(encoding="utf-8"))
    profiles = json.loads((ROOT / "desktop/profiles.json").read_text(encoding="utf-8"))
    backend = (Path(__file__).parent / "demo_backend.js").read_text(encoding="utf-8")
    backend = backend.replace("__INTEGRATIONS__", json.dumps(integrations_json(), ensure_ascii=False))
    # Demo-only: a custom image on the "Open YouTube" pad, to show a full-bleed image pad.
    demo_image = "00000000000000a1.png"
    for pg in profiles:
        for btn in pg["buttons"]:
            if btn["id"] == "btn_2_2":
                btn.update(image=demo_image, image_mode="fill", label="Watch")
    backend = backend.replace("__IMAGES__", json.dumps({demo_image: DEMO_IMAGE}))
    backend = backend.replace("__PROFILES__", json.dumps(profiles, ensure_ascii=False))
    banner = (
        '<div style="position:fixed;left:16px;bottom:18px;z-index:40;font-size:13px;color:#bdc3c7;'
        'background:#24272c;border:1px solid #3b4045;border-radius:4px;padding:8px 14px">'
        "Demo with sample data: buttons and apps are simulated</div>"
    )
    marker = "<script>\n{\nconst PIN_KEY"
    assert marker in page, "Studio script marker not found"
    page = page.replace(marker, f"{banner}\n<script>\n{backend}\n</script>\n{marker}", 1)
    page = page.replace("<title>DummyDeck Config Studio</title>", "<title>DummyDeck Studio demo</title>", 1)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if shots_dir is not None:
        page = page.replace("</body>", phone_section(shots_dir, out_path.parent) + "\n</body>", 1)
    out_path.write_text(page, encoding="utf-8")
    print(f"wrote {out_path} ({len(page) // 1024} KB)")
    # The browser deck, wired to the same stand-in backend.
    deck = with_icons((ROOT / "desktop/static/deck.html").read_text(encoding="utf-8"))
    marker = "<script>\n{\nconst DEMO"
    assert marker in deck, "deck script marker not found"
    deck = deck.replace(marker, f"<script>\n{backend}\n</script>\n{marker}", 1)
    deck = deck.replace('<link rel="manifest" href="manifest.webmanifest">', "")
    deck = deck.replace('href="icons/icon-192.png"', f'href="data:image/png;base64,{__import__("base64").b64encode((ROOT / "desktop/static/icons/icon-192.png").read_bytes()).decode()}"')
    (out_path.parent / "deck.html").write_text(deck, encoding="utf-8")
    print(f"wrote {out_path.parent / 'deck.html'} ({len(deck) // 1024} KB)")


if __name__ == "__main__":
    build(
        Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist/demo/index.html",
        Path(sys.argv[2]) if len(sys.argv) > 2 else None,
    )
