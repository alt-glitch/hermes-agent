"""What this machine can hold: GPU and system memory, read the way `main`'s `local_runtime/hardware.py` reads it.

A discrete card's own report is trusted, less a margin for the desktop's co-residents (the compositor,
the browser, Electron hold 2 to 2.5 GiB). Unified memory (Apple silicon, integrated GPUs, NVIDIA's
carve-out devices) is budgeted from system RAM less a fifth for the OS and every other app, because
device queries there have been off by 3x in both directions. Every probe works under a stripped PATH:
nvidia-smi is also looked for where the driver installs it.

`planning=True` prices capacity (catalog rows, quant choice): a model already loaded must not make every
row read as too big. `planning=False` prices what is free now.
"""

import contextlib
import csv
import ctypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from hermes.core.units import Seconds, seconds
from hermes.model.local.fit import GIB, Budget

type GpuVendor = Literal["nvidia", "amd", "intel", "apple_silicon", "none", "unknown"]

MARGIN_FLOOR: Final = 2 * GIB
MARGIN_FRACTION: Final = 0.09
UMA_HEADROOM: Final = 0.20
_QUERY_TTL_S: Final = 4.0
_POOL_RETRY_S: Final = 60.0
_CU_INTEGRATED: Final = 18
_POOL_DISAGREEMENT: Final = 1.5
_POOL_RAM_FRACTION: Final = 0.75
_PCI_VENDORS: Final = {"10de": "nvidia", "1002": "amd", "8086": "intel"}
_WSL_SMI: Final = Path("/usr/lib/wsl/lib/nvidia-smi")
_WSL_CUDA: Final = Path("/usr/lib/wsl/lib/libcuda.so.1")
_SMI_FIELDS: Final = "memory.total,memory.free,name,pci.device_id,memory.used,utilization.gpu"


@dataclass(frozen=True, slots=True)
class NvidiaReading:
    name: str
    total: int
    free: int
    used: int
    util_percent: int
    pci_id: int | None


@dataclass(frozen=True, slots=True)
class Hardware:
    """The hardware page's facts: the live budget and the NVIDIA readings when there are any."""

    budget: Budget
    ram_total: int
    ram_available: int
    gpu: NvidiaReading | None


def parse_meminfo(text: str) -> tuple[int, int] | None:
    """(total, available) bytes from /proc/meminfo, or None when it cannot be trusted. MemAvailable counts
    reclaimable page cache; MemFree stands in only when the kernel omits MemAvailable (0 is a value)."""
    fields: dict[str, int] = {}
    for line in text.splitlines():
        name, separator, value = line.partition(":")
        parts = value.split()
        if separator and name in ("MemTotal", "MemAvailable", "MemFree") and len(parts) == 2 and parts[1] == "kB":
            with contextlib.suppress(ValueError):
                fields[name] = int(parts[0]) * 1024
    total = fields.get("MemTotal")
    available = fields["MemAvailable"] if "MemAvailable" in fields else fields.get("MemFree")
    if total is None or total <= 0 or available is None or not 0 <= available <= total:
        return None
    return total, available


def parse_smi(line: str) -> NvidiaReading | None:
    """One `nvidia-smi --query-gpu=... --format=csv,noheader,nounits` row (MiB, percent)."""
    try:
        total, free, name, raw_id, used, util = next(csv.reader([line], skipinitialspace=True))
        pci_id = None
        with contextlib.suppress(ValueError):
            pci_id = int(raw_id, 16)
        return NvidiaReading(name.strip(), int(total) << 20, int(free) << 20, int(used) << 20, int(util), pci_id)
    except (StopIteration, ValueError):
        return None


def classify_vendors(vendor_ids: list[str]) -> GpuVendor:
    """A discrete vendor wins over an integrated one; `unknown` when no id could be read."""
    if vendor_ids and not any(v.strip() for v in vendor_ids):
        return "unknown"
    found = {_PCI_VENDORS.get(v.strip().lower().removeprefix("0x")) for v in vendor_ids}
    return next((name for name in ("nvidia", "amd", "intel") if name in found), "none")


def _run(argv: list[str], timeout: Seconds) -> subprocess.CompletedProcess[str] | None:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, check=False, creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return None


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total_phys", ctypes.c_ulonglong),
                ("avail_phys", ctypes.c_ulonglong), ("total_page", ctypes.c_ulonglong),
                ("avail_page", ctypes.c_ulonglong), ("total_virtual", ctypes.c_ulonglong),
                ("avail_virtual", ctypes.c_ulonglong), ("avail_extended", ctypes.c_ulonglong)]


def _windows_ram() -> tuple[int, int] | None:
    status = _MemoryStatus()
    status.length = ctypes.sizeof(_MemoryStatus)
    windll = getattr(ctypes, "windll", None)
    if windll is None or not windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.total_phys), int(status.avail_phys)


def _darwin_ram() -> tuple[int, int]:
    done = _run(["/usr/sbin/sysctl", "-n", "hw.memsize"], seconds(5))
    try:
        total = int(done.stdout.strip() or 0) if done else 0
    except ValueError:
        total = 0
    if total <= 0:
        return 0, 0
    available = total // 2
    stat = _run(["/usr/bin/vm_stat"], seconds(5))
    if stat is not None:
        page_match = re.search(r"page size of (\d+)", stat.stdout)
        page = int(page_match.group(1)) if page_match else 16384
        pages = sum(int(m.group(1)) for key in ("Pages free", "Pages inactive", "Pages purgeable", "Pages speculative")
                    if (m := re.search(rf"{key}:\s+(\d+)\.", stat.stdout)))
        if pages > 0:
            available = pages * page
    return total, available


def ram() -> tuple[int, int]:
    """(total, available) physical memory; (0, 0) when the platform does not say."""
    if sys.platform == "win32":
        return _windows_ram() or (0, 0)
    if sys.platform == "darwin":
        return _darwin_ram()
    with contextlib.suppress(OSError):
        parsed = parse_meminfo(Path("/proc/meminfo").read_text(encoding="utf-8"))
        if parsed is not None:
            return parsed
    try:
        page = int(os.sysconf("SC_PAGE_SIZE"))
        total = int(os.sysconf("SC_PHYS_PAGES")) * page
        return total, int(os.sysconf("SC_AVPHYS_PAGES")) * page or total // 2
    except (ValueError, OSError):
        return 0, 0


def _linux_vendors() -> list[str] | None:
    root = Path("/sys/class/drm")
    try:
        cards = [e for e in sorted(os.listdir(root))[:64] if e.startswith("card") and "-" not in e][:16]
    except OSError:
        return None
    vendors = []
    for card in cards:
        try:
            vendors.append((root / card / "device" / "vendor").read_text(encoding="utf-8")[:16].strip())
        except OSError:
            vendors.append("")
    return vendors


def gpu_vendor() -> GpuVendor:
    if sys.platform == "darwin":
        return "apple_silicon" if os.uname().machine == "arm64" else "unknown"
    if sys.platform == "win32":
        return "unknown"
    if Path("/proc/driver/nvidia/version").exists() or _WSL_CUDA.exists():
        return "nvidia"
    vendors = _linux_vendors()
    return "unknown" if vendors is None else classify_vendors(vendors)


def _cuda_pool() -> tuple[int, bool | None] | None:
    """(allocator total, integrated) from the CUDA driver itself; ms, no toolkit, no subprocess."""
    for name in ("nvcuda.dll", "libcuda.so.1", "libcuda.so"):
        try:
            cuda = ctypes.CDLL(name)
            break
        except OSError:
            continue
    else:
        return None
    try:
        device, total, attribute = ctypes.c_int(), ctypes.c_size_t(), ctypes.c_int()
        if cuda.cuInit(0) != 0 or cuda.cuDeviceGet(ctypes.byref(device), 0) != 0:
            return None
        getter = getattr(cuda, "cuDeviceTotalMem_v2", None) or cuda.cuDeviceTotalMem
        if getter(ctypes.byref(total), device) != 0 or total.value <= 0:
            return None
        integrated = None
        if cuda.cuDeviceGetAttribute(ctypes.byref(attribute), _CU_INTEGRATED, device) == 0:
            integrated = bool(attribute.value)
        return int(total.value), integrated
    except (OSError, AttributeError):
        return None


class HardwareProbe:
    """The probes, with what must not run on every poll cached here: one nvidia-smi read per 4 s (the
    page and the status line poll it), the driver pool once found (silicon does not change)."""

    def __init__(self, environ: Mapping[str, str], *, engine_backend: Callable[[], str] = lambda: "cpu",
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._environ = environ
        self._clock = clock
        self._engine_backend = engine_backend
        self._lock = threading.Lock()
        self._smi_path: tuple[str | None] | None = None
        self._reading: tuple[float, NvidiaReading | None] | None = None
        self._pool: tuple[float, tuple[int, bool | None] | None] | None = None

    def nvidia(self) -> NvidiaReading | None:
        now = self._clock()
        with self._lock:
            if self._reading is not None and now - self._reading[0] < _QUERY_TTL_S:
                return self._reading[1]
            exe = self._find_smi()
            query = [exe, f"--query-gpu={_SMI_FIELDS}", "--format=csv,noheader,nounits"] if exe else None
            done = _run(query, seconds(10)) if query else None
            line = done.stdout.strip().splitlines()[0] if done and done.returncode == 0 and done.stdout.strip() else ""
            reading = parse_smi(line) if line else None
            self._reading = (now, reading)
            return reading

    def _find_smi(self) -> str | None:
        if self._smi_path is None:
            found = shutil.which("nvidia-smi")
            if found is None and os.name == "nt":
                root = Path(self._environ.get("SystemRoot", r"C:\Windows"))
                candidates = (root / "System32" / "nvidia-smi.exe",
                              Path(self._environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA Corporation"
                              / "NVSMI" / "nvidia-smi.exe")
                found = next((str(c) for c in candidates if c.exists()), None)
            elif found is None and sys.platform.startswith("linux") and _WSL_SMI.exists():
                found = str(_WSL_SMI)
            self._smi_path = (found,)
        return self._smi_path[0]

    def _driver_pool(self) -> tuple[int, bool | None] | None:
        now = self._clock()
        with self._lock:
            if self._pool is not None and (self._pool[1] is not None or now - self._pool[0] < _POOL_RETRY_S):
                return self._pool[1]
            self._pool = (now, _cuda_pool())
            return self._pool[1]

    def _unified_pool(self, smi_total: int, ram_total: int) -> int | None:
        """The real pool when this NVIDIA device is unified memory behind a carve-out. The driver's
        INTEGRATED attribute decides when readable; otherwise both numeric gates must hold."""
        view = self._driver_pool()
        if view is None:
            return None
        pool, integrated = view
        if integrated is not None:
            return pool if integrated else None
        if (smi_total > 0 and pool >= int(smi_total * _POOL_DISAGREEMENT)
                and ram_total > 0 and pool >= int(ram_total * _POOL_RAM_FRACTION)):
            return pool
        return None

    def budget(self, *, planning: bool, memory: tuple[int, int] | None = None) -> Budget:
        ram_total, ram_available = memory or ram()
        reading = self.nvidia()
        unified = self._unified_pool(reading.total if reading else 0, ram_total)
        if unified is not None:
            base = unified if planning else min(unified, (reading.free + ram_available) if reading else ram_available)
            return Budget(usable_vram=max(0, int(base * (1 - UMA_HEADROOM))), total_device=unified, ram_available=0,
                          uma=True, gpu_name=reading.name if reading else "", platform=sys.platform,
                          gpu_pci_id=reading.pci_id if reading else None)
        if reading is None:
            on_cpu = self._engine_backend() == "cpu"
            base = ram_total if planning else min(ram_total, ram_available)
            return Budget(usable_vram=max(0, int(base * (1 - UMA_HEADROOM))), total_device=ram_total,
                          ram_available=0, uma=True, platform=sys.platform,
                          lazy_reads=on_cpu or gpu_vendor() not in ("amd", "intel"), cpu_engine=on_cpu)
        margin = max(MARGIN_FLOOR, int(reading.total * MARGIN_FRACTION))
        return Budget(usable_vram=max(0, (reading.total if planning else reading.free) - margin),
                      total_device=reading.total, ram_available=ram_total if planning else ram_available,
                      uma=False, gpu_name=reading.name, platform=sys.platform, gpu_pci_id=reading.pci_id)

    def hardware(self) -> Hardware:
        total, available = ram()
        return Hardware(self.budget(planning=False, memory=(total, available)), total, available, self.nvidia())
