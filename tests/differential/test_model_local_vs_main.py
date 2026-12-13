"""Local models against `main`: the same machine budgets price the same catalog the same way, and the same
inputs give the same hardware readings and Hugging Face file groups.

`main`'s side runs its own `hermes_cli.local_runtime` (catalog, estimator, context policy, hardware,
hf_browse) on the inputs below; only `hf_browse`'s HTTP fetch is answered from the listing given.
"""

import itertools
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.local_models_rig import Rig, open_rig

from hermes.model.local import catalog, fit, hardware, hub
from hermes.model.local.catalog import LocalModelId

from .baseline import requires_baseline, run_baseline

pytestmark = requires_baseline

GIB = 1 << 30

_MAIN = r"""
import json, sys
from hermes_cli.local_runtime import catalog as c, estimator as e, hardware as hw, hf_browse as hf
data = json.load(sys.stdin)
out = {"budgets": [], "meminfo": [], "groups": [], "fits": [], "probe": None}
for b in data["budgets"]:
    budget = e.HardwareBudget(usable_vram_bytes=b["usable"], total_device_bytes=b["total"],
                              ram_available_bytes=b["ram"], uma=b["uma"], gpu_name=b["gpu"],
                              platform=b["platform"], gpu_pci_id=b["pci"], lazy_reads=b["lazy"],
                              cpu_engine=b["cpu"])
    rows = []
    for entry in c.CATALOG:
        choice = c.select_variant(entry, budget)
        decision = entry.launch_plan(entry.variants[-1], budget).decision
        priced = None if isinstance(decision, e.PhysicsRefusal) else [decision.window, decision.spilled,
                                                                      decision.spill_bytes]
        rows.append([entry.id, None if choice is None else choice.reason_key, priced])
    picked = c.recommended_entry(budget, backend=b["backend"])
    out["budgets"].append({"rows": rows, "picked": None if picked is None else [picked[0].id, picked[1]]})
for text in data["meminfo"]:
    out["meminfo"].append(hw._linux_ram_from_meminfo(text))
hf._get_json = lambda url: data["listing"]
out["groups"] = [[g.label, list(g.paths), g.total_bytes] for g in hf.repo_files("owner/repo")]
for usable, ram, size in data["fits"]:
    budget = e.HardwareBudget(usable_vram_bytes=usable, total_device_bytes=usable, ram_available_bytes=ram)
    out["fits"].append(hf.rough_fit(size, budget))
probe = hw.probe_budget(planning=True)
out["probe"] = [probe.uma, probe.total_device_bytes, probe.usable_vram_bytes, probe.ram_available_bytes,
                probe.gpu_name, probe.gpu_pci_id]
print(json.dumps(out))
"""


def _budgets() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for vram, ram, uma in itertools.product((0, 6, 8, 12, 16, 24, 31, 48, 80, 96), (8, 16, 32, 64, 128, 256),
                                            (False, True)):
        usable = int(vram * GIB * (0.8 if uma else 0.91))
        rows.append({"usable": usable if not uma else int(ram * GIB * 0.8), "total": vram * GIB,
                     "ram": 0 if uma else ram * GIB, "uma": uma, "gpu": "", "platform": "linux", "pci": None,
                     "lazy": True, "cpu": False, "backend": "auto"})
    for cpu, lazy in ((True, True), (False, False)):
        rows.append({"usable": int(31.5 * GIB * 0.8), "total": int(31.5 * GIB), "ram": 0, "uma": True, "gpu": "",
                     "platform": "linux", "pci": None, "lazy": lazy, "cpu": cpu, "backend": "auto"})
    for pool, pci in ((128, 0x2E1210DE), (64, 0x2E1210DE), (128, None), (20, 0x2E1210DE)):
        rows.append({"usable": int(pool * GIB * 0.8), "total": pool * GIB, "ram": 0, "uma": True,
                     "gpu": "NVIDIA RTX Spark N1X (integrated)", "platform": "win32", "pci": pci, "lazy": True,
                     "cpu": False, "backend": "auto"})
    return rows


_MEMINFO = [
    "MemTotal:       16000000 kB\nMemFree:          100000 kB\nMemAvailable:    8000000 kB\n",
    "MemTotal:       16000000 kB\nMemFree:          100000 kB\nMemAvailable:          0 kB\n",
    "MemTotal:       16000000 kB\nMemFree:          100000 kB\n",
    "MemTotal:       16000000 kB\nMemAvailable:   17000000 kB\n",
    "MemTotal:              0 kB\nMemAvailable:          0 kB\n",
    "MemTotal: 16000000 MB\nMemAvailable: 1 kB\n",
    "garbage\nMemTotal:       x kB\n",
    "",
]

_LISTING = [
    {"path": "Model-Q4_K_M.gguf", "size": 5 * GIB},
    {"path": "Model-Q8_0.gguf", "size": 9 * GIB},
    {"path": "BF16/Model-BF16-00002-of-00002.gguf", "size": 7 * GIB},
    {"path": "BF16/Model-BF16-00001-of-00002.gguf", "size": 8 * GIB},
    {"path": "mmproj-F16.gguf", "size": GIB},
    {"path": "Model-draft-Q4.gguf", "size": GIB},
    {"path": "mtp-Model-Q4.gguf", "size": GIB},
    {"path": "README.md", "size": 10},
    {"path": "odd-name.gguf"},
]


@pytest.fixture(scope="module")
def main_side() -> dict[str, object]:
    fits = [[usable * GIB, ram * GIB, size * GIB] for usable, ram, size in itertools.product((0, 8, 24), (0, 16),
                                                                                           (1, 4, 12, 30))]
    return run_baseline(_MAIN, {"budgets": _budgets(), "meminfo": _MEMINFO, "listing": _LISTING, "fits": fits})


def test_every_budget_prices_the_catalog_and_picks_like_main(main_side: dict[str, object]) -> None:
    shipped = catalog.Catalog.packaged()
    theirs = main_side["budgets"]
    assert isinstance(theirs, list)
    for raw, expected in zip(_budgets(), theirs, strict=True):
        pci = raw["pci"] if isinstance(raw["pci"], int) else None
        budget = fit.Budget(usable_vram=int(str(raw["usable"])), total_device=int(str(raw["total"])),
                            ram_available=int(str(raw["ram"])), uma=bool(raw["uma"]), gpu_name=str(raw["gpu"]),
                            platform=str(raw["platform"]), gpu_pci_id=pci, lazy_reads=bool(raw["lazy"]),
                            cpu_engine=bool(raw["cpu"]))
        rows = []
        for entry in shipped.entries:
            choice = catalog.select_variant(entry, budget)
            decision = entry.decide(entry.variants[-1], budget)
            priced = ([decision.window, decision.spilled, decision.spill_bytes]
                      if isinstance(decision, fit.Window) else None)
            rows.append([entry.id, None if choice is None else choice.reason, priced])
        picked = shipped.recommended(budget, shipped.entries, backend="auto")
        assert {"rows": rows, "picked": None if picked is None else [picked[0].id, picked[1]]} == expected, raw


def test_meminfo_readings_match_main(main_side: dict[str, object]) -> None:
    ours = [list(found) if (found := hardware.parse_meminfo(text)) is not None else None for text in _MEMINFO]
    assert ours == main_side["meminfo"]


def test_repository_files_group_and_fit_like_main(main_side: dict[str, object]) -> None:
    groups = [[g.label, list(g.paths), g.total_bytes] for g in hub.group_files(_LISTING)]
    assert groups == main_side["groups"]
    fits = []
    for usable, ram, size in itertools.product((0, 8, 24), (0, 16), (1, 4, 12, 30)):
        budget = fit.Budget(usable_vram=usable * GIB, total_device=usable * GIB, ram_available=ram * GIB)
        fits.append(hub.rough_fit(hub.FileGroup("x", ("x.gguf",), size * GIB), budget))
    assert fits == main_side["fits"]


def test_this_machine_reads_as_main_reads_it(main_side: dict[str, object]) -> None:
    probe = hardware.HardwareProbe(dict(os.environ)).budget(planning=True)
    # Capacity budgets come from totals, which do not move between the two readings.
    assert [probe.uma, probe.total_device, probe.usable_vram, probe.ram_available, probe.gpu_name,
            probe.gpu_pci_id] == main_side["probe"]


_MAIN_READS = r"""
import json, sys
from hermes_cli.local_runtime.endpoint import _state_endpoint
from hermes_cli.web_routers.local_models import _active_llamacpp_model_id, local_models_status
status = local_models_status()
print(json.dumps({"endpoint": _state_endpoint(), "active": _active_llamacpp_model_id(),
                  "models": [m["id"] for m in status["models"]], "running": status["server_running"]}))
"""


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    with open_rig(tmp_path) as opened:
        yield opened


def test_main_finds_the_server_models_and_default_this_build_wrote(rig: Rig) -> None:
    rig.wait(rig.models.install_runtime(None)[0])
    rig.wait(rig.models.download(LocalModelId("tiny")).job_id)
    assert rig.models.ensure_server()
    (rig.root / "config.yaml").write_text("model:\n  default: tiny-Q4_K_M\n  provider: llamacpp\n"
                                          "local_runtime:\n  enabled: true\n")
    endpoint = rig.models.endpoint()
    assert endpoint is not None
    theirs = run_baseline(_MAIN_READS, {}, home=str(rig.root))
    assert theirs == {"endpoint": {"base_url": endpoint.base_url, "api_key": endpoint.api_key},
                      "active": "tiny-Q4_K_M", "models": ["tiny-Q4_K_M"], "running": True}
