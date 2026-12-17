# OpenDeck — Open-Source Stream Deck & Android Companion

OpenDeck turns any Android phone or tablet into a low-latency, customizable macro pad and stream controller over your local Wi-Fi network. It ships with:

1. **Desktop Server & Config Studio (`desktop/`)** — A zero-dependency Python 3 async HTTP + RFC 6455 WebSocket server with a built-in dark-mode visual grid editor, UDP auto-discovery, and cross-platform action execution.
2. **Android Companion App (`android/`)** — A native Kotlin + Jetpack Compose + Material 3 app featuring an OLED-friendly tactile button grid, haptic feedback, automatic LAN server discovery, and keep-screen-on deck mode.

## Quick Start (Desktop Server)

Requires **Python 3.9+**. No `pip install` is required to run the server, web Config Studio, webhooks, URLs, page navigation, and native OS hotkeys.

```bash
cd desktop
python3 opendeck_server.py
```

On startup, the server prints:
- Local **Config Studio** URL: `http://localhost:8765`
- **LAN Address** for your phone: e.g. `ws://192.168.1.42:8765/ws`
- **6-digit Pairing PIN** (saved in `desktop/config.json`)

### Optional Dependencies for Enhanced OS Control

```bash
pip install -r desktop/requirements.txt
```

- `pyautogui` / `pynput` — Cross-platform hotkeys, media keys, and typing fallbacks.

### CLI Options

```bash
python3 opendeck_server.py --host 0.0.0.0 --port 8765 --allow-shell
```

- `--allow-shell`: Enables `shell` actions. Disabled by default for safety.
- `--reset-pin`: Generates a new 6-digit pairing PIN on startup.
- `--config <path>`: Custom config file path (default: `desktop/config.json`).
- `--profiles <path>`: Custom profiles file path (default: `desktop/profiles.json`).

## Quick Start (Android App)

1. Open `android/` in **Android Studio** (Koala / Ladybug or newer with JDK 17).
2. Let Gradle sync.
3. Connect an Android device (API 26+) on the same Wi-Fi network as your PC and click **Run**.
4. Tap your PC in the **Discovered Servers** list (or enter its IP & port manually), type the **6-digit Pairing PIN** shown in your desktop terminal or Config Studio, and tap **Connect**.

> **Firewall note:** Allow incoming **TCP port 8765** (HTTP/WebSocket) and **UDP port 42069** (auto-discovery) on your private/local network profile.

## Supported Actions

| Action Type | Description | Example |
|---|---|---|
| `hotkey` | Keyboard shortcut or media key | `ctrl+shift+m`, `media_play_pause`, `volume_up` |
| `url` | Open a URL in the default browser | `https://twitch.tv/dashboard` |
| `webhook` | Fire an HTTP GET/POST/PUT request (great for OBS, Home Assistant, Twitch bots) | `http://127.0.0.1:8123/api/services/light/toggle` |
| `text` | Type a snippet/macro string | `Thanks for watching!` |
| `shell` | Run a local shell command (requires `--allow-shell`) | `notify-send "Live!"` |
| `page` | Switch the active deck page/folder | `streaming` |
| `multi` | Run a sequence of sub-actions with optional delays | Mute + switch scene + webhook |
| `delay` | Wait N milliseconds (inside `multi`) | `500` |

## Security Model

- All WebSocket control messages and state-mutating REST API endpoints require the local 6-digit **Pairing PIN** (or Bearer token derived from it).
- Shell execution is **disabled by default** and must be explicitly opted into via `--allow-shell`.
- Designed strictly for trusted **local Wi-Fi / LAN** use. Do not expose port 8765 directly to the public internet without a TLS reverse proxy (e.g., Caddy/nginx) or VPN (e.g., WireGuard/Tailscale).

## Repository Layout

- `PROTOCOL.md` — Complete WebSocket JSON & UDP discovery wire protocol specification.
- `desktop/opendeck_server.py` — HTTP + RFC 6455 WebSocket server and REST API.
- `desktop/actions.py` — Cross-platform action executor.
- `desktop/profiles.py` — Profile persistence and validation.
- `desktop/discovery.py` — UDP broadcast LAN discovery responder.
- `desktop/static/index.html` — Built-in web Config Studio.
- `android/` — Native Kotlin + Jetpack Compose Android client.
