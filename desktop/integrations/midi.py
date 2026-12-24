"""MIDI controllers: their keys and buttons press pads, their knobs and sliders set volumes.

Linux shows each one as a file in /dev/snd that sends what's moved as it happens. Which key does what is set under
"When something happens".
"""

from __future__ import annotations

import asyncio
import errno
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .base import Integration, IntegrationError
from .sensors import read

SND, CARDS = Path("/dev/snd"), Path("/proc/asound")
LOOK_SECONDS = 3.0  # how often to look for one that was plugged in
LENGTHS = {0x80: 2, 0x90: 2, 0xA0: 2, 0xB0: 2, 0xC0: 1, 0xD0: 1, 0xE0: 2}


class Parser:
    """Turns the bytes of a MIDI cable into messages: (status, data...)."""

    def __init__(self) -> None:
        self._status = 0
        self._data: List[int] = []

    def feed(self, chunk: bytes) -> List[tuple]:
        messages = []
        for byte in chunk:
            if byte >= 0xF8:
                continue  # clock and the like, which may come in between anything
            if byte >= 0x80:
                self._status, self._data = (byte if byte < 0xF0 else 0), []
            elif self._status:  # else inside a message of another kind
                self._data.append(byte)
                if len(self._data) == LENGTHS[self._status & 0xF0]:
                    messages.append((self._status, *self._data))
                    self._data = []  # the status byte is left out while it stays the same
        return messages


class MIDIIntegration(Integration):
    name = "midi"
    title = "MIDI controllers"
    description = 'Use the keys, buttons and knobs of a USB MIDI controller. Choose what each one does above, under "When something happens". Linux only.'

    def __init__(self, manager, settings) -> None:
        super().__init__(manager, settings)
        self._open: Dict[str, int] = {}
        self._names: Dict[str, str] = {}
        self._refused = ""
        self.last: Optional[Dict[str, str]] = None  # moved last, so Config Studio can offer it

    async def cleanup(self) -> None:
        for path in list(self._open):
            self._close(path)
        self.last = None

    def _close(self, path: str) -> None:
        fd = self._open.pop(path, None)
        self._names.pop(path, None)
        if fd is not None:
            asyncio.get_running_loop().remove_reader(fd)
            os.close(fd)

    async def session(self) -> None:
        if not sys.platform.startswith("linux"):
            raise IntegrationError("This only works on Linux")
        while True:
            self._look()
            names = sorted(set(self._names.values()))
            self.set_status("connected", ", ".join(names) or self._refused or "No MIDI controller plugged in")
            await asyncio.sleep(LOOK_SECONDS)

    def _look(self) -> None:
        self._refused = ""
        for node in sorted(SND.glob("midiC*D*")) if SND.is_dir() else ():
            path = str(node)
            if path in self._open:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EPERM):
                    self._refused = "This PC doesn't let you read its MIDI controller"
                elif exc.errno in (errno.EBUSY, errno.EAGAIN):
                    self._refused = "Another app is using the MIDI controller"
                continue
            card = node.name[5:].split("D")[0]
            self._open[path] = fd
            self._names[path] = read(CARDS / f"card{card}" / "id") or f"MIDI {card}"
            asyncio.get_running_loop().add_reader(fd, self._readable, path, fd, Parser())

    def _readable(self, path: str, fd: int, parser: Parser) -> None:
        try:
            chunk = os.read(fd, 1024)
        except BlockingIOError:
            return
        except OSError:
            chunk = b""
        if not chunk:  # unplugged
            self._close(path)
            return
        newest: Dict[str, Callable[[], None]] = {}
        for status, *data in parser.feed(chunk):
            kind, channel = status & 0xF0, (status & 0x0F) + 1
            if kind == 0x90 and data[1]:
                self._seen("key", f"{channel}/{data[0]}")
                self.manager.on_combo(f"{channel}/{data[0]}", self.name, "key")
            elif kind == 0xB0 and data[0] < 120:  # above are commands such as "all notes off"
                control = f"{channel}/{data[0]}"
                self._seen("knob", control)
                newest[control] = lambda c=control, v=data[1]: self.manager.on_knob(c, round(v * 100 / 127))
        for turn in newest.values():  # only where a quickly turned knob is by now
            turn()

    def _seen(self, op: str, control: str) -> None:
        now = {"op": op, "combo": control}
        if now != self.last:
            self.last = now
            self.changed()

    def describe_extra(self) -> Dict[str, Any]:
        return {"last": self.last}
