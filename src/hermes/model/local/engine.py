"""The llama.cpp engine: which build this machine runs, and installing it through pm.

The engine bytes are pm's (`llamacpp-<backend>` pinned in `pm/lock.json`, verified, in pm's machine-wide
store), so `main` and this build share one installed engine. `auto` picks CUDA on NVIDIA, Metal on
macOS, Vulkan on AMD and Intel, else the CPU build, falling back to a build pinned for this machine.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from hermes.model.local.hardware import GpuVendor
from pm import InstallError, Layout
from pm.api import ensure_tool, find_tool, pinned

type Backend = Literal["cuda", "vulkan", "metal", "hip", "cpu"]

PACKAGES: Final[Mapping[Backend, str]] = {
    "cuda": "llamacpp-cuda", "vulkan": "llamacpp-vulkan", "metal": "llamacpp-metal", "hip": "llamacpp-hip",
    "cpu": "llamacpp-cpu",
}

type Progress = Callable[[int, int], None]


class EngineError(Exception):
    """No engine build this machine can run, or its install failed."""


@dataclass(frozen=True, slots=True)
class Engine:
    backend: Backend
    tag: str
    """llama.cpp's release tag, `b<number>`."""
    binary: Path


_CHOICES: Final[Mapping[str, Backend | Literal["auto"]]] = {
    "cuda": "cuda", "vulkan": "vulkan", "metal": "metal", "hip": "hip", "cpu": "cpu", "auto": "auto"}


def parse_backend(value: object) -> Backend | Literal["auto"]:
    choice = _CHOICES.get(value) if isinstance(value, str) else None
    if choice is None:
        raise EngineError(f"unknown backend {value!r}")
    return choice


class Engines:
    def __init__(self, layout: Layout, vendor: Callable[[], GpuVendor]) -> None:
        self.layout = layout
        self._vendor = vendor

    def candidates(self, requested: Backend | Literal["auto"]) -> tuple[Backend, ...]:
        if requested != "auto":
            return (requested,)
        vendor = self._vendor()
        if self.layout.target.value.startswith("darwin-"):
            preferred: Backend = "metal"
        elif vendor == "nvidia":
            preferred = "cuda"
        elif vendor in ("amd", "intel"):
            preferred = "vulkan"
        else:
            preferred = "cpu"
        has_gpu = vendor in ("nvidia", "amd", "intel")
        fallback: tuple[Backend, ...] = ("vulkan", "cpu") if has_gpu else ("cpu",)
        return tuple(dict.fromkeys((preferred, *fallback)))

    def resolve(self, requested: Backend | Literal["auto"]) -> Backend:
        """The first candidate pm pins a build of for this machine. Explicit choices are strict."""
        for backend in self.candidates(requested):
            if pinned(self.layout, PACKAGES[backend]) is not None:
                return backend
        raise EngineError(f"no llama.cpp build is pinned for {self.layout.target.value}"
                          f" ({', '.join(self.candidates(requested))})")

    def pinned_tag(self, backend: Backend) -> str:
        version = pinned(self.layout, PACKAGES[backend])
        if version is None:
            raise EngineError(f"llama.cpp {backend} is not pinned for {self.layout.target.value}")
        return f"b{version}"

    def installed(self, requested: Backend | Literal["auto"]) -> Engine | None:
        for backend in self.candidates(requested):
            tool = find_tool(self.layout, PACKAGES[backend])
            if tool is not None and tool.binary is not None:
                return Engine(backend, f"b{tool.version}", tool.binary)
        return None

    def install(self, requested: Backend | Literal["auto"], progress: Progress) -> Engine:
        """Install the pinned engine (pm verifies every archive). An exception *progress* raises stops the
        download where it is and the next install resumes it."""
        backend = self.resolve(requested)
        try:
            tool = ensure_tool(self.layout, PACKAGES[backend], progress)
        except InstallError as error:
            raise EngineError(str(error)) from None
        if tool.binary is None:
            raise EngineError(f"llama.cpp {backend} installed without a server binary")
        return Engine(backend, f"b{tool.version}", tool.binary)
