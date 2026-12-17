# DummyDeck Wire Protocol v1.1

DummyDeck uses three local-network interfaces:

1. **UDP Discovery Beacon** (port `42069`): finds DummyDeck servers on the LAN.
2. **WebSocket JSON Control Channel** (TCP `8790`, path `/ws`): syncs deck layouts to phones and triggers actions.
3. **REST API** (TCP `8790`, `/api/*`): used by Config Studio.

Changes from v1 are marked **(1.1)**.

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

### 2.6 Errors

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
| `POST /api/test` | Body `{ "action": {...} }`. Runs one action on the PC and returns `{ "ok", "message" }`. |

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
      "action": { "type": "hotkey", "value": "ctrl+shift+m" }
    }
  ]
}
```

Limits:
- 1–8 rows and 1–10 columns.
- Labels up to 40 characters, icons up to 16.
- Colours are `#RRGGBB`; an invalid colour becomes `#334155`.
- Profile IDs and button IDs (within a profile) must be unique.

Action types: `hotkey`, `url`, `webhook`, `text`, `shell`, `page`, `delay` and `multi`.

`webhook` takes these fields:
- `url` (or `value`): the target `http(s)` URL.
- `method`: `GET`, `POST` (default), `PUT`, `PATCH` or `DELETE`.
- `headers` **(1.1)**: an object of header names and values, e.g. `{"Authorization": "Bearer …"}`.
- `body`: an object or a string. A string that parses as JSON is sent as `application/json`; anything else is sent as `text/plain`.

`multi` takes `steps`, an ordered list of up to 50 actions. Sequences can be nested up to 4 levels deep. The sequence stops at the first failed step.

`delay` takes `value`, in milliseconds (0–30000).
