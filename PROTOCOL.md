# DummyDeck Wire Protocol v1.5

DummyDeck uses three local-network interfaces:

1. **UDP Discovery Beacon** (port `42069`): finds DummyDeck servers on the LAN.
2. **WebSocket JSON Control Channel** (TCP `8790`, path `/ws`): syncs deck layouts to phones and triggers actions.
3. **REST API** (TCP `8790`, `/api/*`): used by Config Studio.

Changes from v1 are marked **(1.1)**, **(1.2)**, **(1.3)** or **(1.5)**.

---

## 1. UDP LAN Discovery (port `42069`)

The client broadcasts a UTF-8 JSON packet to `255.255.255.255:42069` and to each local subnet's broadcast address:

```json
{ "type": "dummydeck_discover", "version": 1 }
```

The server replies to the sender's IP and port:

```json
{
  "type": "dummydeck_announce",
  "version": 1,
  "name": "Studio-PC",
  "ws_port": 8790,
  "ws_path": "/ws",
  "requires_pin": true
}
```

---

## 2. WebSocket Control Channel (`ws://<host>:<port>/ws`)

A standard RFC 6455 handshake. **(1.1)** The v1 server used a misspelled handshake GUID, so standard clients couldn't connect. That's fixed.

The server rejects the upgrade with HTTP `403` if the request carries an `Origin` header that doesn't match its `Host`, which blocks browser pages on other sites. Native clients send no `Origin`. The server answers HTTP `421` if `Host` isn't an IP address or a known name of the PC.

All frames are UTF-8 JSON objects with a `type` field.

### 2.1 Authentication (`auth` → `auth_ok` / `auth_error`)

The client must authenticate within **15 seconds** **(1.1)**, or the server closes the socket with code `4001`.

```json
{
  "type": "auth",
  "pin": "482910",
  "device_name": "Pixel 8 Pro",
  "client_version": "1.1.0",
  "active_profile_id": "streaming"
}
```

`active_profile_id` is optional **(1.1)**. A reconnecting client sends it to get back to the page it was on.

**Cast displays (1.7).** Instead of `pin`, a client may send `"cast_key"`: the deck-only key in `config.json`, which the Nest Hub integration puts in the link it casts (`/deck#cast=<key>&name=<display>`; the key stays in the URL fragment, so it never appears in HTTP requests). It gives the same deck access as the PIN, but is refused with `"client": "studio"` and is never accepted by the REST API. A wrong key gets `auth_error` with code `invalid_pin` and counts towards the rate limit. `--reset-pin` regenerates it.

On success:

```json
{
  "type": "auth_ok",
  "server_name": "Studio-PC",
  "server_version": "1.1.0",
  "shell_enabled": false,
  "profiles": [ /* full profiles array */ ],
  "active_profile_id": "default"
}
```

On failure the server sends `auth_error`, then closes the socket:

| `code` (1.1) | Close code | Meaning |
|---|---|---|
| `invalid_pin` | `4001` | Wrong PIN. |
| `rate_limited` | `4029` | Too many wrong PINs from this IP. `retry_after` gives the seconds to wait. |

```json
{ "type": "auth_error", "code": "invalid_pin", "message": "Invalid pairing PIN" }
```

Clients shouldn't retry automatically after `auth_error`.

### 2.2 Heartbeat (`ping` → `pong`)

```json
{ "type": "ping", "ts": 1765999580000 }
```
```json
{ "type": "pong", "ts": 1765999580000 }
```

Standard WebSocket ping/pong control frames work too.

### 2.3 Button Press (`press` → `action_result`)

```json
{ "type": "press", "profile_id": "default", "button_id": "btn_0_0" }
```

```json
{ "type": "action_result", "button_id": "btn_0_0", "ok": true, "message": "Pressed ctrl+shift+m" }
```

If the action switches pages (a `page` action, or a `multi` with a `page` step), the server first sends `set_profile` **to the pressing client only** **(1.1: v1 broadcast it to everyone)**:

```json
{ "type": "set_profile", "profile_id": "streaming" }
```

If the target page doesn't exist, `action_result` has `"ok": false`.

### 2.4 Page Selection (`set_profile`, client → server)

```json
{ "type": "set_profile", "profile_id": "streaming" }
```

This tells the server which page the client is showing. Each client has its own page **(1.1)**. There's no reply.

### 2.5 Live Layout Sync (`profiles_updated`)

When profiles are saved in Config Studio, the server pushes them to every authenticated client. `active_profile_id` is that client's current page, or the first page if its page was deleted.

```json
{ "type": "profiles_updated", "profiles": [ /* ... */ ], "active_profile_id": "default" }
```

### 2.6 Live Button State (`button_states`) (1.2)

Buttons whose action reports state (an OBS scene, a muted input, a DummyTuber expression…) carry an on/off value, keyed `"<profile_id>/<button_id>"`. Right after `auth_ok` the server sends every known state. After that it sends only changes:

```json
{ "type": "button_states", "states": { "default/btn_0_3": true, "streaming/str_1_2": false } }
```

A key whose value is `null` means its state is no longer known: the app disconnected, or the button changed. Clients should show it as a normal button.

### 2.6b Folders, page moves and cycle steps (1.5)

`set_profile` from the server now includes `can_go_back`. It's `true` while the phone is inside a folder:

```json
{ "type": "set_profile", "profile_id": "room", "can_go_back": true }
```

The server keeps a separate back trail for each phone:
- **Opening a folder** pushes the current page onto that phone's trail.
- **Back:** the phone sends `{ "type": "back" }`, or a pad with `{"type":"page","to":"back"}` is pressed, and the server returns the phone to the previous page. If a phone reconnects inside a folder, the trail is gone, so Back goes to the first normal page.
- **Tabs:** picking a tab (the phone sends `set_profile`) starts a fresh trail.

Cycle pads report which step they'll run on the next press. All clients get this, on connect and whenever a step changes:

```json
{ "type": "button_steps", "steps": { "dummytuber/dt_6": 1 } }
```

### 2.6c Live text and pictures (`live`)
```json
{ "type": "live", "text": { "battery": "74%", "ha:sensor.temp": "21°C" }, "images": { "main/song": "0123456789abcdef.jpg" } }
```
Sent after `auth_ok` when there's something to fill in, and on every change; each message replaces the last. Clients put `text` in place of `{name}` in labels, including the ones in `on` and `steps`, and leave names that aren't listed as they are. `images` are for pads without an image of their own, from `/images/<id>` like any other. The server keeps only the most recent ones, so a client shouldn't expect an old id to work.

### 2.7 Config Studio channel (1.3)

Config Studio opens the same WebSocket and authenticates with `"client": "studio"`:

```json
{ "type": "auth", "pin": "482910", "client": "studio", "device_name": "Config Studio" }
```

A Studio connection isn't counted as a phone. Besides `button_states` and `profiles_updated`, it receives:

```json
{ "type": "clients", "clients": [ { "device_name": "Pixel 8", "remote": "192.168.1.57:50112" } ] }
```

This is sent on connect and whenever a phone connects or leaves.

```json
{ "type": "integrations", "integrations": [ /* same objects as GET /api/integrations */ ] }
```

This is sent on connect and whenever an integration's status or settings change. Together these replace polling: an idle Studio makes no HTTP requests.

### 2.8 Errors

Invalid JSON or an unknown message `type` gets this reply, and the socket stays open:

```json
{ "type": "error", "message": "Unknown message type: 'foo'" }
```

---

## 3. REST API

Every `/api/*` request needs the PIN, as `X-DummyDeck-Pin: <pin>` or `Authorization: Bearer <pin>`. The one exception is `GET /api/info`. **(1.1)** v1 skipped the PIN for requests from localhost. That allowed any website to trigger actions, so it was removed.

Request rules:
- `Host` must be an IP address, `localhost`, the PC's hostname, `<hostname>.local`, or a name given with `--allowed-host`. Otherwise the server answers `421`.
- A request with an `Origin` header must be same-origin. Otherwise the server answers `403`.
- `POST` and `PUT` bodies must be `Content-Type: application/json`. Otherwise the server answers `415`.
- A wrong PIN counts toward the same per-IP rate limit as WebSocket auth. A locked-out IP gets `429`.

| Endpoint | Description |
|---|---|
| `GET /api/info` | Server name, version, port, LAN IPs and `shell_enabled`. Adds `connected_clients` when the PIN is supplied or the request comes from the PC itself, and `pin` only for requests from the PC itself. |
| `GET /api/profiles` | `{ "profiles": [...] }` |
| `PUT /api/profiles` | Body `{ "profiles": [...] }`. Validates, saves atomically and broadcasts `profiles_updated`. Returns `400` with `error` if validation fails. |
| `POST /api/test` | Body `{ "action": {...} }`. Runs one action on the PC and returns `{ "ok", "message" }`. If the action made a picture (DummyTuber's `snapshot`), it is stored and `image` holds its id. |
| `POST /api/images` **(1.5)** | Body `{ "data": "<base64>" }` with a PNG, JPEG, WebP or GIF up to 1.5 MB. Returns `{ "id": "<16 hex>.<ext>" }`. Ids are content hashes, so the same image always gets the same id. |
| `GET /images/<id>` **(1.5)** | Serves a stored image. No PIN is needed: ids are unguessable, and the Host and Origin checks still apply. Cached as immutable. |
| `POST /api/press` | Body `{ "profile_id", "button_id" }`. Presses a pad for another app and returns `{ "ok", "message" }`. A cycle pad moves on, and page and folder pads move every connected phone. Pads that run a DummyTuber rule are refused, because a rule can press pads and the two could loop. |
| `GET/PUT /api/game-rules` | `{ "rules": [{ "game": name or "*", "start": target, "stop": target }] }`: what to do when DummyLauncher starts or ends a game. A target is `null`, `{ "page": id }`, `{ "page": id, "button": id }` or, for `stop`, `{ "back": true }`. `*` is for games without their own rule. |
| `GET/PUT /api/triggers` | `{ "triggers": [{ "when": { "type": app, "op": op }, "start": target, "stop": target }] }`: what to do when an app's state turns on or off. `op` is one of the app's `triggers` in `/api/integrations`. For controller buttons, `when` is `{ "type": "dummypsc", "op": "combo", "combo": "ps+triangle" }`, with only a `start`. Targets are as in game rules, without `back`. |
| `GET /api/button-states` **(1.2)** | `{ "states": { "profile/button": bool } }` for every button with a known state. |
| `GET /api/integrations` **(1.2)** | Every integration: `name`, `title`, `enabled`, `status` (`connected`, `connecting`, `waiting`, `needs setup`, `disconnected`, `error`, `disabled`), `status_message`, `settings` (secrets masked as `••••••••`), `fields`, `ops` (actions and their params), `has_login`, `extra`. |
| `GET/PUT /api/integrations/<name>` **(1.2)** | Read one, or update it with `{ "enabled": bool, "settings": {...} }`. Sending the mask leaves a secret unchanged. The integration reconnects. |
| `GET /api/integrations/<name>/options` **(1.2)** | Choices from the live app, e.g. `{ "options": { "scenes": [...], "inputs": [...] } }`. |
| `POST /api/integrations/<name>/login` / `logout` **(1.2)** | Twitch: starts the device sign-in and returns `user_code` and `verification_uri`. Discord: opens Discord's Authorize popup and waits for it. |

---

## 4. Profile & Button Schema

```json
{
  "id": "default",
  "name": "General",
  "rows": 3,
  "cols": 4,
  "buttons": [
    {
      "id": "btn_0_0",
      "row": 0,
      "col": 0,
      "label": "Mute Mic",
      "icon": "🎙️",
      "color": "#EF4444",
      "action": { "type": "discord", "op": "mute", "mode": "toggle" }
    }
  ]
}
```

Limits:
- 1–8 rows and 1–10 columns.
- Labels up to 40 characters, icons up to 16.
- Colours are `#RRGGBB`; an invalid colour becomes `#334155`.
- Profile IDs and button IDs (within a profile) must be unique.

Action types: `none`, `url`, `webhook`, `shell`, `page`, `delay` and `multi`. Older versions also had `hotkey` and `text`, which pressed keys. Saved ones are read as the matching `music` action, or as `none` with the old value in `was`. **(1.2)** Also the app types `obs`, `vts`, `dummytuber`, `dummypsc`, `dummylauncher`, `twitch`, `discord`, `goxlr`, `goxlr_app`, `streamerbot`, `homeassistant` and `music`. A saved `deckycord` action, which older versions had, is read as the matching `discord` one. They need an `op`, plus that action's parameters, and most on/off actions take `mode` (`toggle`, `on` or `off`). `GET /api/integrations` lists every op and its parameters. Example:

```json
{ "type": "obs", "op": "mute", "input": "Mic/Aux", "mode": "toggle" }
```

**(1.5) Pad looks, folders and cycles**

These are optional button fields:
- `image`: an image id from `POST /api/images`.
- `image_mode`: `"fill"` (the default) makes the image cover the whole pad, with the label over it. `"icon"` shows it in place of the emoji.
- `on`: a look override used while the button's state is on, for example `{"label": "Muted", "icon": "🔇", "color": "#475569", "image": "…"}`. Any field left out keeps the pad's own.

Pages take `"folder": true`. A folder opens from a pad and doesn't show as a tab. A deck must keep at least one normal page.

New actions:
- `{"type": "folder", "value": "<folder page id>"}` opens a folder (see 2.6b).
- `{"type": "page", "to": "next" | "prev" | "back" | "home"}` is a relative page move. Next and previous skip folders and wrap around.
- `{"type": "cycle", "steps": [{"action": {...}, "label"?, "icon"?, "color"?, "image"?}, ...]}` holds 1–16 steps. Each press runs the next step. A step's look fields override the pad's while it's next. A failed step isn't skipped, so the next press retries it. Cycles can't be nested.

`webhook` takes these fields:
- `url` (or `value`): the target `http(s)` URL.
- `method`: `GET`, `POST` (default), `PUT`, `PATCH` or `DELETE`.
- `headers` **(1.1)**: an object of header names and values, e.g. `{"Authorization": "Bearer …"}`.
- `body`: an object or a string. A string that parses as JSON is sent as `application/json`; anything else is sent as `text/plain`.

`multi` takes `steps`, an ordered list of up to 50 actions. Sequences can be nested up to 4 levels deep. The sequence stops at the first failed step.

`delay` takes `value`, in milliseconds (0–30000).
