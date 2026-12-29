#!/usr/bin/env python3
"""DummyDeck desktop launcher: starts the server and shows a small control window.

The window shows the pairing PIN, the address phones and tablets use, and what
is connected, with buttons for Config Studio and the browser deck. Closing it
stops the server. This is what the AppImage runs; it works from a source
checkout too:  python3 desktop/dummydeck_app.py

    dummydeck_app.py [server options]       window + server (options go to the server)
    dummydeck_app.py --server [options]     server only, in this terminal (no window)

Settings live in $DUMMYDECK_DATA, else $XDG_DATA_HOME/dummydeck, else
~/.local/share/dummydeck. If DummyDeck is already running on the port, the
launcher just opens Config Studio.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

import qr

HERE = Path(__file__).resolve().parent
SERVER = HERE / "dummydeck_server.py"
ICON = HERE / "static" / "icons" / "icon-192.png"

BG, PANEL, LINE, INK, MUTED, YELLOW, GREEN, RED = (
    "#151c23", "#24272c", "#3b4045", "#eff0f1", "#bdc3c7", "#f2c21b", "#8fbb57", "#ec5f6c",  # SteamOS Vapor, in gold
)


def data_dir() -> Path:
    env = os.environ.get("DUMMYDECK_DATA")
    if env:
        return Path(env).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "dummydeck"


def option(args: List[str], name: str, default: str) -> str:
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default


def fetch_info(port: int, timeout: float = 1.0) -> Optional[Dict[str, Any]]:
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/info", headers={"Host": f"127.0.0.1:{port}"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            info = json.loads(r.read())
        return info if isinstance(info, dict) and "server_name" in info else None
    except Exception:
        return None


def server_command(args: List[str]) -> List[str]:
    cmd = [sys.executable, str(SERVER)]
    if os.environ.get("APPDIR") and sys.executable.startswith(os.environ["APPDIR"]):
        cmd[1:1] = ["-E", "-s"]  # AppImage: keep the host's Python settings out, as AppRun does
    if "--data-dir" not in " ".join(args):
        cmd += ["--data-dir", str(data_dir())]
    return cmd + args


def _die_with_parent() -> None:
    """Have the kernel stop the server if the launcher dies without closing it (killed, logout)."""
    try:
        import ctypes

        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except Exception:
        pass


def run_headless(args: List[str]) -> None:
    cmd = server_command(args)
    os.execv(cmd[0], cmd)


class Launcher:
    def __init__(self, tk, args: List[str]) -> None:
        self.tk = tk
        self.args = args
        self.port = int(option(args, "--port", "8790"))
        self.data = Path(option(args, "--data-dir", str(data_dir()))).expanduser()
        self.data.mkdir(parents=True, exist_ok=True)
        self.log_path = self.data / "server.log"
        self.first_run = not (self.data / "config.json").exists()
        self.proc: Optional[subprocess.Popen] = None
        self.info: Optional[Dict[str, Any]] = None
        self.started = time.monotonic()

        root = self.root = tk.Tk(className="DummyDeck")
        root.title("DummyDeck")
        root.configure(bg=BG)
        root.minsize(380, 0)
        root.resizable(False, False)
        try:
            self._icon = tk.PhotoImage(file=str(ICON))
            root.iconphoto(True, self._icon)
        except Exception:
            pass
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self._build()

    # ------------------------------------------------------------------ UI

    def _label(self, parent, text="", size=11, color=INK, bold=False, **kw):
        font = ("Sans", size, "bold" if bold else "normal")
        return self.tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=font, **kw)

    def _button(self, parent, text, cmd, primary=False):
        b = self.tk.Button(
            parent, text=text, command=cmd, relief="flat", bd=0, padx=14, pady=8, cursor="hand2",
            bg=YELLOW if primary else PANEL, fg="#1f1f26" if primary else INK,
            activebackground="#ffd84d" if primary else LINE, activeforeground="#1f1f26" if primary else INK,
            highlightthickness=0, font=("Sans", 10, "bold"),
        )
        return b

    def _build(self) -> None:
        tk, root = self.tk, self.root
        wrap = tk.Frame(root, bg=BG, padx=22, pady=18)
        wrap.pack(fill="both", expand=True)

        head = tk.Frame(wrap, bg=BG)
        head.pack(fill="x")
        logo = tk.Canvas(head, width=34, height=34, bg=BG, highlightthickness=0)
        logo.create_oval(2, 2, 32, 32, fill=YELLOW, outline=YELLOW)
        logo.create_arc(2, 2, 32, 32, start=90, extent=90, fill="#111214", outline="#111214")
        logo.create_arc(2, 2, 32, 32, start=270, extent=90, fill="#111214", outline="#111214")
        logo.pack(side="left")
        titles = tk.Frame(head, bg=BG, padx=10)
        titles.pack(side="left")
        self.title = self._label(titles, "DummyDeck", 15, bold=True)
        self.title.pack(anchor="w")
        self.status = self._label(titles, "Starting…", 10, MUTED)
        self.status.pack(anchor="w")

        card = tk.Frame(wrap, bg=PANEL, padx=16, pady=14, highlightthickness=1, highlightbackground=LINE)
        card.pack(fill="x", pady=(16, 10))
        self._label(card, "PAIRING PIN", 9, MUTED, bold=True).pack(anchor="w")
        self.pin = self._label(card, "······", 26, YELLOW, bold=True)
        self.pin.pack(anchor="w")
        self.code = tk.Canvas(card, width=0, height=0, bg="#fff", highlightthickness=0)
        self.code_url = ""
        self.scan = self._label(card, "", 9, MUTED)
        self._label(card, "Phones, tablets and other PCs connect to", 9, MUTED).pack(anchor="w", pady=(10, 0))
        self.addr = self._label(card, "…", 11, INK, justify="left")
        self.addr.pack(anchor="w")
        self.devices = self._label(card, "", 9, MUTED, justify="left", wraplength=320)
        self.devices.pack(anchor="w", pady=(8, 0))

        row = tk.Frame(wrap, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        self._button(row, "Open Config Studio", lambda: self.open("/"), primary=True).pack(side="left")
        self._button(row, "Open deck", lambda: self.open("/deck")).pack(side="left", padx=8)

        row2 = tk.Frame(wrap, bg=BG)
        row2.pack(fill="x", pady=(8, 0))
        self._button(row2, "Settings folder", self.open_data).pack(side="left")
        self._button(row2, "Log", self.open_log).pack(side="left", padx=8)
        self._button(row2, "Quit", self.quit).pack(side="right")

        self.note = self._label(wrap, "Closing this window stops DummyDeck.", 9, MUTED)
        self.note.pack(anchor="w", pady=(12, 0))

    # ------------------------------------------------------------------ actions

    def open(self, path: str) -> None:
        webbrowser.open(f"http://localhost:{self.port}{path}")

    def _xdg_open(self, target: Path) -> None:
        try:
            subprocess.Popen(["xdg-open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            webbrowser.open(target.as_uri())

    def open_data(self) -> None:
        self._xdg_open(self.data)

    def open_log(self) -> None:
        self._xdg_open(self.log_path)

    def quit(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.root.destroy()

    # ------------------------------------------------------------------ server

    def start(self) -> None:
        log = open(self.log_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            server_command(self.args), stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=str(self.data),
            preexec_fn=_die_with_parent,
        )
        log.close()
        self.root.after(300, self.poll)

    def _log_tail(self, lines: int = 6) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        except OSError:
            return ""
        return "\n".join(l for l in text[-lines:] if l.strip())

    def poll(self) -> None:
        if self.proc is None:
            return
        if self.proc.poll() is not None:
            self.status.config(text="Stopped: the server exited", fg=RED)
            tail = self._log_tail()
            if "Address already in use" in tail or "Errno 98" in tail:
                tail = f"Port {self.port} is used by another program. Close it, or start with --port 8791."
            self.devices.config(text=tail, fg=RED, wraplength=340)
            self.note.config(text="See Log for details.")
            return
        info = fetch_info(self.port)
        if info is not None:
            ready = self.info is None
            self.info = info
            self.render(info)
            if ready and self.first_run:
                self.open("/")  # first start: show the editor once
        elif time.monotonic() - self.started > 15 and self.info is None:
            self.status.config(text="Still starting… (see Log)", fg=MUTED)
        self.root.after(2000 if self.info else 300, self.poll)

    def render(self, info: Dict[str, Any]) -> None:
        self.title.config(text=info.get("server_name") or "DummyDeck")
        self.status.config(text=f"● Running · v{info.get('server_version', '?')}", fg=GREEN)
        self.pin.config(text=str(info.get("pin", "······")))
        ips = [ip for ip in info.get("lan_ips", []) if not ip.startswith("127.")]
        self.addr.config(text="\n".join(f"{ip}:{self.port}" for ip in ips) or f"localhost:{self.port} (no network found)")
        self.draw_code(f"http://{ips[0]}:{self.port}/pair#pin={info['pin']}" if ips and info.get("pin") else "")
        clients = info.get("connected_clients") or []
        if clients:
            names = ", ".join(c.get("device_name", "?") for c in clients)
            self.devices.config(text=f"{len(clients)} connected: {names}", fg=MUTED)
        else:
            self.devices.config(text="No devices connected yet", fg=MUTED)


    def draw_code(self, url: str) -> None:
        """The pairing QR code, below the PIN."""
        if url == self.code_url:
            return
        self.code_url = url
        self.code.delete("all")
        if not url:
            self.code.pack_forget()
            self.scan.pack_forget()
            return
        rows, dot, edge = qr.matrix(url), 4, 12
        side = len(rows) * dot + 2 * edge
        self.code.config(width=side, height=side)
        for r, row in enumerate(rows):
            for c, dark in enumerate(row):
                if dark:
                    x, y = edge + c * dot, edge + r * dot
                    self.code.create_rectangle(x, y, x + dot, y + dot, fill="#000", width=0)
        self.scan.config(text="Scan with your phone's camera to connect")
        self.scan.pack(anchor="w", pady=(10, 4), after=self.pin)
        self.code.pack(anchor="w", after=self.scan)


def main(argv: List[str]) -> None:
    if "--server" in argv:
        run_headless([a for a in argv if a != "--server"])
        return
    port = int(option(argv, "--port", "8790"))
    if fetch_info(port) is not None:
        print(f"DummyDeck is already running on port {port}: opening Config Studio.")
        webbrowser.open(f"http://localhost:{port}/")
        return
    try:
        import tkinter as tk

        launcher = Launcher(tk, argv)
    except Exception as exc:  # no display, or Tk missing: run in the terminal instead
        print(f"No window available ({exc}); running the server in this terminal.", file=sys.stderr)
        run_headless(argv)
        return
    launcher.start()
    # SIGTERM/SIGINT (logout, Ctrl+C in a terminal) close cleanly; poll() wakes Tk every few seconds to notice.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: launcher.root.after(0, launcher.quit))
    try:
        launcher.root.mainloop()
    except KeyboardInterrupt:
        launcher.quit()


if __name__ == "__main__":
    main(sys.argv[1:])
