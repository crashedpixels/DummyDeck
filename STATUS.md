# OpenDeck: Current State Audit

Audit date: 2026-12-17. Covers every file in the archive (about 2,900 lines in all).

**How it was checked:** I read all the code. I ran the desktop server on Linux with Python 3 and drove it with a standard WebSocket client and `curl`. I did **not** compile the Android app because no Android SDK was available. Its findings come from reading the code.

---

## TL;DR

| Part | State |
|---|---|
| Desktop server (Python) | Mostly works. Profile storage, the protocol and actions all ran. **But the WebSocket handshake is wrong, so no real client can connect**, the Android app included. |
| Config Studio (web UI) | Works only from the PC itself. It covers basic per-button editing and nothing else. |
| Android app | A clean, small Compose skeleton with a connect screen and a button grid. **It cannot connect** (see above). It's missing build pieces, reconnects, a landscape layout and Android 15 inset handling. |
| Security | The "PIN-protected" claim doesn't hold for the PC itself. **Any website open in the user's browser can trigger actions**, and that includes shell commands if `--allow-shell` is on. |

---

## 1. What exists

```
opendeck/
├── README.md, PROTOCOL.md, LICENSE (MIT)
├── desktop/                       Python 3.9+, standard library only
│   ├── opendeck_server.py   576   Hand-written HTTP/1.1 + RFC 6455 WebSocket server, REST API, CLI
│   ├── actions.py           234   Action executor (hotkey/url/webhook/text/shell/page/delay/multi)
│   ├── profiles.py          162   Load/validate/atomically save profiles.json
│   ├── discovery.py          70   UDP discovery responder (port 42069)
│   ├── profiles.json        212   Sample "General" and "Streaming" pages (3×4)
│   ├── requirements.txt           Optional: pyautogui, pynput (pynput is never imported)
│   └── static/index.html    410   Config Studio (plain JS, no build step)
└── android/                       Kotlin, Jetpack Compose, Material 3, OkHttp
    ├── MainActivity.kt       69   Switches between Connect and Deck screens; keep-screen-on flag
    ├── DeckViewModel.kt     124   State, SharedPreferences (host/port/PIN), socket callbacks
    ├── DeckSocketClient.kt  121   OkHttp WebSocket: auth, press, set_profile, message parsing
    ├── ServerDiscovery.kt    59   UDP broadcast to 255.255.255.255:42069
    ├── DeckModels.kt         79   Data classes + JSON parser
    ├── ConnectScreen.kt     175   IP/port/PIN form + discovered-server list
    ├── DeckScreen.kt        125   Page chips, N×M pad grid, feedback line
    ├── DeckButton.kt        114   Pad: emoji + label, colour gradient, press scale, haptic
    └── Theme.kt              34   Dark colour scheme
```

---

## 2. Features that work today (tested)

### Desktop server
- **Startup:** it creates `config.json` with a random 6-digit PIN and the hostname. It prints the Config Studio URL, the LAN WebSocket URLs and the PIN.
- **CLI flags:** `--host`, `--port`, `--discovery-port`, `--config`, `--profiles`, `--allow-shell`, `--reset-pin` and `--verbose`.
- **UDP discovery:** it answers `opendeck_discover` with the server name, port and path.
- **WebSocket protocol, after the handshake:** `auth` replies `auth_ok` with all profiles, or `auth_error` and close code 4001. `ping` gets `pong`. `press` gets `action_result`. `page` actions broadcast `set_profile`, and Studio saves broadcast `profiles_updated`. Fragmented frames and ping/pong control frames are handled, with a 4 MB frame cap.
- **Profiles:** pages are grids from 1–8 rows by 1–10 columns. Each button has an id, row/column, a label (40 chars max), an icon of emoji or text (16 chars max), a hex colour and an action. Saves are validated and written atomically.
- **REST API:** `GET /api/info`, `GET/PUT /api/profiles`, `POST /api/test` and static files (with a path-traversal guard).

### Actions

| Type | What it does | Caveats |
|---|---|---|
| `hotkey` | Key combo or media key | **Windows: needs pyautogui.** Linux without it: falls back to `playerctl`, then `pactl`, then `xdotool` (X11 only, not Wayland). macOS without it: AppleScript, which is broken for named keys (see §3). |
| `url` | Opens an http(s) URL in the default browser | Verified. You can't launch apps or files. |
| `webhook` | GET/POST/PUT/PATCH/DELETE with an optional body | **No custom headers**, so it can't send the `Authorization: Bearer` header Home Assistant needs. The sample "Light Toggle" button can't work. |
| `text` | Types a string | pyautogui only types ASCII, so emoji and accented characters are silently dropped. |
| `shell` | `shell=True` with a 10 s timeout | Only with `--allow-shell` |
| `page` | Switches page on all phones | The target page isn't validated. |
| `delay`, `multi` | Sequences with waits (each wait capped at 30 s) | **Can't be created or edited in Config Studio.** You have to hand-edit the JSON. |

### Config Studio (`http://localhost:8765`)
- Shows the PIN, the WebSocket URL and connected devices (polled every 4 s).
- Has page tabs and a "+ Page" button that always creates a 3×4 page.
- Clicking a pad opens an inspector for icon, colour, label, action type and value. Webhooks also get a method (POST/GET/PUT) and a body.
- **Test Action** runs the action on the PC. **Clear Pad** and **Save & Sync** push changes live to phones.

### Android app (from reading the code)
- Connect screen with IP, port and PIN fields, saved to SharedPreferences.
- UDP auto-discovery when the app opens and on **Rescan**. Tapping a result fills in the IP and port.
- Deck screen with server name, page chips, an N×M square-pad grid, press animation, haptic feedback and a feedback line showing the last result.
- "Awake" toggle (keeps the screen on) and Disconnect.
- Live re-render when the PC pushes `profiles_updated` or `set_profile`.

---

## 3. Bugs, by severity

### 🔴 Blockers
1. **WebSocket handshake GUID typo** (`opendeck_server.py:29`). The code has `...C5AB0C85B11` but the standard value is `...C5AB0DC85B11` (a missing `D`). Every standard client, OkHttp included, rejects the handshake. Tested: `websockets` raised `InvalidHeaderValue invalid Sec-WebSocket-Accept`. **The Android app can never connect.** This is a one-character fix.
2. **Cross-site request forgery leading to code execution.** Requests from `127.0.0.1` skip the PIN entirely. There's no Origin or Host check, and the body is parsed as JSON whatever its `Content-Type`. So any web page open in the PC's browser can send a "simple" `text/plain` POST to `http://localhost:8765/api/test`. That runs any action without a CORS preflight. Tested: a request with `Origin: https://evil.example` ran a webhook. With `--allow-shell` this means **any website can run shell commands on the PC**. Even without it, a site can type text, press hotkeys, make server-side requests (webhooks) or overwrite profiles with `PUT`.
3. **DNS rebinding leaks the PIN.** `/api/info` returns the PIN to any request from `127.0.0.1`, whatever its `Host` header (tested).
4. **Android build is incomplete:** there's no Gradle wrapper (`gradlew`, `gradle/wrapper/*`), no launcher icon, and no `proguard-rules.pro` (it's referenced but unused because minify is off). Android Studio can probably recover, but a command-line or CI build can't.

### 🟠 Major
5. **No PIN rate limiting.** A 6-digit PIN has 1M combinations, and each WebSocket connection can make one guess with no delay or lockout. Anyone on the LAN can brute-force it.
6. **Config Studio doesn't work from another device.** It never sends `X-OpenDeck-Pin`, so `/api/profiles` returns 401 from the LAN (tested), and there's no PIN prompt.
7. **Config Studio destroys `multi` and `delay` buttons** (from reading the code). The type dropdown has no option for them, so selecting such a button sets the dropdown to `""`. Any edit then rewrites the action as `{type: ""}`, and **Save** fails validation.
8. **Android 15 edge-to-edge.** With `targetSdk = 35`, content draws under the status and navigation bars. There's no `enableEdgeToEdge` or inset padding, so the page chips and Disconnect button sit under the status bar.
9. **Landscape overflows.** Pads are `aspectRatio(1f)` and sized from the width. A 3×4 grid in landscape is taller than the screen and the bottom rows get clipped, which matters because landscape is the natural deck orientation.
10. **No auto-reconnect.** Any Wi-Fi drop, server restart or phone sleep goes straight back to the connect screen with an error.
11. **Stale-socket race.** `connect()` calls `disconnect()` on the old socket. That socket's `onClosed`/`onFailure` callback can fire later and set the state to Disconnected or Error, kicking the user off the new connection.
12. **macOS hotkey fallback is broken.** `keystroke "f13"` types the characters `f`, `1`, `3`. Media keys, F-keys, Enter and arrows all break without pyautogui.
13. **One global active page for every client.** Two phones fight each other, and a `page` button on one phone switches every phone.

### 🟡 Minor
14. The README's claim of "native OS hotkeys with no pip install" is false on Windows and partly false on macOS. The "Bearer token" auth it describes isn't implemented (tested: 401). `pynput` is listed but never used.
15. `/api/info` shows the server name, LAN IPs and connected device names to anyone on the LAN.
16. A bad `Content-Length` header raises an unhandled `ValueError`, which drops the connection.
17. Discovery only uses `255.255.255.255`. Some routers and phones drop it, so a directed subnet broadcast or mDNS/NSD would be more reliable.
18. `get_lan_ips()` can show Docker or VPN addresses first.
19. `allowBackup=true` backs up the PIN in plaintext prefs. The app version `1.0.0` is hardcoded in two places.
20. Config Studio has no unsaved-changes warning, so reloading the page loses edits silently.

---

## 4. Missing compared with a real Stream Deck alternative

**Deck editing:** delete, rename or reorder pages; set grid size per page; drag to move or swap buttons; copy and paste; a `multi` sequence editor; import and export profiles; undo.

**Buttons:** image icons (upload, or from an app or website favicon); a text-only style; font and size control; **stateful/toggle buttons** (for example a mic-mute that shows its state); live-updating buttons (clock, CPU, now playing); long-press or hold actions; hold-to-repeat (for volume).

**Actions / integrations:** launch an app or file; webhook headers and auth; **OBS WebSocket** (scenes, sources, record and stream with status); Home Assistant; per-app volume; Spotify and media "now playing"; Discord, Twitch and YouTube; multi-action branches; a plugin system.

**Android:** auto-reconnect and a "reconnecting" overlay; landscape and tablet layouts; full-screen immersive mode; several saved servers; pairing by QR code; editing the layout on the phone; per-button long-press; a foreground service or widget; a lock to stop accidental exits.

**Platform / project:** a desktop tray app and autostart (the server is a console script); packaging (PyInstaller, .exe, .app or .deb); TLS or a properly secured pairing scheme; tests (there are none); CI; a Gradle wrapper.

---

## 5. Suggested order of work

1. **Make it work end to end:** fix the GUID, add the Gradle wrapper and icon, handle Android insets, and fix the stale-socket race.
2. **Make it safe:** check Origin and Host, require a session token even on localhost, rate-limit PIN attempts, and stop handing out the PIN on `/api/info`.
3. **Make it usable:** auto-reconnect, a landscape grid that fits, a PIN prompt in Config Studio for LAN use, page management in the Studio, and `multi` editing.
4. **Make it worth using:** image icons, launch-app, webhook headers, OBS integration, stateful buttons, a tray app and packaging.
