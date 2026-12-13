"""Will a model run on this machine, and at what context window: the pricing behind every catalog row.

Memory is priced per layer (`main`'s `local_runtime/estimator.py`): full-attention layers grow with the
window, sliding-window layers stop at their window, recurrent layers hold a fixed state. The launch
window is the largest rung of a 64K, 96K, 144K ... ladder that fits the GPU entirely; when the weights
alone overflow it, the 64K floor holds and the weights spill to system RAM (`context_policy.py`). The
only refusal is physics: the weights and the floor's context exceed GPU and system memory together.
Estimates round up; the engine's own allocation is the authority once a model loads.
"""

import enum
from dataclasses import dataclass, replace
from typing import Final

GIB: Final = 1 << 30
FLOOR: Final = 64 * 1024
TARGET_WINDOW: Final = 144 * 1024
"""The rung past which compression becomes the exception (measured over 161 agentic sessions in `main`)."""
RUNTIME_OVERHEAD: Final = int(1.5 * GIB)
"""CUDA contexts and compute buffers at the default microbatch, beyond weights and KV."""

_LADDER_GROWTH: Final = 1.5
_EARLY_COST_FRACTION: Final = 0.15
_Q8_PER_F16: Final = (34 / 32) / 2.0
_RECURRENT_STATE_PER_LAYER: Final = 4 << 20
_DEFAULT_UBATCH: Final = 512
_PREFILL_UBATCH: Final = 2048
_WINDOW_COMPUTE_BYTES: Final = {"qwen4exp": 46}


class LayerKind(enum.Enum):
    FULL = "full"
    SWA = "swa"
    RECURRENT = "recurrent"


@dataclass(frozen=True, slots=True)
class Budget:
    """Memory a model may plan with. `usable_vram` already has the desktop's margin taken off."""

    usable_vram: int
    total_device: int
    ram_available: int
    uma: bool = False
    gpu_name: str = ""
    platform: str = ""
    gpu_pci_id: int | None = None
    lazy_reads: bool = True
    """The engine reads lazy tensors from disk here (everywhere but AMD/Intel integrated GPUs)."""
    cpu_engine: bool = False


@dataclass(frozen=True, slots=True)
class Profile:
    """What the policy needs to know about one model build."""

    name: str
    weights: int
    n_ctx_train: int
    layers: tuple[tuple[LayerKind, int], ...]
    """Each layer's kind and KV bytes per token at f16."""
    swa_window: int = 0
    architecture: str = ""
    n_vocab: int = 0
    kv_scale: float = 1.0
    """MTP keeps a draft context beside the main one: ~17% more KV, priced as 20%."""
    lazy_bytes: int = 0
    window_compute_per_token: int = 0
    measured_window_compute: int = 0
    kv_q8_ok: bool = True

    @property
    def window_compute(self) -> int:
        return self.measured_window_compute or _WINDOW_COMPUTE_BYTES.get(self.architecture, 0)


def as_loaded(profile: Profile, budget: Budget) -> Profile:
    """Where the engine loads lazy tensors up front, they count as weights."""
    if profile.lazy_bytes and not budget.lazy_reads:
        return replace(profile, weights=profile.weights + profile.lazy_bytes, lazy_bytes=0)
    return profile


def context_bytes(profile: Profile, window: int) -> int:
    """Memory that grows with the window (q8_0 KV under flash attention where head dims allow it)."""
    factor = _Q8_PER_F16 if profile.kv_q8_ok else 1.0
    total = 0.0
    for kind, per_token in profile.layers:
        match kind:
            case LayerKind.RECURRENT:
                total += _RECURRENT_STATE_PER_LAYER
            case LayerKind.SWA:
                total += per_token * factor * min(window, profile.swa_window)
            case LayerKind.FULL:
                total += per_token * factor * window
    return int(total * profile.kv_scale) + profile.window_compute_per_token * window


def footprint(profile: Profile, window: int, overhead: int = 0) -> int:
    return profile.weights + context_bytes(profile, window) + max(0, overhead)


@dataclass(frozen=True, slots=True)
class Refusal:
    """Weights and the floor's context exceed GPU plus system memory. The remedy is a smaller build."""

    needed: int
    available: int


@dataclass(frozen=True, slots=True)
class Window:
    window: int
    spill_bytes: int
    """Weights displaced to system RAM at this window."""

    @property
    def spilled(self) -> bool:
        return self.spill_bytes > 0


type Decision = Window | Refusal


def physics(profile: Profile, budget: Budget, overhead: int = 0) -> Refusal | None:
    needed = footprint(profile, min(FLOOR, profile.n_ctx_train or FLOOR), overhead)
    available = budget.usable_vram + budget.ram_available
    return None if needed <= available else Refusal(needed, available)


def ladder(native: int) -> list[int]:
    """64K, 96K, 144K ... and the native window as the last rung."""
    rungs: list[int] = []
    step = float(FLOOR)
    while step < native:
        rungs.append(int(step))
        step *= _LADDER_GROWTH
    rungs.append(native)
    return rungs


def initial_window(profile: Profile, budget: Budget, overhead: int = 0) -> Decision:
    """The largest rung that fits the GPU entirely; else the floor (or the largest rung whose context stays
    under 15% of GPU memory) with the weights spilled."""
    refusal = physics(profile, budget, overhead)
    if refusal is not None:
        return refusal
    native = profile.n_ctx_train or FLOOR
    rungs = ladder(native)
    resident = None
    for rung in rungs:
        if footprint(profile, rung, overhead) > budget.usable_vram:
            break
        resident = rung
    if resident is not None and resident >= min(FLOOR, native):
        window = resident
    else:
        cap = int(budget.usable_vram * _EARLY_COST_FRACTION)
        window = min(FLOOR, native)
        for rung in rungs:
            if rung < window:
                continue
            if (context_bytes(profile, rung) > cap
                    or footprint(profile, rung, overhead) > budget.usable_vram + budget.ram_available):
                break
            window = rung
    return Window(window, max(0, footprint(profile, window, overhead) - budget.usable_vram))


def logits_bytes(n_vocab: int, *, mtp: bool, prefill: bool = False) -> int:
    """GPU logits buffers of the microbatch posture the launch uses."""
    vocab = max(0, n_vocab)
    if mtp and prefill:
        return int(2048 * vocab * 4 * 1.5)
    if mtp:
        return 512 * vocab * 4 * 2
    return 2048 * vocab * 4


def _posture(profile: Profile, *, mtp: bool, prefill: bool) -> Profile:
    ubatch = _PREFILL_UBATCH if prefill or not mtp else _DEFAULT_UBATCH
    return replace(profile, window_compute_per_token=profile.window_compute * ubatch * (2 if mtp else 1))


def plan(profile: Profile, budget: Budget, *, mtp: bool = False, fixed_overhead: int = RUNTIME_OVERHEAD) -> Decision:
    """The launch decision. An MTP model is priced lean (default microbatch) and stacked (large prefill
    microbatch); the stacked posture wins only when it keeps the lean window and stays resident."""
    if mtp and profile.kv_scale == 1.0:
        profile = replace(profile, kv_scale=1.2)

    def priced(prefill: bool) -> Decision:
        overhead = fixed_overhead + logits_bytes(profile.n_vocab, mtp=mtp, prefill=prefill)
        return initial_window(_posture(profile, mtp=mtp, prefill=prefill), budget, overhead)

    lean = priced(False)
    if not mtp:
        return lean
    stacked = priced(True)
    match lean, stacked:
        case _, Refusal():
            return lean
        case Refusal(), _:
            return stacked
        case Window() as lean_window, Window() as stacked_window:
            if stacked_window.window < lean_window.window or stacked_window.spilled:
                return lean
            return stacked
    return lean
