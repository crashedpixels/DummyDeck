# App integrations: setup guide

DummyDeck connects to your streaming apps itself. Their actions then show up in Config Studio's pad editor, and buttons that have an on/off state light up on your phone (a yellow ring with an **ON** badge).

Open **Config Studio → Integrations**, tick **Enabled**, fill in the fields and press **Save & Connect**. The badge then shows **Connected**, **Waiting** (it needs something from you), **Needs setup** or **Error**, with the reason underneath. Settings are saved in `desktop/config.json` on your PC, so keep that file private.

DummyDeck reconnects by itself whenever an app is closed and opened again.

| App | What buttons can do | Lights up when… |
|---|---|---|
| OBS Studio | Switch scene, mute/unmute audio, set volume, show/hide source, filter on/off, play or stop media, change text, save a screenshot, record, chapter marks, pause, stream, replay buffer, save replay, virtual cam, studio-mode transition | Scene is live, source muted or visible, filter on, recording, streaming… |
| VTube Studio | Trigger hotkey, expression on/off, load model, show/hide an item, visual effects preset, color the model, move, resize or rotate it | Expression active, model loaded, item shown, effects on |
| Warudo | Run a blueprint | — |
| DummyTuber | Expression (optionally for some seconds), clear, reaction, throw or drop emoji and chat emotes on the avatar, camera (face, upper body, full), motion, background, lighting, hold or release a parameter, run rule, avatar picture on the pad, hold your controller, change its look for a while, re-center, show/hide UI, post to Discord | Expression active, holding the controller |
| DummyController | Battery level, lightbar color, flash the lightbar, rumble now, brightness, controller type (Sony/Xbox), rumble, motion sensors, turn off when idle, hide the real controller, turn the controller off | Battery low, that color or type is set, switch is on |
| DummyLauncher | Start a game from your library | The game is running, however it was started |
| Steam | Start an installed game | The game is running, however it was started |
| Twitch | Clip, marker, chat message, title, category (also the running game's), ad, delay the next ad, raid, shoutout, chat modes, polls, predictions, announcements, Shield Mode, on-air light | Live, ads running, chat mode or Shield Mode on |
| Discord | Mute, deafen, push-to-talk mode, mic and output volume, join or leave a voice channel, in-call light | Muted, deafened, PTT, in that channel, in a call on any of your devices |
| GoXLR Utility | Fader mute, mic (cough) mute, effects (FX, megaphone, robot, hard tune), profile, mic profile, volume | Muted, effect on, profile loaded |
| GoXLR App (official) | Load profile, routing table | (it doesn't report its state) |
| Streamer.bot | Run any action | — |
| Home Assistant | Switch devices on/off, light color and brightness, run scenes, scripts, automations and buttons, send events | The device is on |
| Music and volume | Play/pause with the song's cover on the pad, next, previous, volume up/down, mute sound, mute microphone, soundboard | Playing, muted |
| Philips Hue | On/off, color, brightness, warmth, brighter/dimmer, scene, flash | Lights on, scene active |
| Elgato Key Light | On/off, brightness, warmth, brighter/dimmer | On |
| WLED | On/off, color, brightness, load a preset | On, that preset is loaded |
| Nanoleaf | On/off, color, brightness, show an effect | On, that effect shows |
| Govee, LIFX | On/off, color, brightness | On |
| Timer | Countdown, add time | Countdown running |
| Heart rate (Pulsoid, HypeRate) | Heart rate on the pad and in OBS | Your heart rate is high |
| This PC | Lock, sleep, keep the screen on, Do Not Disturb, temperature, power profile, battery of a headset, mouse or keyboard | Screen kept on, Do Not Disturb on, too hot, that profile is active, battery low |
| MIDI controllers | Keys and buttons press pads, knobs and sliders set volumes | |

Every on/off action has a **Mode**: `toggle`, `on` or `off`. Use `on`/`off` in multi-step sequences so a step always ends in the same state.

## Live text on pads
Put a name in braces in a pad's label and it shows the current value, e.g. `Pad {battery}` → `Pad 74%`. The pad editor lists the names of the apps you've switched on; click one to add it. A **–** means there's nothing to show right now.

| Write | Shows | From |
|---|---|---|
| `{battery}` | Controller battery, ⚡ while charging | DummyController |
| `{game}` | Running game | DummyLauncher or Steam |
| `{viewers}`, `{uptime}` | Viewers, time live (hours:minutes) | Twitch |
| `{ad}` | Time until the next ad, then how long ads still run | Twitch |
| `{battery:G_Pro_X}` | Battery of a connected device; the editor lists yours | This PC |
| `{cpu}`, `{gpu}`, `{ram}` | How busy the processor and graphics card are, memory in use | This PC |
| `{cpu:temp}`, `{gpu:temp}` | Their temperature in °C | This PC |
| `{heart}` | Heart rate | Pulsoid or HypeRate |
| `{timer}`, `{clock}` | Countdown, time of day | Timer |
| `{voice}` | Voice channel you're in | Discord |
| `{scene}` | Live scene | OBS Studio |
| `{song}`, `{artist}` | What's playing | Music |
| `{ha:sensor.living_room}` | Any entity's state | Home Assistant |

## When something happens
At the top of **Integrations** you can have a pad pressed, or a page shown, by itself:
- **Discord:** muted, deafened, in a call. For example, press an avatar expression's pad (Mode **on**) when you mute, and the same expression with Mode **off** when you unmute.
- **Microphone or sound muted on this PC** (in every app), through Music and volume.
- **Streaming, recording or virtual camera** in OBS, or **live** on Twitch, or **ads running** there.
- **Heart rate** goes above a number you choose. For example, press an avatar expression's pad.
- **Countdown:** press a pad when it ends, e.g. to switch from "Starting soon" to your main scene.
- **Do Not Disturb** is switched on in DummyDeck.
- **MIDI key or button, knob or slider**: press or move it, then click **Use the last one**. A knob sets the volume of all sound or of one app.
- **Controller buttons**, through DummyController: hold PS, Create/Share, Options or the touchpad and press another button, or just press the mute button. The game gets those buttons too, and Steam has its own uses for the PS button, so Create or the touchpad may suit you better.

The pads can be on any page. A rule that keeps setting itself off is paused after 8 presses in 20 seconds.

## Go live
In the pad editor, choose **Go live (ready-made sequence)** as the action. It makes a sequence from the apps you've switched on: set the Twitch category to the running game (or Just Chatting), clear the avatar's expressions and re-center it, switch on your lights (Hue, Key Lights, WLED, Nanoleaf, Govee, LIFX), then start streaming in OBS. Only the stream has to work; the other steps may fail. OBS itself must already be open.

---

## OBS Studio
1. In OBS: **Tools → WebSocket Server Settings → Enable WebSocket server**.
2. Click **Show Connect Info** and copy the password.
3. In DummyDeck: host `127.0.0.1`, port `4455`, then paste the password.

Needs OBS 28 or newer (obs-websocket v5 is built in). If OBS runs on another PC, use that PC's IP.

- **Play media source** plays a sound or video you've added to a scene, e.g. an airhorn.
- **Save a screenshot** puts a PNG of the live scene in OBS's recording folder.
- **Chapter mark** needs OBS 30.2 or newer and the Hybrid MP4 recording format.

## VTube Studio
1. In VTube Studio: **Settings → General → Start API** (port 8001).
2. In DummyDeck: enable, then **Save & Connect**.
3. VTube Studio shows a popup asking to allow the "DummyDeck" plugin. Click **Allow**.

The token is saved automatically. To revoke access, remove DummyDeck from VTube Studio's plugin list.

- **Items** are the ones in VTube Studio's own Items folder. Size 32 is its usual size.
- **Visual effects** are the presets you saved there. They work on Windows and macOS only.
- **Color the model** goes back to normal when DummyDeck disconnects. To color one part, enter some of its name, e.g. `hair`.

## Warudo
1. In a Warudo blueprint, add an **On WebSocket Action** node, give it an action name such as `Throw`, and connect what should happen (throw a prop, change expression, switch camera).
2. In DummyDeck: enable, then **Save & Connect**. Warudo listens on port 19190.
3. Make a pad: **Warudo → Run blueprint**, with exactly the same action name.

Warudo doesn't answer, so a pad says it worked even when no blueprint has that name.

## DummyTuber
The easiest way is to press **Add DummyTuber page to DummyDeck** in DummyTuber. It needs the DummyDeck PIN once, then sets this integration up for you (port and token) and adds a page of buttons.

To set it up by hand: in DummyTuber, turn on **Stream integrations → Control API**, then copy its port (default 18765) and token, if you set one, into DummyDeck.

**From DummyTuber to DummyDeck:** a DummyTuber rule can also press a pad here ("Press DummyDeck pad" in its rule editor). A raid on Twitch can then switch your OBS scene, flash your controller's lightbar or run anything else a pad can do.

**Avatar pictures:** in the pad editor, **Avatar picture** takes a picture of your avatar as it looks now, e.g. with the expression the pad switches on. The action **Avatar picture on this pad** takes a new one on each press. As the last step of a sequence, put a delay of about 500 ms before it so the expression has time to show.

**Hold your controller** puts a controller that moves with yours in the avatar's hands. DummyController must be running too.

## DummyController
Open DummyController (called psctrl up to 0.7) on this PC and leave it open or in the tray (from 0.4 on, it only runs while the app does; **Start at Login** is in its tray menu). Then enable the integration. The default port is 8741.

- **Hide real controller** lights up only if hiding works. If it's switched on but the light stays off, its window says why.

- **Flash lightbar** puts the previous color back afterwards. Lightbar brightness and "off when idle" in DummyController still apply.
- DummyController remembers the lightbar color and whether the real controller is hidden. The other settings last until its daemon restarts.

## DummyLauncher
Open DummyLauncher once on this PC so DummyDeck can find it, then enable the integration. DummyLauncher doesn't have to stay open. If you move it, open it once more. Games keep running when DummyDeck stops.

**When a game starts or ends** (on the DummyLauncher card under Integrations): pick a game, or "Any other game", and what happens when it starts and ends. DummyDeck can show a page on every phone, or press a pad, e.g. one that changes your avatar's expression. **Go back to the page from before** leaves phones alone if someone has moved to another page in the meantime. This works however you start the game: from a pad, DummyLauncher's window, Steam or the app menu. DummyDeck notices within about 4 seconds, and ignores games that were already running when it started.

## Steam
Switch it on; there's nothing to set up. It lists the games installed in Steam (the normal version and the Flatpak) and notices when one runs, however you started it. The rules under **When a game starts or ends**, `{game}` and Twitch's **Set category to the running game** work for both Steam and DummyLauncher. With both switched on, the rules are on the DummyLauncher card.

Non-Steam games you added to Steam yourself aren't included.

## Twitch
Twitch requires each tool to have an "application". It's free and takes about two minutes:
1. Go to https://dev.twitch.tv/console/apps and click **Register Your Application**.
2. **Name:** anything unique, e.g. `DummyDeck-<yourname>`. **OAuth Redirect URL:** `http://localhost`. **Category:** Application Integration. **Client Type: Public**.
3. Open the app and copy its **Client ID**. You don't need a secret. If you already made one for DummyTuber, you can reuse that Client ID.
4. In DummyDeck: paste the Client ID, enable, **Save & Connect**, then press **Sign in**.
5. The card shows a code. Open the link (twitch.tv/activate), enter the code and approve.

DummyDeck asks for these permissions: clips, stream markers, title/category, ads, raids, chat messages, shoutouts, chat settings, polls, predictions, announcements, Shield Mode and the ad schedule. It refreshes its sign-in by itself. Use **Sign out** to revoke it.

- **Ads:** put `{ad}` in a pad's label for a countdown to the next automatic ad. **Delay next ad** moves it back 5 minutes, as often as Twitch allows. This needs an Affiliate or Partner channel.
- **Signed in before polls, predictions or the ad countdown were added?** Press **Sign out**, then **Sign in** once, so Twitch can allow the new actions. The others keep working without it.
- **Polls and predictions** need an Affiliate or Partner channel. Separate the answers with `/`, e.g. `Win / Lose`.

## YouTube
DummyDeck has no YouTube integration: Google's API needs a project of your own and limits requests per day. To react to Super Chats and new members, connect Streamlabs in **DummyTuber** and add a rule with **Press DummyDeck pad**.

## Discord
Discord reports mutes, deafens and calls the moment they change, so pads and lights follow whatever you mute with. This includes a call on **another device**, such as a Steam Deck with DeckyCord, as long as it's in a voice channel of a server you're in and Discord's desktop app is open on this PC. DummyDeck watches the first 150 voice channels. Discord lets only the device that's in the call mute it, so a mute pad then lights up but can't change it.

Discord only lets approved apps or up to **50 testers listed on the app** control voice settings over its local API (RPC). Elgato's plugin is approved; DummyDeck works by making **you** a tester of your own app:
1. Go to https://discord.com/developers/applications and click **New Application** (any name).
2. Under **OAuth2**:
   - copy the **Client ID**;
   - click **Reset Secret** and copy the **Client Secret**;
   - under **Redirects**, add `http://localhost`.
3. Under **App Testers** (sometimes under **App Settings**), add your Discord username, then accept the invite Discord emails you.
4. In DummyDeck: paste the ID and secret, enable, **Save & Connect**. The Discord **desktop app** must be running.
5. Press **Sign in**. Discord shows an **Authorize** popup; click it.

Notes:
- Discord resets any voice setting an app changed when that app disconnects. DummyDeck stays connected while it runs, but stopping the DummyDeck server undoes its mute or deafen.
- Only one app at a time can change Discord voice settings over RPC.
- **To find a voice channel ID:** in Discord **Settings → Advanced → Developer Mode**, then right-click the channel → **Copy Channel ID**.
- **If the sign-in step fails with "invalid_client" or similar:** check the secret, the redirect URL, and that you accepted the tester invite.

## GoXLR
**GoXLR Utility** (recommended, full control and live state):
1. Install it from https://github.com/GoXLR-on-Linux/goxlr-utility (Windows and Linux).
2. In DummyDeck: host `127.0.0.1`, port `14564`. Leave **Device serial** empty unless you have more than one GoXLR.

**Official GoXLR App** (TC-Helicon): it has no public API. Its Stream Deck support works by connecting *out* to port 6805, where DummyDeck stands in for Elgato's plugin. The setup:
1. Close Elgato's Stream Deck software, because both use port 6805.
2. In DummyDeck: enable **GoXLR App (official)** and **Save & Connect**. It shows "Waiting for the GoXLR App".
3. In the GoXLR App: open the Stream Deck setting and click **Connect to Stream Deck**. The GoXLR App only does this at startup or when clicked.

Only **profile changes** and the **routing table** are supported. They're the parts of this protocol the community has worked out ([goxlr-bridge](https://github.com/dmarcak/goxlr-bridge), [GoXLR-TouchPortal-Plugin](https://github.com/oddbear/GoXLR-TouchPortal-Plugin)). Mute and effects need GoXLR Utility.

## Streamer.bot
1. In Streamer.bot: **Servers/Clients → WebSocket Server → Start Server** (default `127.0.0.1:8080`, endpoint `/`). Tick **Auto Start**.
2. If you turned on authentication there, copy the password into DummyDeck.
3. The action list in Config Studio is filled from Streamer.bot.

## Home Assistant
1. In Home Assistant, open your profile (your name, bottom left) → **Security** → **Long-lived access tokens** → **Create token**, and copy it.
2. In DummyDeck: enter the address you open Home Assistant with, e.g. `http://homeassistant.local:8123`, paste the token, enable, **Save & Connect**.

To have lights react to a raid, going live or a game, make a pad for the scene, then press it from a DummyTuber rule, **When something happens** or a DummyLauncher game rule. **Send event** needs a token from an administrator; your automations can use it as an *event* trigger.

## Music and volume
Works with Spotify, browsers and most other players on **Linux**. It's on from the start and needs no setup. A **Play/pause** pad without its own image shows the song's cover; add `{song}` to its label for the title.

**Mute microphone** mutes your default microphone for every app at once, and lights up however it was muted. To mute only one app, use its own mute (Discord, OBS).

**One app's volume:** **App louder/quieter**, **Set app volume** and **Mute app** change just that app, e.g. Discord or your browser. An app is only listed while it plays sound. **Running game** is whichever game runs now, if Steam or DummyLauncher started it.

**Soundboard:** put `.wav`, `.ogg`, `.flac` or `.mp3` files in the **Sounds folder** (`Music/Soundboard` in your home folder unless you change it), then choose **Play sound** on a pad. They play on this PC's default output; for viewers to hear them, OBS must capture that (Desktop Audio).

## Timer
On from the start, no setup. Put `{timer}` in the pad's label to see the countdown. Pressing the pad again stops it. **When something happens → Countdown running** can press a pad when it starts and when it ends.

## Heart rate
Your watch or chest strap sends to Pulsoid or HypeRate, and DummyDeck gets every new number from there at once.

**Pulsoid**, either way:
- **Sign in:** create an API client at https://pulsoid.net/ui/api-clients, paste its **Client ID**, enable, **Save & connect**, then press **Sign in** and approve DummyDeck on the page it links to.
- **Token:** make one at https://pulsoid.net/ui/keys and paste it as the access token. No sign-in needed.

**HypeRate** has no sign-in for other apps. Enter the **ID** its app shows, and an **API key**, which you request at https://hyperate.io/api. The ID `internal-testing` sends made-up numbers, to try it out.

For both:
- Put `{heart}` in a pad's label to show the number. The pad lights up from the **High from** number, and **When something happens** can press another pad then.
- **On stream:** add a text source in OBS, switch on the OBS integration, and enter the source's name under **Show in OBS text source**. The text disappears when the monitor stops sending.
- **Sign out** makes DummyDeck forget Pulsoid's token. To cancel its access, remove it in your Pulsoid account.

## Philips Hue
Needs a Hue Bridge (the square one, not a Bluetooth-only setup). No online account is involved.
1. Enable it and press **Save & connect**. If DummyDeck can't find the bridge, enter its address (Hue app: **Settings → Hue Bridges**).
2. Press **Sign in**, then the round button on the bridge within a minute.

- **Flash** blinks in a color for some seconds; the bridge then puts the lights back. Bridges without this feature do a short pulse in the current color.
- **Scenes** are the ones saved in the Hue app, listed as `Room: Scene`.
- DummyTuber pairs with the bridge itself, so its rules can change lights on Twitch and YouTube events without DummyDeck.

## Elgato Key Light and WLED
Switch the integration on. DummyDeck looks for lights on your network by itself. If it finds none, enter the light's address: the Elgato app shows it in the light's settings, WLED in **Config → WiFi Setup**. Give the light a fixed address in your router so it doesn't change.

Leave **Light** empty on a pad to control all of them. The lights answer anyone on your home network and have no password of their own.

## Nanoleaf, Govee and LIFX
All three are controlled over your home network, without an account. DummyDeck looks for them by itself; otherwise enter the address from the light's app or your router.
- **Nanoleaf:** press **Sign in**, then hold the power button on the lights for 5-7 seconds until they flash. **Effects** are the ones saved on the lights. Works with the panels (Shapes, Canvas, Lines, Elements, Light Panels), not with Essentials bulbs and strips.
- **Govee:** in the Govee Home app, open the light's settings and switch on **LAN Control**. Lights without that switch can't be controlled this way. They're listed by model and the end of their hardware address, because Govee doesn't pass on the name you gave them. Only one program on this PC can control Govee lights this way at a time.
- **LIFX:** nothing to set up.

## This PC
**Linux** only. It's on from the start and needs no setup or permission.
- **Keep the screen on** lasts until you switch it off or DummyDeck stops. With **When something happens**, it can follow streaming in OBS.
- **Battery** shows devices that report it to your desktop: if GNOME or KDE shows its battery, DummyDeck can too. The pad lights up at 20% or less.
- **Do Not Disturb** works in KDE Plasma and GNOME. Tick **Do Not Disturb while live** to have it follow your stream, as seen by OBS or Twitch.
- **Temperatures and use** come from the Linux kernel, or from NVIDIA's driver. A **–** means this PC doesn't report that one.
- **Power profile** needs the desktop's own power mode switch (GNOME and KDE usually have one).

## MIDI controllers
**Linux** only. Switch it on and plug in the controller; it's found by itself. Then add a rule at the top of **Integrations**, under **When something happens**. Only one program can use a MIDI controller this way at a time, and DummyDeck can't light up its buttons.

## Nest Hub (Google Cast displays)
Shows the deck on a Google Nest Hub, Nest Hub Max or other Cast display, so it can sit on your desk in place of a phone. It works without the Android app.

1. In Config Studio → Integrations → **Nest Hub**, type the display's name exactly as the Google Home app shows it (e.g. `Office display`), turn it on and press **Save & connect**. If you leave the name empty, the card lists the displays it can see.
2. The deck appears on the display. DummyDeck casts it again after 30 seconds if the display goes back to its clock or photo frame (turn off **Re-cast** to stop that).
3. Optional pad: **Nest Hub → Cast deck** (toggle, on or off). It lights up while the deck is showing. **Mute the cast chime** silences the sound a display makes when casting starts.

Good to know:
- **Touch:** taps on the deck press pads if your display passes touches through to cast pages. Google doesn't guarantee this for DashCast (the public "show a web page" Cast app DummyDeck uses), so **test it on your display**. If taps don't register, the display still works as a live status screen: page tabs, pads and their ON lights stay in sync.
- **Security:** the display gets a deck-only **cast key**, never your PIN. The key can press pads but can't open Config Studio or change anything. `--reset-pin` replaces the PIN and the key; re-cast afterwards.
- **Network:** the PC finds displays with mDNS (UDP port 5353) and talks to them on port 8009. The display must reach the PC on port 8790. If the deck doesn't load, allow that port in the PC's firewall, or set **This PC's address** when the PC has several network adapters (VPNs and virtual machines add them).
- Turning the integration off, or quitting DummyDeck, takes the deck off the display.

---

## How well each one is tested
Every integration is tested automatically against a simulated version of the app that speaks its real protocol (`desktop/tests/test_integrations.py`). That includes OBS's and Streamer.bot's password challenge, VTube Studio's Allow flow, Twitch's device sign-in and token refresh, Discord's IPC framing and sign-in, GoXLR Utility's status patches, and the GoXLR App's connection. None of them has been tried against the real apps yet. Confidence by app:

- **High** (protocols are publicly documented): OBS (also run against real OBS 30, except chapter marks), VTube Studio, DummyTuber (tested end to end with DummyTuber's own code), Twitch.
- **Medium:**
  - Discord RPC: documented, but Discord's approval rules for testers change from time to time.
  - Streamer.bot's WebSocket handshake.
  - GoXLR Utility: built from its source code and its own Stream Deck plugin.
- **Medium:** Philips Hue and Pulsoid. Built from their documentation and tested against simulated ones.
- **Lower:** HypeRate. Its message format comes from search excerpts of its documentation, and it was tested against a simulated one.
- **Lower:** Warudo. The message format comes from its community's guides, and it was not tried with Warudo itself.
- **Medium:** Elgato Key Light and WLED. Built from their published interfaces and tested against simulated lights, not real ones.
- **Medium:** Nanoleaf, Govee and LIFX. Built from their published interfaces and tested against simulated lights, not real ones.
- **Medium:** Steam. Its library files and running games were simulated; it was not tried with Steam itself.
- **Medium:** Do Not Disturb, temperatures and MIDI. Tested against simulated desktops, sensors and controllers, not real ones.
- **Medium:** Nest Hub. DummyDeck speaks Google Cast itself. That is tested against a simulated display and compared with Google's own message format, and the cast page was checked in a browser at the Nest Hub's 1024×600 size with touch input. A real display, and whether its touch input reaches the page, still need checking.
- **Lower:** the official GoXLR App. The protocol is reverse-engineered by the community and not documented.

If something doesn't work with your real app, the card's message and the server log (`--verbose`) show what was sent and why it failed.
