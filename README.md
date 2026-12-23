# DummyDeck — Open-Source Stream Deck & Android Companion

DummyDeck turns any Android phone or tablet into a customizable macro pad and stream controller over your local Wi-Fi network. It ships with:

1. **Desktop Server & Config Studio (`desktop/`)**: a Python 3 server that needs no extra packages. It includes a built-in web editor, UDP auto-discovery and cross-platform actions.
2. **Android App (`android/`)**: a native Kotlin + Jetpack Compose app. The button grid fits portrait and landscape, with haptic feedback, LAN auto-discovery, auto-reconnect and a keep-screen-on mode.

See [`STATUS.md`](STATUS.md) for what works today and what is planned.

## Download

Get the Linux AppImage and the Android APK from the **[Releases page](https://github.com/crashedpixels/DummyDeck/releases/latest)**. They're built and published by GitHub Actions when a version is tagged ([how releases are made](packaging/RELEASING.md)).

## Quick Start: Linux AppImage

Download `DummyDeck-<version>-x86_64.AppImage` from Releases, make it executable and run it:

```bash
chmod +x DummyDeck-1.7.0-x86_64.AppImage
./DummyDeck-1.7.0-x86_64.AppImage
```

Nothing else to install: it carries its own Python and the Nest Hub support. A small **DummyDeck window** shows the pairing PIN, the address phones use and what's connected, with buttons for Config Studio and the browser deck. Closing it stops DummyDeck. The first start opens Config Studio in your browser.

- Settings, pages and images live in `~/.local/share/dummydeck` (button **Settings folder**), so they survive updates. The log is `server.log` there.
- Run `./DummyDeck-…AppImage --server` to run only the server in a terminal (no window). Any other option, such as `--port 8791` or `--allow-shell`, goes to the server.
- Sending keys needs nothing extra either, except on Sway and Hyprland (see [below](#how-keys-and-text-are-sent)).
- If it doesn't start with a FUSE error, run it with `--appimage-extract-and-run`, or install your distribution's `fuse3` package.

To build it: `packaging/appimage/build.sh <portable-python-3.12-dir> <appimagetool> [runtime]` (details in the script).

## Quick Start (Desktop Server from source)

Requires **Python 3.9+**. No `pip install` is needed (`pip install pychromecast` only for the Nest Hub). `python3 dummydeck_app.py` opens the same window as the AppImage.

```bash
cd desktop
python3 dummydeck_server.py
```

On startup the server prints:
- The **Config Studio** URL, `http://localhost:8790`. Open it on this PC and the PIN is filled in for you.
- The **LAN address** for your phone, e.g. `ws://192.168.1.42:8790/ws`.
- The **6-digit pairing PIN**, saved in `desktop/config.json`. Run `--reset-pin` to change it.

Config Studio also works from another device on your network: open `http://<pc-ip>:8790` and enter the PIN.

### How keys and text are sent

| OS | Hotkeys | Typing text | Setup needed |
|---|---|---|---|
| **Windows** | Native `SendInput` | Native, full Unicode | None |
| **macOS** | `osascript` key codes; volume via AppleScript | `osascript` | Allow your terminal in *System Settings → Privacy & Security → Accessibility*. Play/next/previous keys need `pip install pyautogui`. |
| **Linux (GNOME or KDE on Wayland)** | The desktop's remote desktop portal, over D-Bus | Same; characters your keyboard layout doesn't have are skipped | The desktop asks once. Allow it and leave **Remember** on. |
| **Linux (X11)** | X's own XTest | XTest, full Unicode | None |
| **Linux (Sway, Hyprland and similar)** | `wtype` | `wtype` | Install `wtype`: these desktops have no portal for this. |

On Linux, media keys go straight to the player over D-Bus, and the volume is set with `wpctl` or `pactl`, which come with the sound system.

`pyautogui` (`pip install -r desktop/requirements.txt`) is used as a fallback wherever the native tool is missing.

### CLI Options

```bash
python3 dummydeck_server.py --host 0.0.0.0 --port 8790 --allow-shell
```

- `--allow-shell`: enables `shell` actions. They're disabled by default.
- `--reset-pin`: generates a new 6-digit pairing PIN.
- `--allowed-host NAME`: lets Config Studio be opened under an extra hostname (repeatable). IP addresses, `localhost`, and this PC's hostname and `<hostname>.local` always work.
- `--config <path>` / `--profiles <path>`: custom file locations (defaults are `desktop/config.json` and `desktop/profiles.json`).
- `--discovery-port <n>`: UDP discovery port (default `42069`).
- `--verbose`: debug logging.

## Use it without a phone: the browser deck

Open **`http://localhost:8790/deck`** on the PC, or click **Open deck** in Config Studio. It's the same deck as the phone app:
- page tabs, plus folders with a Back button;
- live ON lights, cycle pads and image pads;
- feedback after each press.

It also has desktop extras:
- **Keyboard:** keys **1–9, 0** (then Q–P) press pads in reading order. **Backspace** or **Esc** leaves a folder, **← / →** change page, and **F** goes full screen. The keyboard button shows each pad's key.
- **Install as an app:** in Chrome or Edge, use the install icon in the address bar to get a DummyDeck window of its own.
- **Other devices:** iPhone, iPad and other tablets can open `http://<pc-ip>:8790/deck`. Enter the PIN once and it's remembered.

## Quick Start (Android App)

**Android Studio:** open `android/`, let Gradle sync, and press **Run** with a device (Android 8.0 / API 26 or newer) on the same Wi-Fi.

**Command line** (JDK 17+ and the Android SDK; set `sdk.dir` in `android/local.properties`):

```bash
cd android
./gradlew assembleDebug          # APK in app/build/outputs/apk/debug/
./gradlew installDebug           # install on a connected device
```

In the app, enter the PIN, then tap your PC under **Found on your network**, or type its IP and press **Connect**. If Wi-Fi drops or the server restarts, the deck stays on screen and reconnects by itself.

**Layout per device:** the gear button on the deck opens **Layout on this device**, so a tablet can show more pads than a phone:
- **As designed:** exactly the page's rows and columns from Config Studio. This is the default.
- **Fit to screen:** pick a pad size (small, medium or large) and the app shows as many pads as fit.
- **Custom:** your own rows × columns, kept separately for portrait and landscape.

In the last two modes, pads fill the grid in reading order. If a page has more pads than fit, the rest continue on the next screen: swipe sideways, and dots show where you are.

> **Firewall:** allow incoming **TCP 8790** (HTTP/WebSocket) and **UDP 42069** (discovery) on your private network profile.

## Pads: images, folders and changing looks

These are all set up in Config Studio's pad editor:
- **Images:** upload a PNG, JPEG, WebP or GIF for any pad. **Fill pad** covers the whole square (a full logo); **As icon** replaces the emoji. Images are shrunk to 512 px in the browser, stored on the PC in `desktop/images/` (or `--images <dir>`), and downloaded once by each phone.
- **Folders:** an **Open folder** action opens a page of pads, and **New folder…** creates one. Folders show a Back button on the phone (the system back gesture works too) and can contain other folders. Tick **Folder** on any page to turn it into one.
- **Page moves:** a **Switch page** action can go to a specific page, or to the **next**, **previous** or **first** page, or **back** out of a folder.
- **When on:** the **When on** tab gives a pad a different look (label, icon, colour, image) while its state is on, for example a mic that shows "Muted".
- **Cycle through actions:** one pad steps through a list of actions, one per press (Scene A, then B, then C…). Each step can have its own look, and the pad always shows the step it'll run next.

## App Integrations

DummyDeck connects directly to **OBS Studio, VTube Studio, DummyTuber, DummyPSC, DummyLauncher, Twitch, Discord, GoXLR (GoXLR Utility and the official GoXLR App), Streamer.bot, Home Assistant and music players**, and can show the deck on a **Google Nest Hub** (or other Cast display) instead of a phone. It talks to the same APIs Elgato's Stream Deck plugins use. Buttons such as the live scene, a muted mic or an active expression **light up on your phone**.

Set them up in **Config Studio → Integrations**. They can also do more than react to a tap:
- **Live text:** write `{battery}`, `{game}`, `{viewers}`, `{voice}`, `{scene}`, `{song}` or a Home Assistant entity in a pad's label, and it shows the current value.
- **When something happens:** muting in Discord, going live or pressing buttons on your controller can press a pad or show a page.
- **Go live:** a ready-made sequence that sets the Twitch category to the running game, readies your avatar and starts the stream.

Step-by-step setup for each app is in [`docs/INTEGRATIONS.md`](docs/INTEGRATIONS.md).

## Supported Actions

| Action Type | Description | Example |
|---|---|---|
| `hotkey` | Keyboard shortcut or media key | `ctrl+shift+m`, `f13`, `media_play_pause`, `volume_up` |
| `url` | Open a URL in the default browser | `https://twitch.tv/dashboard` |
| `webhook` | HTTP GET/POST/PUT/PATCH/DELETE with optional headers and body (OBS, Home Assistant, bots) | `http://127.0.0.1:8123/api/services/light/toggle` with `Authorization: Bearer …` |
| `text` | Type a snippet | `Thanks for watching!` |
| `shell` | Run a local shell command (requires `--allow-shell`) | `notify-send "Live!"` |
| `page` | Switch the pressing phone to another page | `streaming` |
| `multi` | Run a sequence of actions | Mute + wait + switch page. `"optional": true` on a step lets the rest go on if it fails |
| `delay` | Wait N milliseconds, up to 30000 (inside `multi`) | `500` |
| `obs`, `vts`, `dummytuber`, `dummypsc`, `dummylauncher`, `twitch`, `discord`, `goxlr`, `goxlr_app`, `streamerbot`, `homeassistant`, `music` | App actions; see [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md) | `{"type":"obs","op":"scene","scene":"BRB"}` |

Key names: modifiers are `ctrl`, `alt`, `shift` and `win`/`cmd`/`super`. Named keys are `enter`, `escape`, `tab`, `space`, `backspace`, `delete`, `insert`, `home`, `end`, `pageup`, `pagedown`, `up`, `down`, `left`, `right`, `printscreen`, `f1`–`f24`, `media_play_pause`, `media_next`, `media_previous`, `media_stop`, `volume_up`, `volume_down` and `volume_mute`. Any single character also works. Write `ctrl++` for ctrl and plus.

## Security Model

- Every API call and every phone connection needs the 6-digit **pairing PIN**. The API takes it as `X-DummyDeck-Pin` or `Authorization: Bearer <pin>`. Requests from the PC itself need it too.
- **Other websites can't control your deck.** Cross-origin browser requests are refused, JSON is required, and an unknown `Host` header is rejected, which blocks DNS rebinding. The PIN is only shown to Config Studio opened on the PC itself.
- **PIN guessing is rate limited** per IP address. After 5 wrong PINs, the IP is locked out for 30 s, doubling up to 15 min.
- Shell actions are **off by default** (`--allow-shell`).
- DummyDeck is meant for a trusted **local network**. There's no TLS. Don't expose port 8790 to the internet; use a VPN (WireGuard or Tailscale) for remote use.

## Development

```bash
python3 -m unittest discover -s desktop/tests          # desktop: protocol, security, actions, app integrations
cd android && ./gradlew testDebugUnitTest              # app: parsing, URL handling, app client vs. real server, screen layout
```

The Android tests start the real `desktop/dummydeck_server.py`, so `python3` must be on your `PATH`. The rendering tests write real screenshots of the app to `android/app/build/screenshots/`.

To build a clickable, server-free demo of Config Studio (sample data, simulated apps, plus a Phone app tab with those screenshots):

```bash
python3 tools/demo/build_demo.py dist/demo/index.html android/app/build/screenshots
```

## License

DummyDeck is licensed under the **GNU GPL v3** (see `LICENSE`). It started from the MIT-licensed "OpenDeck suite" (a Gemini-generated starting point); that original notice is kept in `LICENSE-MIT` as the MIT license requires.

## Repository Layout

- `PROTOCOL.md`: WebSocket, REST and UDP wire protocol.
- `STATUS.md`: current state, known limitations and roadmap.
- `desktop/dummydeck_server.py`: HTTP + RFC 6455 WebSocket server and REST API.
- `desktop/actions.py`: cross-platform action executor.
- `desktop/profiles.py`: profile validation and storage.
- `desktop/discovery.py`: UDP LAN discovery responder.
- `desktop/integrations/`: app integrations (OBS, VTube Studio, DummyTuber, DummyPSC, DummyLauncher, Twitch, Discord, GoXLR, Streamer.bot, Home Assistant, music players, Nest Hub).
- `desktop/dbusproto.py`: standard-library D-Bus client (music players).
- `desktop/linux_keys.py`, `desktop/mpris.py`: key presses and media keys on Linux.
- `desktop/wsproto.py`: standard-library WebSocket client and server code.
- `docs/INTEGRATIONS.md`: setup guide for each app.
- `desktop/static/index.html`: Config Studio.
- `desktop/tests/`: desktop test suite.
- `android/`: Kotlin + Jetpack Compose Android app.
