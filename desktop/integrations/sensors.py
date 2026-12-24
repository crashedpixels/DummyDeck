"""How busy and how hot this PC is, read from the Linux kernel. NVIDIA cards answer through their driver's own library."""

from __future__ import annotations

import ctypes
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("dummydeck.pc")

SYS, PROC = Path("/sys"), Path("/proc")
CPU_CHIPS = ("k10temp", "zenpower", "coretemp", "cpu_thermal")
CPU_LABELS = ("Tctl", "Tdie", "Package id 0")  # the whole processor, not one of its cores
GPU_CHIPS = ("amdgpu", "radeon", "nouveau", "xe", "i915")


def read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except (OSError, UnicodeDecodeError):  # unplugged, asleep, or not on this PC
        return ""


def number(path: Path) -> Optional[int]:
    text = read(path)
    return int(text) if text.lstrip("-").isdigit() else None


def chip_temperature(chip: Path, labels: Tuple[str, ...] = ()) -> Optional[int]:
    """The sensor with one of these labels, else the chip's first one, in °C."""
    inputs = sorted(chip.glob("temp*_input"))
    named = {read(p.with_name(p.name.replace("_input", "_label"))): p for p in inputs}
    for path in [named[label] for label in labels if label in named] + inputs[:1]:
        if (value := number(path)) is not None:
            return round(value / 1000)
    return None


class Nvidia:
    """The first NVIDIA card, through NVML, which every NVIDIA driver installs."""

    def __init__(self) -> None:
        self._lib: Any = None
        self._card = ctypes.c_void_p()
        try:
            lib = ctypes.CDLL("libnvidia-ml.so.1")
            if lib.nvmlInit_v2() == 0:
                if lib.nvmlDeviceGetHandleByIndex_v2(ctypes.c_uint(0), ctypes.byref(self._card)) == 0:
                    self._lib = lib
                else:
                    lib.nvmlShutdown()
        except (OSError, AttributeError) as exc:
            log.debug("no NVIDIA card: %s", exc)

    def read(self) -> Dict[str, int]:
        if self._lib is None:
            return {}
        found, heat, load = {}, ctypes.c_uint(), (ctypes.c_uint * 2)()  # nvmlUtilization_t: gpu, memory
        if self._lib.nvmlDeviceGetTemperature(self._card, ctypes.c_uint(0), ctypes.byref(heat)) == 0:
            found["gpu:temp"] = heat.value
        if self._lib.nvmlDeviceGetUtilizationRates(self._card, ctypes.byref(load)) == 0:
            found["gpu"] = load[0]
        return found

    def close(self) -> None:
        if self._lib is not None:
            self._lib.nvmlShutdown()
            self._lib = None


class Sensors:
    def __init__(self) -> None:
        self._times: Optional[Tuple[int, int]] = None
        self._nvidia: Optional[Nvidia] = None

    def _cpu_load(self) -> Optional[int]:
        """Since the last time it was asked."""
        fields = read(PROC / "stat").split("\n", 1)[0].split()[1:9]
        if len(fields) < 5:
            return None
        times = [int(f) for f in fields]
        now = (sum(times), times[3] + times[4])  # idle, and waiting for a disk
        before, self._times = self._times, now
        if before is None or now[0] <= before[0]:
            return None
        return max(0, min(100, round(100 * (1 - (now[1] - before[1]) / (now[0] - before[0])))))

    def _graphics_cards(self) -> List[Path]:
        """The one with the most memory first: a PC can also have a small one inside its processor."""
        cards = [p for p in (SYS / "class/drm").glob("card[0-9]*") if p.name[4:].isdigit()]
        return sorted((p / "device" for p in cards), key=lambda p: -(number(p / "mem_info_vram_total") or 0))

    def read(self) -> Dict[str, int]:
        """What this PC has of: cpu, cpu:temp, gpu, gpu:temp, ram. Percent and °C."""
        found: Dict[str, Optional[int]] = {"cpu": self._cpu_load()}
        chips = [(read(p / "name"), p) for p in sorted((SYS / "class/hwmon").glob("hwmon*"))]
        for wanted in CPU_CHIPS:
            if found.get("cpu:temp") is None:
                found["cpu:temp"] = next((t for name, p in chips if name == wanted and (t := chip_temperature(p, CPU_LABELS)) is not None), None)
        for card in self._graphics_cards():
            heat = next((t for p in sorted((card / "hwmon").glob("hwmon*")) if read(p / "name") in GPU_CHIPS
                         and (t := chip_temperature(p, ("edge",))) is not None), None)
            load = number(card / "gpu_busy_percent")
            if heat is not None or load is not None:
                found.update({"gpu": load, "gpu:temp": heat})
                break
        if found.get("gpu") is None:
            if self._nvidia is None:
                self._nvidia = Nvidia()
            found.update(self._nvidia.read())
        memory = {line.split(":")[0]: line.split()[1] for line in read(PROC / "meminfo").splitlines() if len(line.split()) > 1}
        if "MemTotal" in memory and "MemAvailable" in memory:
            found["ram"] = round(100 * (1 - int(memory["MemAvailable"]) / int(memory["MemTotal"])))
        return {k: v for k, v in found.items() if v is not None}

    def close(self) -> None:
        if self._nvidia is not None:
            self._nvidia.close()
            self._nvidia = None
