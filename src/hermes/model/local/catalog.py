"""The curated starter catalog: what each model costs to download and whether it runs on this machine.

`catalog.json` ships with Hermes (the same document `main` ships) and is the offline truth. Every entry
carries the estimator inputs measured on its real GGUF, so a row is priced before any byte is
downloaded. A newer document may be fetched from `main`'s repository; one whose `schema_version` this
build does not read is ignored and the packaged one stays.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final, Literal, NewType

from hermes.core.json import JsonObject, as_array, as_object
from hermes.model.local import fit

SCHEMA_VERSION: Final = 3
CATALOG_URL: Final = "https://raw.githubusercontent.com/NousResearch/hermes-agent/main/hermes_cli/local_runtime/catalog.json"
PLEASANT_FLOOR_TOK_S: Final = 20.0
"""Below this predicted decode speed a model is usable but not a recommendation."""

_SPLIT_SUFFIX: Final = re.compile(r"-\d{5}-of-\d{5}$")
_DISCRETE_GB_S: Final = 1000.0
_UMA_GB_S: Final = 210.0
_CPU_GB_S: Final = 105.0
_HOST_GB_S: Final = 80.0
_N1X: Final = "NVIDIA RTX Spark N1X"
_MEASURED_TOK_S: Final[Mapping[tuple[str, str, str, str, str, int], float]] = {
    ("win32", "cuda", _N1X, "qwen3.8-27b", "UD-Q4_K_M", 2): 21.9,
}
_PRODUCT_DEFAULTS: Final[Mapping[tuple[str, str, str], tuple[str, ...]]] = {
    ("win32", "cuda", _N1X): ("qwen4-35b-a3b", "qwen3.8-27b"),
}

LocalModelId = NewType("LocalModelId", str)
"""A model in the library: its GGUF file stem without the split suffix, or a catalog family id."""

type Reason = Literal["product-default", "best-quality-resident", "speed-gated-quality"]
type Role = Literal["mmproj", "mtp_head", "draft"]
type VariantReason = Literal["best-large-window", "best-fits", "smallest-fits-spilled"]


class CatalogError(ValueError):
    """The document is not a catalog this build reads."""


def model_id_from_stem(stem: str) -> LocalModelId:
    """A GGUF file stem without its split-part suffix (`X-00001-of-00003` is model `X`)."""
    return LocalModelId(_SPLIT_SUFFIX.sub("", stem))


def local_model_id(raw: str) -> LocalModelId:
    """A model id from a client: a file stem, never a path."""
    text = raw.strip()
    if not text or any(c in text for c in "/\\\0") or text in (".", ".."):
        raise ValueError(f"not a model id: {raw!r}")
    return LocalModelId(text)


@dataclass(frozen=True, slots=True)
class Asset:
    path: str
    """Repository-relative."""
    size_bytes: int
    local: str | None = None
    """The name on disk when the repository's own name is generic (`mmproj-BF16.gguf`)."""
    repo: str | None = None
    revision: str = "main"

    @property
    def local_name(self) -> str:
        return self.local or PurePosixPath(self.path).name


@dataclass(frozen=True, slots=True)
class Companion:
    """A file the engine loads beside the model (vision projector, MTP head) or an optional draft."""

    role: Role
    asset: Asset


@dataclass(frozen=True, slots=True)
class Variant:
    quant: str
    files: tuple[Asset, ...]
    """Split parts in order; the first is the file the engine loads."""
    validated: bool = False
    lazy_bytes: int = 0

    @property
    def model_id(self) -> LocalModelId:
        return model_id_from_stem(PurePosixPath(self.files[0].path).name.removesuffix(".gguf"))

    @property
    def size_bytes(self) -> int:
        return sum(f.size_bytes for f in self.files)


@dataclass(frozen=True, slots=True)
class Entry:
    id: LocalModelId
    display_name: str
    description: str
    repo: str
    variants: tuple[Variant, ...]
    n_ctx_train: int
    full_layers: int
    recurrent_layers: int
    per_layer_f16: int
    swa_layers: int = 0
    swa_window: int = 0
    mtp: bool = False
    mtp_draft_depth: int = 3
    n_vocab: int = 0
    architecture: str = ""
    window_compute_bytes: int = 0
    extras: tuple[Companion, ...] = ()
    draft_spec_type: str = "draft-dspark"
    draft_min_engine: str = ""
    min_engine: str = ""
    quality: int = 0
    decode_fraction: float = 1.0
    recommend: bool = True

    def extra(self, role: Role) -> Asset | None:
        return next((c.asset for c in self.extras if c.role == role), None)

    @property
    def vision(self) -> bool:
        return self.extra("mmproj") is not None

    @property
    def draft(self) -> Asset | None:
        return self.extra("draft")

    @property
    def mtp_capable(self) -> bool:
        return self.mtp or self.extra("mtp_head") is not None

    @property
    def companions(self) -> tuple[Asset, ...]:
        """Files the engine loads beside the weights (vision projector, MTP head)."""
        return tuple(c.asset for c in self.extras if c.role != "draft")

    def profile(self, variant: Variant) -> fit.Profile:
        layers = ((fit.LayerKind.FULL, self.per_layer_f16),) * self.full_layers + (
            (fit.LayerKind.SWA, self.per_layer_f16),) * self.swa_layers + (
            (fit.LayerKind.RECURRENT, 0),) * self.recurrent_layers
        return fit.Profile(name=variant.model_id, weights=variant.size_bytes - variant.lazy_bytes,
                           n_ctx_train=self.n_ctx_train, layers=layers, swa_window=self.swa_window,
                           architecture=self.architecture, n_vocab=self.n_vocab,
                           kv_scale=1.2 if self.mtp_capable else 1.0, lazy_bytes=variant.lazy_bytes,
                           measured_window_compute=self.window_compute_bytes)

    def decide(self, variant: Variant, budget: fit.Budget) -> fit.Decision:
        overhead = fit.RUNTIME_OVERHEAD + sum(a.size_bytes for a in self.companions)
        return fit.plan(fit.as_loaded(self.profile(variant), budget), budget, mtp=self.mtp_capable,
                        fixed_overhead=overhead)

    def download_files(self, variant: Variant) -> tuple[Asset, ...]:
        """Everything a download fetches, the optional draft last."""
        draft = self.draft
        return variant.files + self.companions + ((draft,) if draft is not None else ())

    def download_bytes(self, variant: Variant) -> int:
        return sum(a.size_bytes for a in self.download_files(variant))

    def required_assets(self) -> tuple[Asset, ...]:
        """Companions a variant needs to count as downloaded. The draft never is."""
        return self.companions


@dataclass(frozen=True, slots=True)
class Choice:
    variant: Variant
    resident: bool
    reason: VariantReason


def select_variant(entry: Entry, budget: fit.Budget) -> Choice | None:
    """The entry's build for this machine, or None when physics refuses it."""
    variant = entry.variants[-1]
    decision = entry.decide(variant, budget)
    match decision:
        case fit.Refusal():
            return None
        case fit.Window(spill_bytes=spill) if spill > 0:
            return Choice(variant, False, "smallest-fits-spilled")
        case fit.Window(window=window):
            large = window >= min(fit.TARGET_WINDOW, entry.n_ctx_train or fit.FLOOR)
            return Choice(variant, True, "best-large-window" if large else "best-fits")
    return None


def is_n1x(pci_id: int) -> bool:
    """NVML packs the device id above the 16-bit vendor id."""
    return pci_id & 0xFFFF == 0x10DE and 0x2E00 <= pci_id >> 16 <= 0x2E3F


def _hardware_key(budget: fit.Budget, backend: str) -> tuple[str, str, str]:
    gpu = budget.gpu_name.partition(" (")[0]
    if budget.gpu_pci_id is not None:
        gpu = _N1X if is_n1x(budget.gpu_pci_id) else ""
    return budget.platform, "cuda" if backend == "auto" and gpu else backend, gpu


def predicted_tok_s(entry: Entry, variant: Variant, budget: fit.Budget, *, backend: str = "auto") -> float:
    """Decode is memory-bound: bandwidth over the bytes read per token, or a shipped measurement."""
    key = (*_hardware_key(budget, backend), entry.id, variant.quant, entry.mtp_draft_depth)
    measured = _MEASURED_TOK_S.get(key)
    if budget.uma and entry.mtp and measured is not None:
        return measured
    bandwidth = _CPU_GB_S if budget.cpu_engine else _UMA_GB_S if budget.uma else _DISCRETE_GB_S
    return bandwidth * 1e9 / max(1.0, variant.size_bytes * entry.decode_fraction)


@dataclass(frozen=True, slots=True)
class Catalog:
    entries: tuple[Entry, ...]

    @classmethod
    def packaged(cls) -> Catalog:
        text = Path(__file__).with_name("catalog.json").read_text(encoding="utf-8-sig")
        return cls.parse(json.loads(text))

    @classmethod
    def parse(cls, document: object) -> Catalog:
        """`CatalogError` for a document of another schema or shape. Unknown fields are ignored."""
        root = as_object(document)
        if root is None or root.get("schema_version") != SCHEMA_VERSION:
            raise CatalogError("not a catalog of schema version 3")
        models = as_array(root.get("models"))
        if not models:
            raise CatalogError("the catalog lists no models")
        try:
            return cls(tuple(_entry(row) for row in models))
        except (KeyError, TypeError, ValueError, IndexError) as error:
            raise CatalogError(f"malformed catalog entry: {error}") from None

    def by_id(self, wanted: LocalModelId) -> Entry | None:
        return next((e for e in self.entries if e.id == wanted), None)

    def owner_of(self, model_id: LocalModelId) -> tuple[Entry, Variant] | None:
        """The entry and build a staged model id belongs to."""
        for entry in self.entries:
            for variant in entry.variants:
                if variant.model_id == model_id:
                    return entry, variant
        return None

    def recommended(self, budget: fit.Budget, eligible: tuple[Entry, ...], *, backend: str = "auto"
                    ) -> tuple[Entry, Reason] | None:
        """This machine's default pick: a product default when one runs resident, else the best quality
        among resident entries at the pleasant speed floor. None otherwise: slow and spilled models
        stay available by explicit choice."""
        resident = [(e, c) for e in eligible if e.recommend
                    and (c := select_variant(e, budget)) is not None and c.resident]
        for default in _PRODUCT_DEFAULTS.get(_hardware_key(budget, backend), ()):
            match = next((e for e, _ in resident if e.id == default), None)
            if match is not None:
                return match, "product-default"
        pleasant = [(e, c) for e, c in resident
                    if predicted_tok_s(e, c.variant, budget, backend=backend) >= PLEASANT_FLOOR_TOK_S]
        if not pleasant:
            return None
        pick = max(pleasant, key=lambda pair: (pair[0].quality, -pair[1].variant.size_bytes))[0]
        gated = any(e.quality > pick.quality for e, _ in resident)
        return pick, "speed-gated-quality" if gated else "best-quality-resident"


def _field(row: JsonObject, key: str) -> object:
    if key not in row:
        raise KeyError(key)
    return row[key]


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise TypeError(f"not a number: {value!r}")
    return int(value)


def _asset(raw: object) -> Asset:
    row = as_object(raw)
    if row is None:
        raise TypeError("an asset is an object")
    local, repo = row.get("local"), row.get("repo")
    return Asset(path=str(_field(row, "path")), size_bytes=_int(_field(row, "size_bytes")),
                 local=None if local is None else str(local), repo=None if repo is None else str(repo),
                 revision=str(row.get("revision", "main")))


def _variant(raw: object) -> Variant:
    row = as_object(raw)
    files = as_array(row.get("files")) if row is not None else None
    if row is None or not files:
        raise ValueError("a build lists its files")
    return Variant(quant=str(_field(row, "quant")), files=tuple(_asset(f) for f in files),
                   validated=bool(row.get("validated")), lazy_bytes=_int(row.get("lazy_bytes", 0)))


def _entry(raw: object) -> Entry:
    row = as_object(raw)
    variants = as_array(row.get("variants")) if row is not None else None
    if row is None or not variants:
        raise ValueError("an entry lists its builds")
    extras = tuple(Companion(role, _asset(row[role])) for role in ("mmproj", "mtp_head", "draft") if row.get(role))
    return Entry(
        id=LocalModelId(str(_field(row, "id"))), display_name=str(_field(row, "display_name")),
        description=str(_field(row, "description")), repo=str(_field(row, "repo")),
        variants=tuple(_variant(v) for v in variants), n_ctx_train=_int(_field(row, "n_ctx_train")),
        full_layers=_int(_field(row, "full_layers")), recurrent_layers=_int(_field(row, "recurrent_layers")),
        per_layer_f16=_int(_field(row, "per_layer_f16")), swa_layers=_int(row.get("swa_layers", 0)),
        swa_window=_int(row.get("swa_window", 0)), mtp=bool(row.get("mtp", False)),
        mtp_draft_depth=_int(row.get("mtp_draft_depth", 3)), n_vocab=_int(row.get("n_vocab", 0)),
        architecture=str(row.get("architecture", "")), window_compute_bytes=_int(row.get("window_compute_bytes", 0)),
        extras=extras, draft_spec_type=str(row.get("draft_spec_type", "draft-dspark")),
        draft_min_engine=str(row.get("draft_min_engine", "")), min_engine=str(row.get("min_engine", "")),
        quality=_int(row.get("quality", 0)), decode_fraction=float(_int_or_float(row.get("decode_fraction", 1.0))),
        recommend=bool(row.get("recommend", True)))


def _int_or_float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"not a number: {value!r}")
    return float(value)
