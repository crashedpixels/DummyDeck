# OpenDeck Wire Protocol v1

OpenDeck uses two lightweight local-network protocols:

1. **UDP Discovery Beacon** (port `42069`) — Finds OpenDeck desktop servers on the LAN.
2. **WebSocket JSON Control Channel** (TCP port `8765`, path `/ws`) — Syncs deck layouts and triggers actions.

---

## 1. UDP LAN Discovery (Port `42069`)

The Android client broadcasts a UTF-8 JSON packet to `255.255.255.255:42069`:

```json
{ "type": "opendeck_discover", "version": 1 }
```

The desktop server responds directly to the sender's IP/port:

```json
{
  "type": "opendeck_announce",
  "version": 1,
  "name": "Studio-PC",
  "ws_port": 8765,
  "ws_path": "/ws",
  "requires_pin": true
}
```

---

## 2. WebSocket Control Channel (`ws://<host>:<port>/ws`)

All frames are UTF-8 JSON objects with a `type` field.

### 2.1 Authentication (`auth` -> `auth_ok` / `auth_error`)

Immediately after opening the socket, the client sends:

```json
{
  "type": "auth",
  "pin": "482910",
  "device_name": "Pixel 8 Pro",
  "client_version": "1.0.0"
}
```

Server replies on success:

```json
{
  "type": "auth_ok",
  "server_name": "Studio-PC",
  "shell_enabled": false,
  "profiles": [ /* full profiles array */ ],
  "active_profile_id": "default"
}
```

On invalid PIN, the server replies with `auth_error` and closes with code `4001`:

```json
{ "type": "auth_error", "message": "Invalid pairing PIN" }
```

### 2.2 Heartbeat (`ping` -> `pong`)

```json
{ "type": "ping", "ts": 1765999580000 }
```
```json
{ "type": "pong", "ts": 1765999580000 }
```

### 2.3 Button Press (`press` -> `action_result`)

Client triggers a button by profile and slot ID:

```json
{
  "type": "press",
  "profile_id": "default",
  "button_id": "btn_0_0"
}
```

Server executes the action and replies:

```json
{
  "type": "action_result",
  "button_id": "btn_0_0",
  "ok": true,
  "message": "Executed hotkey ctrl+shift+m"
}
```

If the action is `type: "page"`, the server also broadcasts:

```json
{
  "type": "set_profile",
  "profile_id": "streaming"
}
```

### 2.4 Live Layout Sync (`profiles_updated`)

Whenever profiles are edited in the desktop Config Studio, the server pushes the updated list to all authenticated Android clients:

```json
{
  "type": "profiles_updated",
  "profiles": [ /* full profiles array */ ],
  "active_profile_id": "default"
}
```

---

## 3. Profile & Button Schema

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
      "action": {
        "type": "hotkey",
        "value": "ctrl+shift+m"
      }
    }
  ]
}
```

Action types: `hotkey`, `url`, `webhook`, `text`, `shell`, `page`, `delay`, `multi`.

For `webhook`, `action` accepts:
- `url` (or `value`): Target URL
- `method`: `GET` | `POST` | `PUT` (default `POST`)
- `body`: Optional JSON/string payload

For `multi`, `action` accepts:
- `steps`: Ordered list of sub-action objects.
