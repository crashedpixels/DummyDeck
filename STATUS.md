# DummyDeck: Project Status

_Last updated: 2026-12-27 (v1.11.0)._ This file tracks what works, how it was checked, and what's next. DummyDeck was called "OpenDeck" up to v1.1; it was renamed because an established open-source project already uses that name.

## TL;DR

| Part | State |
|---|---|
| Desktop server | ✅ Works. Secure pairing, per-phone pages, a portable action engine, and **8 app integrations with live button state**. 64 automated tests. |
| Config Studio | ✅ Edits pages and pads, with an **Integrations** screen (settings, status, sign-in) and app actions whose dropdowns are filled from the live app. Works on the PC and from other devices (PIN). |
| Android app | ✅ Builds from the command line. Pairs with the real server, auto-reconnects, fits portrait and landscape, and shows the **ON** light for app-linked buttons. |
| DummyTuber | ✅ DummyTuber (`main`) sends the PIN and adds native buttons with state. Tested end to end against the real DummyDeck server. |
| Not yet verified | Real phone, Windows and macOS key sending, the real third-party apps. See "Verification gaps". |

---

## Integrations (v1.2)

Integrations are set up in Config Studio → Integrations. The setup guide is [`docs/INTEGRATIONS.md`](docs/INTEGRATIONS.md).

| App | API | Actions | Live state | Confidence |
|---|---|---|---|---|
| OBS Studio | obs-websocket v5 | Scene, mute, source visibility, record and pause, stream, replay and save, virtual cam, studio transition | ✅ | High |
| VTube Studio | Public API, port 8001 | Hotkey, expression, model, item, effects, color, movement | ✅ except color and movement | High |
| Warudo | WebSocket, port 19190 | Run a blueprint | — | Lower (community-documented, simulated only) |
| DummyTuber | Control API, port 18765 | Expression, clear, reaction, throw, camera, motion, background, lighting, parameters, rule, center, UI, Discord post | ✅ expressions | High (end to end with the real app) |
| DummyController | Its HTTP API, port 8741 | Battery, lightbar color, flash and brightness, controller type, rumble, motion sensors, idle power-off, hide, power off | ✅ | High (end to end with its simulated controller) |
| DummyLauncher | `library.json` and its command line | Start a game; rules for when a game starts or ends | ✅ | Medium (no real game started yet) |
| Twitch | Helix + device sign-in | Clip, marker, chat, title, category, ad, raid, shoutout, chat modes, on-air light | ✅ live and chat modes | High |
| Discord | Local RPC (IPC) | Mute, deafen, PTT mode, mic and output volume, join or leave voice, in-call light | ✅ also for calls on other devices | Medium (tester gating) |
| GoXLR Utility | WebSocket, port 14564 | Fader and cough mute, effects, profile, mic profile, volume | ✅ | Medium |
| GoXLR App (official) | Stands in for the Stream Deck plugin on port 6805 | Profile, routing | — | Lower (reverse-engineered) |
| Streamer.bot | WebSocket, port 8080 | Run any action | — | Medium |
| Home Assistant | WebSocket API | Switch, light, scene/script/automation/button, event | ✅ | Medium (simulated only) |
| Music | MPRIS over D-Bus (Linux) | Play/pause with cover, next, previous, volume, mute sound and microphone, soundboard | ✅ | High (real D-Bus and PulseAudio, simulated player) |
| Philips Hue | HTTPS on the Hue Bridge (CLIP v2) | On/off, color, brightness, warmth, scene, flash | ✅ pushed by the bridge | Medium (simulated bridge) |
| Heart rate: Pulsoid | Device sign-in or token, WebSocket | Heart rate on pads and in OBS | ✅ | Medium (simulated only) |
| Heart rate: HypeRate | WebSocket with API key | Heart rate on pads and in OBS | ✅ | Lower (simulated only) |
| Elgato Key Light | HTTP on the light | On/off, brightness, warmth | ✅ | Medium (simulated light) |
| WLED | HTTP on the light | On/off, color, brightness, presets | ✅ | Medium (simulated light) |
| Timer | Built in | Countdown, add time | ✅ | High |
| This PC | logind, power profiles and screen saver over D-Bus (Linux) | Lock, sleep, keep the screen on, Do Not Disturb, temperatures, power profile | ✅ | Medium (real D-Bus, simulated services) |
| MIDI controllers | ALSA raw MIDI (Linux) | Keys press pads, knobs set volumes | ✅ | Medium (simulated controller) |
| Nest Hub (Cast displays) | Google Cast + DashCast (own client, `castproto.py`) | Shows the deck on the display; Cast deck on/off | ✅ casting | Medium (touch pass-through unverified) |

---

## How it was verified

| Check | Result |
|---|---|
| `python3 -m unittest discover -s desktop/tests` | **65 passed:** protocol, security, actions and validation (51), plus 13 integration tests. Each integration test runs against a simulated app speaking that app's real protocol: OBS and Streamer.bot password challenges, VTube Studio's Allow token flow, Twitch device sign-in with token refresh, Discord IPC framing and sign-in, GoXLR Utility JSON-Patch updates, and the GoXLR App's connection. There's also an end-to-end test where a phone receives `button_states` when an OBS scene changes. |
| Config Studio in headless Chromium | Connected the simulated OBS from the Integrations screen (wrong password: clear error; right one: connected). Built scene buttons from OBS's live scene list. The ON light moved between buttons as the scene changed. No JavaScript errors. |
| DummyTuber ↔ DummyDeck end to end | DummyTuber's real `integrations_main.js` (Electron stubbed) against the real DummyDeck server. A wrong PIN was refused with a clear message, and the right PIN was saved. The DummyTuber integration was switched on with the Control API's token. Native buttons pressed through DummyDeck reached DummyTuber, and the active expression lit up. |
| `./gradlew assembleDebug` + JVM tests | The APK builds. `ServerIntegrationTest` (the app's real OkHttp client against the real server: pair, press, page switch, server restart, wrong PIN) and `DeckModelsTest` (parsing, including `button_states`) pass. |

### Verification gaps
- **Real apps:** none of the 8 integrations has been tried against the real OBS, VTube Studio, Twitch, Discord, GoXLR or Streamer.bot yet. Expect small fixes on first contact, most likely for the official GoXLR App and Discord's tester rules.
- **Android rendering tests** now run and produce screenshots (v1.3). Maven Central's rate limit was worked around by fetching Robolectric's runtime from Google's official Maven Central mirror.
- **No real phone or emulator** run yet: insets, haptics and Wi-Fi discovery.
- **Windows and macOS key sending:** only the key mappings are tested.

---

## History

### v1.7
- **Nest Hub:** shows the browser deck on a Google Nest Hub or other Cast display, in place of a phone. It's a new integration (Config Studio → Integrations → Nest Hub, needs `pip install pychromecast`).
  - **Keeps it on screen:** casts on start and re-casts when the display drops back to its clock. A **Cast deck** pad lights up while it's showing. It can mute the cast chime, and it lists the displays it sees when the name is wrong.
  - **Cast key:** the display gets a deck-only key in the link's #fragment, never the PIN. The key can't open Config Studio or the REST API, and wrong keys count towards the rate limit.
  - **Cast mode in the browser deck:** no keyboard hints, full-screen or edit buttons. Taps work even if the display sends raw touches only (one tap is one press). An outdated link explains itself instead of asking for a PIN.
- **Linux AppImage** (`dist/DummyDeck-1.7.0-x86_64.AppImage`, built by `packaging/appimage/build.sh`): bundles Python 3.12 and pychromecast.
  - **Launcher window** (`desktop/dummydeck_app.py`): shows the PIN, the address phones use and what's connected. It has buttons for Config Studio, the deck, the settings folder and the log.
  - **Server lifetime:** closing the window, or the launcher being killed, stops the server. A second launch opens Config Studio in the running one. `--server` runs without a window.
  - **Settings folder:** the new `--data-dir` option (env `DUMMYDECK_DATA`) keeps settings in `~/.local/share/dummydeck` and seeds it with the sample deck.
  - **Checked here:** on a virtual display (window, live device list, Quit, kill, SIGTERM, second launch) and in server mode. Not yet run on a real desktop.
- **Releases:** `.github/workflows/release.yml` tests, builds and publishes the AppImage and APK when a `v*` tag is pushed. It checks the APK's signing certificate. How to release: `packaging/RELEASING.md`.
- **DummyTuber:** its DummyDeck support branch is merged into its `main` (on top of 1.0.13). DummyTuber's own Add-page code was re-run against the 1.7 server.
- **Android 1.7.0:** shows the Nest Hub "NH" tag on pads. All 33 Android tests pass on Android 10 and 15.
- **Studio:** integration settings can now be checkboxes. The server reads `"false"`/`"off"` as off.
- 8 new Nest Hub tests (simulated display), 3 cast-key tests and a data-folder test: 86 desktop tests.

### v1.6
- **Browser deck** (`/deck`): use DummyDeck with no phone, on the PC or any browser (including iPhone and iPad).
  - **Same as the app:** it speaks the same protocol as the Android app, with tabs, folders and Back, live ON lights, cycles and images.
  - **Desktop extras:** keyboard shortcuts, full screen, and it can be installed as an app (web manifest and icons). It also has a PIN screen for other devices.
  - **Studio:** it has an **Open deck** button, and its counter now counts "devices".
- **Logo:** removed the dark centre dot that left a notch in the crash-test target. The Android launcher icon is now the crash-test target too, and the pages have favicons.
- **Demo:** includes the browser deck.

### v1.5
- **Pad images:** fill the whole pad or use as an icon. They're uploaded in Config Studio (shrunk in the browser), stored on the PC by content hash, and cached on each phone.
- **Folders** with a per-phone back trail kept by the server. They also support Back pads, nesting, and the phone's back gesture.
- **Page moves:** next, previous, back and first page.
- **Look when on:** a pad can look different while its state is on.
- **Cycle pads:** each press runs the next step and the look follows the step. The current step is synced to every screen, and a failed step is retried rather than skipped.
- **Config Studio:** the editor works on the Pad, its When-on look, or each cycle step, with image upload, folder tabs and New folder.
- **Sample deck:** Mute Mic shows "Muted", Light Toggle now lives in a **Room** folder, and DummyTuber's **Backgrounds** pad cycles green → magenta → colour.
- **Tests:** 73 desktop tests; 22 Android tests, including a real-server folder round trip and renders of every new pad style.

### v1.4
- **Layout per device** (Android): the gear button on the deck chooses between **As designed**, **Fit to screen** (small, medium or large pads) and **Custom** rows × columns, saved separately for portrait and landscape. It's stored on the device, so a tablet and a phone can differ with the same pages.
  - **Flow and overflow:** in the flexible modes, pads flow in reading order. Extra pads go to swipeable screens with page dots.
  - **No server change:** phones still send the same button ids, so the protocol is unchanged.
  - **Tests:** unit tests cover the layout maths. Real renders cover a 10" tablet, a phone with a custom grid, and the settings panel.

### v1.3
- **New look.** Config Studio and the Android app share one design: graphite with crash-test yellow (DummyTuber's colour) and a crash-test-target logo.
  - **Studio:** a framed deck preview, an inspector with colour swatches and a live pad preview, integration cards with on/off switches, toasts, built-in dialogs, an unsaved-changes bar and Ctrl+S.
  - **App:** pill page tabs, keys with a sheen and app tags (OBS, TW, DC…), and a two-row header in portrait.
- **Efficiency:** Config Studio gets button states, connected phones, integration status and deck changes pushed over one WebSocket. It used to poll three endpoints every 1.5–4 seconds; an idle Studio now makes no requests at all.
- **Quality:**
  - Real Android screenshots are now rendered in tests. They caught black-on-black titles and squeezed portrait tabs, both fixed.
  - The Studio warns if the deck changes in another window while you have unsaved edits.
- **Sample deck:** the Streaming page uses native OBS, Twitch and Discord actions, and there's a new DummyTuber page.
- **Demo:** `tools/demo/build_demo.py` builds a self-contained, clickable demo of the real Studio.

### v1.2
- **Renamed to DummyDeck.** The default port is now **8790**, so it no longer clashes with DummyTuber's browser version. The Android package is `org.dummydeck.app`. The server still accepts the old `X-OpenDeck-Pin` header and answers v1.1 apps' discovery probe.
- **App integrations** with persistent connections, auto-reconnect, status reporting, secrets masked in the API, and the `button_states` protocol message.
- Config Studio's Integrations screen, app actions and ON lights. The Android app shows ON lights.
- A shared standard-library WebSocket module, `wsproto.py`. There's still nothing to `pip install`.

### v1.1 (fixes to the original Gemini-generated v1.0)
- **Blockers:**
  - The WebSocket handshake GUID typo meant no client could connect.
  - Any website could trigger actions through localhost.
  - DNS rebinding could leak the PIN.
  - The Android project couldn't build.
- **Major:**
  - PIN brute force.
  - Config Studio didn't work from other devices, and it wiped `multi` actions.
  - Android 15 insets.
  - Landscape clipping.
  - No reconnect.
  - A stale-socket race.
  - The macOS F-key bug.
  - One shared page for every phone.
- **Extras:**
  - Native Windows and Wayland key sending.
  - Webhook headers.
  - Page management.

---

## Known limitations
- No TLS: LAN or VPN only.
- Discord: each user creates their own Discord app and is a tester on it; voice changes revert when DummyDeck disconnects.
- GoXLR App (official): only profile and routing; it can't run while Elgato's Stream Deck software is open.
- Music and volume pads work on Linux only.
- Integration settings (passwords, tokens) are stored in plain text in `desktop/config.json`.

## Roadmap (next steps to choose from)
1. **Try with the real apps and a real phone,** and fix whatever turns up.
2. **Buttons:** long-press and hold-to-repeat.
3. **More integrations:** Voicemeeter, Spotify "now playing", Home Assistant helper, Elgato lights.
4. **App:** immersive full-screen deck, QR-code pairing, several saved servers, tablet layout.
5. **Desktop:** tray app with autostart, packaged builds, a visual multi-step editor, import and export, and encrypting `config.json` secrets with the OS keychain.
6. **Project:** CI running both test suites.
