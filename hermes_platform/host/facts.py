"""Hardware inventory of this machine: CPU, memory, GPUs, interface addresses.

OS family, architecture and sessions are `hermes_core.platform`'s; this module re-exports them for
the code that imports them from here. Hardware is read from the registry, sysctl, IOKit, procfs or
sysfs: never the environment, a subprocess or a GPU driver library, so a recognizer built on it
(`products`) cannot be set from a shell.
"""

from __future__ import annotations

import functools
import os
import sys
from typing import NamedTuple

from hermes_core.platform import (
    interactive_session,
    machine_name,
    native_arch,
    os_family,
    process_arch,
    read_host_text,
    sysctl,
    windows_session_id,
)

__all__ = [
    "NvidiaGpu", "cpu_model", "cpu_vendor", "gpu_class", "has_interface_address", "interactive_session",
    "machine_name", "native_arch", "nvidia_gpus", "os_family", "process_arch", "ram_total_bytes",
    "windows_session_id",
]

_CPU_KEY = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
# ARM's MIDR implementer codes, as arm64 Linux prints them in `CPU implementer`.
_ARM_IMPLEMENTERS = {
    0x41: "ARM", 0x42: "Broadcom", 0x43: "Cavium", 0x46: "Fujitsu", 0x48: "HiSilicon", 0x4E: "NVIDIA",
    0x50: "Ampere", 0x51: "Qualcomm", 0x61: "Apple", 0x69: "Intel", 0x6D: "Microsoft", 0xC0: "Ampere",
}


def has_interface_address(host: str) -> bool:
    """Does an interface currently own this numeric IP (not just its network or broadcast)?"""
    import ipaddress
    import socket

    import psutil

    wanted = ipaddress.ip_address(host)
    return any(ipaddress.ip_address(row.address.partition("%")[0]) == wanted
               for rows in psutil.net_if_addrs().values() for row in rows
               if row.family in (socket.AF_INET, socket.AF_INET6))


def _winreg_str(subkey: str, name: str) -> str:
    if sys.platform != "win32":
        return ""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey) as key:
            return str(winreg.QueryValueEx(key, name)[0]).strip()
    except OSError:
        return ""


def _sysctl_str(name: bytes) -> str:
    return (sysctl(name) or b"").rstrip(b"\0").decode(errors="replace").strip()


def _cpuinfo() -> dict[str, str]:
    """`/proc/cpuinfo` as `key: value`; the first processor's value wins."""
    fields: dict[str, str] = {}
    for line in read_host_text("/proc/cpuinfo").splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields.setdefault(key.strip(), value.strip())
    return fields


@functools.cache
def cpu_model() -> str:
    """The CPU model (arm boards: the `Hardware` line, else the device-tree model); "" when unknown."""
    if sys.platform == "win32":
        return _winreg_str(_CPU_KEY, "ProcessorNameString")
    if sys.platform == "darwin":
        return _sysctl_str(b"machdep.cpu.brand_string")
    fields = _cpuinfo()
    device_tree = read_host_text("/proc/device-tree/model", 512).replace("\0", "").replace("_", " ").strip()
    return fields.get("model name") or fields.get("Hardware") or device_tree


@functools.cache
def cpu_vendor() -> str:
    """The CPU vendor; "" when unknown. Windows reports the SoC vendor (`NVIDIA` on an N1X); arm64
    Linux reports the core designer."""
    if sys.platform == "win32":
        return _winreg_str(_CPU_KEY, "VendorIdentifier")
    if sys.platform == "darwin":
        return "Apple" if native_arch() == "arm64" else _sysctl_str(b"machdep.cpu.vendor")
    fields = _cpuinfo()
    if fields.get("vendor_id"):
        return fields["vendor_id"]
    try:
        return _ARM_IMPLEMENTERS.get(int(fields.get("CPU implementer", ""), 16), "")
    except ValueError:
        return ""


def _windows_ram_total() -> int | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        ]

    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullTotalPhys) or None


@functools.cache
def ram_total_bytes() -> int | None:
    """Physical memory visible to this OS; None when it cannot be read."""
    if sys.platform == "win32":
        return _windows_ram_total()
    if sys.platform == "darwin":
        raw = sysctl(b"hw.memsize")
        return (int.from_bytes(raw, sys.byteorder) or None) if raw else None
    for line in read_host_text("/proc/meminfo", 4096).splitlines():
        fields = line.split()
        if fields[:1] == ["MemTotal:"] and len(fields) >= 2 and fields[1].isdigit():
            return int(fields[1]) * 1024
    return None


# PCI vendor ids; a discrete vendor wins over an integrated one on hybrid machines.
_GPU_PCI_VENDORS = {"10de": "nvidia", "1002": "amd", "8086": "intel"}
_GPU_PRIORITY = ("nvidia", "amd", "intel")
_DISPLAY_CLASS_KEY = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
_GPU_SCAN_LIMIT = 16
# The WSL GPU bridge mounts the Windows NVIDIA driver's CUDA library here only when that driver is installed.
_WSL_NVIDIA_CUDA = "/usr/lib/wsl/lib/libcuda.so.1"
_NVIDIA_PROC_GPUS = "/proc/driver/nvidia/gpus"


def _classify_gpu_vendors(vendor_ids: list[str]) -> str:
    """The highest-priority GPU class for PCI vendor ids, `none` without one, `unknown` when devices
    were seen but none of their vendor ids could be read."""
    if vendor_ids and not any(v.strip() for v in vendor_ids):
        return "unknown"
    found = {_GPU_PCI_VENDORS.get(v.strip().lower().removeprefix("0x")) for v in vendor_ids}
    return next((name for name in _GPU_PRIORITY if name in found), "none")


def _linux_gpu_vendor_ids() -> list[str] | None:
    """PCI vendor ids of DRM cards; None when sysfs exposes no DRM tree at all."""
    root = "/sys/class/drm"
    try:
        entries = sorted(os.listdir(root))[:_GPU_SCAN_LIMIT * 4]
    except OSError:
        return None
    cards = [e for e in entries if e.startswith("card") and "-" not in e][:_GPU_SCAN_LIMIT]
    return [read_host_text(f"{root}/{card}/device/vendor", 16).strip() for card in cards]


def _hex_after(text: str, tag: str) -> str:
    return text.split(tag, 1)[1][:4] if tag in text else ""


@functools.cache
def _windows_display_adapters() -> tuple[tuple[str, str, str], ...] | None:
    """`(vendor id, device id, description)` per display adapter in the registry. Virtual adapters
    (no `VEN_` id, such as the remote-display driver) are skipped; an adapter subkey without a
    readable id keeps empty ids so it counts as unreadable."""
    if sys.platform != "win32":
        return None
    import winreg

    adapters = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS_KEY) as root:
            for index in range(_GPU_SCAN_LIMIT):
                try:
                    subkey = winreg.EnumKey(root, index)
                except OSError:
                    break
                path = f"{_DISPLAY_CLASS_KEY}\\{subkey}"
                matching, description = _winreg_str(path, "MatchingDeviceId"), _winreg_str(path, "DriverDesc")
                if "VEN_" in matching.upper():
                    adapters.append((_hex_after(matching.upper(), "VEN_"), _hex_after(matching.upper(), "DEV_"),
                                     description))
                elif subkey.isdigit() and not matching:
                    adapters.append(("", "", description))
    except OSError:
        return None
    return tuple(adapters)


@functools.cache
def gpu_class() -> str:
    """`nvidia`, `amd`, `intel`, `apple_silicon`, `none`, or `unknown`.

    Apple silicon by architecture; Intel Macs by IOKit PCI display controllers; Windows by the
    display-class registry; Linux by the NVIDIA driver's procfs, the WSL GPU bridge, then sysfs DRM cards.
    """
    try:
        if sys.platform == "darwin":
            if native_arch() == "arm64":
                return "apple_silicon"
            from hermes_platform.host import darwin_pci  # IOKit bindings load ctypes: Intel Macs only

            vendors = darwin_pci.display_vendor_ids()
        elif sys.platform == "win32":
            adapters = _windows_display_adapters()
            vendors = None if adapters is None else [vendor for vendor, _, _ in adapters]
        elif os.path.exists("/proc/driver/nvidia/version") or os.path.exists(_WSL_NVIDIA_CUDA):
            return "nvidia"
        else:
            vendors = _linux_gpu_vendor_ids()
    except (AttributeError, OSError, TypeError, ValueError):  # IOKit/registry bindings on an unexpected OS build
        return "unknown"
    return "unknown" if vendors is None else _classify_gpu_vendors(vendors)


class NvidiaGpu(NamedTuple):
    name: str
    pci_id: int | None  # NVML packing: device id above the 16-bit vendor id


def _pci_id(device_hex: str) -> int | None:
    try:
        return int(device_hex, 16) << 16 | 0x10DE
    except ValueError:
        return None


def _model_line(information: str) -> str:
    """The `Model:` value of a `/proc/driver/nvidia/gpus/<bus>/information` file."""
    return next((line.split(":", 1)[1].strip() for line in information.splitlines() if line.startswith("Model:")), "")


@functools.cache
def nvidia_gpus() -> tuple[NvidiaGpu, ...]:
    """Name and PCI id of each NVIDIA GPU: the Windows display-class registry, or Linux driver procfs
    with sysfs PCI ids; empty elsewhere or without the driver."""
    if sys.platform == "win32":
        adapters = _windows_display_adapters() or ()
        return tuple(NvidiaGpu(description, _pci_id(device)) for vendor, device, description in adapters
                     if vendor.lower() == "10de")
    if not sys.platform.startswith("linux"):
        return ()
    try:
        buses = sorted(os.listdir(_NVIDIA_PROC_GPUS))[:_GPU_SCAN_LIMIT]
    except OSError:
        return ()
    gpus = (NvidiaGpu(_model_line(read_host_text(f"{_NVIDIA_PROC_GPUS}/{bus}/information", 4096)),
                      _pci_id(read_host_text(f"/sys/bus/pci/devices/{bus}/device", 16).strip().removeprefix("0x")))
            for bus in buses)
    return tuple(gpu for gpu in gpus if gpu.name)
