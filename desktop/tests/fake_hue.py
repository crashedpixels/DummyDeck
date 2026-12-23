"""A pretend Philips Hue Bridge: HTTPS with its own certificate, pairing, the parts of CLIP v2 we use, and its event stream.

python3 fake_hue.py [port] runs it by itself; "press" on its input presses the button.
"""

import http.server
import json
import queue
import ssl
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

LIGHTS = {
    "l1": {"id": "l1", "type": "light", "metadata": {"name": "Desk"}, "on": {"on": True}, "dimming": {"brightness": 40.0},
           "color": {"xy": {"x": 0.4, "y": 0.4}}, "color_temperature": {"mirek": None}, "owner": {"rid": "d1", "rtype": "device"}},
    "l2": {"id": "l2", "type": "light", "metadata": {"name": "Shelf"}, "on": {"on": False}, "dimming": {"brightness": 80.0},
           "color": {"xy": {"x": 0.3, "y": 0.3}}, "color_temperature": {"mirek": 300}, "owner": {"rid": "d2", "rtype": "device"}},
}
OTHERS = {
    "g0": {"id": "g0", "type": "grouped_light", "on": {"on": True}},
    "g1": {"id": "g1", "type": "grouped_light", "on": {"on": True}},
    "home": {"id": "home", "type": "bridge_home", "children": [{"rid": "r1", "rtype": "room"}], "services": [{"rid": "g0", "rtype": "grouped_light"}]},
    "r1": {"id": "r1", "type": "room", "metadata": {"name": "Office"}, "children": [{"rid": "d1", "rtype": "device"}],
           "services": [{"rid": "g1", "rtype": "grouped_light"}]},
    "s1": {"id": "s1", "type": "scene", "metadata": {"name": "Relax"}, "group": {"rid": "r1", "rtype": "room"}, "status": {"active": "inactive"}},
}


class FakeBridge:
    KEY = "secret-key"

    def __init__(self, port: int = 0) -> None:
        self.pressed = False
        self.old = False  # a bridge without "signaling"
        self.changes = []
        self.items = json.loads(json.dumps({**LIGHTS, **OTHERS}))
        self.streams = []
        bridge = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a) -> None:
                pass

            def reply(self, status, data) -> None:
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def known(self) -> bool:
                if self.headers.get("hue-application-key") == bridge.KEY:
                    return True
                self.reply(403, {"errors": [{"description": "forbidden"}], "data": []})
                return False

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert self.path == "/api" and body["generateclientkey"] is True
                self.reply(200, [{"success": {"username": bridge.KEY, "clientkey": "x"}}] if bridge.pressed
                           else [{"error": {"type": 101, "address": "", "description": "link button not pressed"}}])

            def do_GET(self) -> None:
                if not self.known():
                    return
                if self.path == "/eventstream/clip/v2":
                    return self.stream()
                kind = self.path.removeprefix("/clip/v2/resource").strip("/")
                self.reply(200, {"errors": [], "data": [i for i in bridge.items.values() if kind in ("", i["type"])]})

            def stream(self) -> None:
                self.send_response(200)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                events: "queue.Queue" = queue.Queue()
                bridge.streams.append(events)

                def chunk(text: str) -> None:
                    raw = text.encode()
                    self.wfile.write(f"{len(raw):x}\r\n".encode() + raw + b"\r\n")
                    self.wfile.flush()

                chunk(": hi\n\n")
                while True:
                    event = events.get()
                    if event is None:
                        self.close_connection = True
                        return
                    text = f"id: 1:0\ndata: {json.dumps([event])}\n\n"
                    try:
                        chunk(text[:20])  # a message can arrive in pieces
                        chunk(text[20:])
                    except OSError:
                        return

            def do_PUT(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not self.known():
                    return
                kind, rid = self.path.removeprefix("/clip/v2/resource/").split("/")
                if bridge.old and "signaling" in body:
                    return self.reply(400, {"errors": [{"description": "invalid property signaling"}], "data": []})
                bridge.changes.append((kind, rid, body))
                item = bridge.items[rid]
                assert item["type"] == kind
                if "recall" in body:
                    body = {"status": {"active": "static"}}
                change = {k: v for k, v in body.items() if k in ("on", "dimming", "color", "color_temperature", "status")}
                item.update(change)
                self.reply(200, {"errors": [], "data": [{"rid": rid, "rtype": kind}]})
                if change:
                    bridge.send({"type": "update", "data": [{"id": rid, "type": kind, **change}]})

        folder = Path(tempfile.mkdtemp())
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=ecb5fafffe000000",
                        "-keyout", str(folder / "key"), "-out", str(folder / "cert")], check=True, capture_output=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(folder / "cert", folder / "key")
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *a: None  # clients that hang up
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.address = f"127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def send(self, event) -> None:
        for stream in self.streams:
            stream.put(event)


if __name__ == "__main__":
    fake = FakeBridge(int(sys.argv[1]) if len(sys.argv) > 1 else 0)
    print("BRIDGE", fake.address, flush=True)
    for line in sys.stdin:
        if line.strip() == "press":
            fake.pressed = True
        elif line.strip() == "old":
            fake.old = True
        print(json.dumps({"changes": fake.changes, "lights": {k: fake.items[k] for k in LIGHTS}}), flush=True)
