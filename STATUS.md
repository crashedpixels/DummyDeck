# DummyDeck: Project Status

_Last updated: 2026-12-17 (v1.1.0)._ This file tracks what works, how it was checked, and what's next.

## TL;DR

| Part | State |
|---|---|
| Desktop server | ✅ Works. Standard WebSocket clients connect, the API is locked down, PIN guessing is rate limited, and each phone has its own page. 51 automated tests. |
| Config Studio | ✅ Works on the PC and from other devices (PIN login). Edits pages, all action types, multi-step sequences and webhook headers. |
| Android app | ✅ Builds from the command line. Pairs with the real server, auto-reconnects, and fits the grid in portrait and landscape. |
| Not yet verified | Real Android device, Windows and macOS key sending, rendering tests (see "Verification gaps"). |

---

## How it was verified

| Check | Result |
|---|---|
| `python3 -m unittest discover -s desktop/tests` | **51 passed.** Real sockets: handshake against the RFC 6455 test vector, auth, wrong PIN, rate limiting, auth timeout, per-device pages, cross-site, DNS-rebinding and content-type refusals, PIN header and Bearer, profile validation, webhooks with headers against a local HTTP server, Linux and macOS backends with stubbed tools, Windows key-event building. |
| Config Studio in headless Chromium | Ran on the PC itself (PIN auto-filled) and from a LAN address (PIN prompt; a wrong PIN is rejected). Edited and saved a multi-step pad without losing it, picked a target page from a list, saved webhook headers, renamed and resized a page. No JavaScript errors. |
| `./gradlew assembleDebug` | **Builds** a debug APK (AGP 8.7.3, Gradle 8.9, Kotlin 2.0.21, compileSdk 35). |
| `ServerIntegrationTest` (JVM) | The app's **real OkHttp client against the real Python server**: pair, press, switch page, server killed (reported as connection lost), server restarted (reconnects onto the same page), wrong PIN (rejected, not retried). **This test fails against the original server**, so it would have caught the handshake bug. |
| `DeckModelsTest` (JVM) | Profile parsing (off-grid buttons dropped, sizes clamped) and address parsing (`ip`, `ip:port`, `ws://…`, IPv6). |

### Verification gaps
- **Android rendering tests** (`DeckScreenRenderTest`) are written but haven't run yet. Robolectric needs a ~150 MB runtime from Maven Central, which was rate-limiting this build machine. They run normally in Android Studio or CI. They check that every pad row and the footer are on screen in portrait and landscape, and that the reconnect banner shows.
- **No real device or emulator run yet.** The build machine has no KVM. Edge-to-edge insets, haptics and UDP discovery on real Wi-Fi need a check on a phone.
- **Windows** (`SendInput` through ctypes) and **macOS** (AppleScript key codes) have only been tested at the key-mapping level. The OS calls themselves haven't run on those systems.

---

## What was fixed in v1.1

### Blockers
| # | Problem in v1.0 | Fix |
|---|---|---|
| 1 | The WebSocket handshake GUID was misspelled, so no standard client (including the app) could connect | Fixed, and tested against the RFC 6455 example plus the app's real client |
| 2 | Any website could run actions through `localhost` (shell commands with `--allow-shell`) | PIN required everywhere; cross-origin requests refused; JSON content type required; a custom auth header forces a CORS preflight that's never approved |
| 3 | DNS rebinding could read the PIN | `Host` header allow-list: IP addresses, localhost, the PC's hostname, `--allowed-host` |
| 4 | The Android project couldn't build from the command line | Gradle wrapper, launcher icon and `proguard-rules.pro` added; versions updated |

### Major
| # | Problem | Fix |
|---|---|---|
| 5 | PIN brute force | Per-IP lockout after 5 failures (30 s, doubling to 15 min); 15 s auth timeout |
| 6 | Config Studio didn't work from other devices | PIN login screen, remembered in the browser |
| 7 | Studio wiped `multi` actions | Multi-step editor (JSON steps with checking); unknown edits never overwrite a valid action |
| 8 | Android 15 drew under the system bars | `enableEdgeToEdge()` plus safe-drawing insets on both screens |
| 9 | Landscape cut off rows | Pads sized to fit both width and height |
| 10 | No reconnect | Auto-reconnect with backoff (1, 2, 4, 8, 15 s); deck stays visible with a banner and "Retry now"; reconnects immediately when the network returns |
| 11 | An old socket could kick off the new one | Each connection has a generation number; stale callbacks are ignored |
| 12 | macOS typed "f13" as letters | Real key codes; AppleScript volume control |
| 13 | One page shared by every phone | Each phone has its own page; `page` actions switch only the phone that pressed |

### Minor and extras
- Windows hotkeys and Unicode typing work without pyautogui (native `SendInput`). Linux supports Wayland (`wtype`) and `wpctl`.
- Webhooks: custom headers (Home Assistant tokens), PATCH and DELETE, text bodies.
- Config Studio: rename, resize, reorder and delete pages; target-page picker; action-type badges on pads; unsaved-changes warning; Revert.
- Server: handles bad `Content-Length`; page targets checked; key names checked with clear errors; anti-framing headers; `server_version`.
- App: PIN entry hidden; tap a discovered PC to connect; settings remembered; `allowBackup=false`; real version number.
- Docs: README and PROTOCOL rewritten to match the code; `pynput` removed.

---

## Known limitations
- No TLS: LAN or VPN only, as before.
- Wayland: `wtype` only works on wlroots compositors (Sway, Hyprland). GNOME and KDE Wayland have no key sending yet.
- macOS: play, next and previous media keys need pyautogui.
- The multi-step editor is a JSON text box, not a visual editor.
- `/api/info` shows the server name and LAN IPs to anyone on the LAN (low risk, and needed for discovery UX).

## Roadmap (next steps to choose from)
1. **Check on hardware:** a phone (insets, discovery, haptics), and Windows and macOS key sending.
2. **Buttons:** image icons, stateful toggles (mic mute that shows its state), long-press and hold-to-repeat (volume).
3. **Integrations:** OBS WebSocket (scenes, record and stream status), launch app or file, Home Assistant helper.
4. **App:** immersive full-screen deck, QR-code pairing, several saved servers, editing pads on the phone, tablet layout.
5. **Desktop:** tray app with autostart, packaged builds (.exe, .app, .deb), a visual multi-step editor, import and export.
6. **Project:** CI running both test suites.
