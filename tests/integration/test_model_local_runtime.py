"""Local models end to end below the wire: real files, real downloads from a local HTTP server, the engine
installed by pm from a pinned archive, and a stand-in llama-server (`fake_llama_server.py`) started,
adopted and stopped as the real router would be.

The edge cases are those `main`'s fix history records (E-numbers in `_refs/notes/plans/desktop-v1-local.md`).
"""

import collections
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import httpx
import psutil
import pytest
from tests.integration.local_models_rig import DISCRETE, WAIT, FixedProbe, Gate, Rig, open_rig

from hermes.core import home
from hermes.core.home import Home
from hermes.model.local import catalog, fit
from hermes.model.local.catalog import Catalog, LocalModelId
from hermes.model.local.jobs import LocalJobId, measure
from hermes.model.local.server import ServerRecord
from hermes.model.local.service import LocalModels, LocalModelsError
from hermes.model.routing import RouteError, RouteRequest, resolve

GIB = 1 << 30


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    with open_rig(tmp_path) as opened:
        yield opened


def test_a_download_shows_progress_pauses_resumes_and_survives_a_missing_draft(rig: Rig) -> None:
    gate = Gate(after=65536)
    rig.files.gates["/org/tiny/resolve/main/tiny-Q4_K_M.gguf"] = gate
    started = rig.models.download(LocalModelId("tiny"))
    assert started.model_id == "tiny-Q4_K_M" and not started.already_downloaded
    view = rig.wait(started.job_id, lambda v: v.transfer.done > 0)
    assert view.kind == "model-download" and view.target == "Tiny (Q4_K_M)" and view.model_id == "tiny"
    assert view.phase == "downloading" and view.can_pause and view.transfer.total == 300_000 + 2048
    assert rig.models.pause(LocalJobId(view.job_id)) is True
    gate.open.set()
    paused = rig.wait(view.job_id)
    # E20: a paused job keeps its counters and offers resume; E7: and shows no rate.
    assert paused.status == "paused" and paused.can_resume and not paused.can_pause
    assert paused.transfer.done > 0 and paused.transfer.rate is None
    # E13: the partial bytes stay out of the listing.
    assert rig.models.library.staged_ids() == []
    assert any(rig.models.library.partials.glob("tiny-Q4_K_M.gguf.part"))
    assert rig.models.resume(LocalJobId(view.job_id)) is True
    done = rig.wait(view.job_id)
    assert done.status == "done", done.error
    assert done.phase == "done" and done.detail == "Tiny ready"
    assert ("/org/tiny/resolve/main/tiny-Q4_K_M.gguf", f"bytes={paused.transfer.done}-") in rig.files.requests
    on_disk = rig.models.library.models / "tiny-Q4_K_M.gguf"
    assert on_disk.read_bytes() == rig.files.files["/org/tiny/resolve/main/tiny-Q4_K_M.gguf"]
    assert (rig.models.library.assets / "mmproj-tiny.gguf").is_file()
    # E6: the draft 404s; the model is downloaded all the same.
    assert ("/org/drafts/resolve/main/tiny-draft.gguf", None) in rig.files.requests
    assert not (rig.models.library.assets / "tiny-draft.gguf").exists()
    row = next(r for r in rig.models.catalog_rows() if r.id == "tiny")
    assert row.downloaded is not None and row.downloaded.model_id == "tiny-Q4_K_M"
    # As in main, a missing optional draft is fetched again on the next download (and may fail again).
    assert rig.wait(rig.models.download(LocalModelId("tiny")).job_id).status == "done"
    status = rig.models.status()
    assert [m.id for m in status.models] == ["tiny-Q4_K_M"] and status.server is None


def test_the_rate_is_a_slope_over_a_trailing_window_and_unknown_when_unmeasurable() -> None:
    samples: collections.deque[tuple[float, int]] = collections.deque()
    assert measure(samples, 0, 100) is None
    samples.append((0.0, 0))
    samples.append((0.2, 10))
    assert measure(samples, 10, 100) is None  # too short to divide by
    samples.append((2.0, 1000))
    rate = measure(samples, 1000, 3000)
    assert rate is not None and rate.bytes_per_sec == 500.0 and rate.eta_seconds == 4
    stalled: collections.deque[tuple[float, int]] = collections.deque([(0.0, 50), (5.0, 50)])
    assert measure(stalled, 50, 100) is None
    unknown = measure(collections.deque([(0.0, 0), (1.0, 10)]), 10, None)
    assert unknown is not None and unknown.eta_seconds is None


def _launch(rig: Rig) -> dict[str, object]:
    return json.loads(rig.record.read_text())


def test_install_activate_serve_eject_and_stop_like_main(rig: Rig) -> None:
    status = rig.models.status()
    assert not status.runtime.backend and status.runtime.tag == "b99999"
    with pytest.raises(LocalModelsError) as refused:
        rig.models.activate(LocalModelId("tiny-Q4_K_M"))
    assert refused.value.kind == "not_found"
    job_id, backend, tag = rig.models.install_runtime(None)
    assert (backend, tag) == ("cpu", "b99999")
    installed = rig.wait(job_id)
    assert installed.status == "done", installed.error
    assert installed.detail == "llama.cpp b99999 ready (cpu)"
    assert rig.models.status().runtime.backend == "cpu"
    rig.wait(rig.models.download(LocalModelId("tiny")).job_id)
    activated = rig.wait(rig.models.activate(LocalModelId("tiny-Q4_K_M")))
    assert activated.status == "done", activated.error
    assert activated.detail == "tiny-Q4_K_M is the default for new chats"
    assert rig.settings.assigned == ["tiny-Q4_K_M"] and rig.settings.enabled
    status = rig.models.status()
    assert status.server is not None and status.active_model_id == "tiny-Q4_K_M"
    launch = _launch(rig)
    argv = launch["argv"]
    assert isinstance(argv, list)
    # E10: the key goes by file, never argv, and the file holds exactly the key.
    key = (rig.root / "runtimes" / "llamacpp" / ".api_key").read_text()
    assert "--api-key" not in argv and argv[argv.index("--api-key-file") + 1].endswith(".api_key")
    assert launch["key"] == key and oct((rig.root / "runtimes" / "llamacpp" / ".api_key").stat().st_mode)[-3:] == "600"
    # E12: main's flags; E11: no credential-shaped environment.
    for flag in ("--no-ui", "--models-autoload", "--metrics", "--slots", "--jinja"):
        assert flag in argv
    assert argv[argv.index("--host") + 1] == "127.0.0.1"
    assert "OPENAI_API_KEY" not in launch["env"] and "SOME_TOKEN" not in launch["env"]
    assert "FAKE_LLAMA_RECORD" in launch["env"]
    # main's server.json, readable by main.
    record = ServerRecord.parse(json.loads((rig.root / "runtimes" / "llamacpp" / "server.json").read_text()))
    assert record is not None and record.owner_pid == os.getpid() and record.start_time is not None
    assert record.endpoint.base_url == status.server.base_url and record.endpoint.api_key == key
    # The first message loads the model; eject frees it.
    endpoint = rig.models.endpoint()
    assert endpoint is not None
    reply = httpx.post(endpoint.base_url + "/chat/completions", json={"model": "tiny-Q4_K_M", "messages": []},
                       headers={"Authorization": f"Bearer {key}"})
    assert reply.json()["choices"][0]["message"]["content"] == "Paris"
    serving = rig.models.status().server
    assert serving is not None and serving.loaded == {"tiny-Q4_K_M": "loaded"}
    placement = serving.placement["tiny-Q4_K_M"]
    assert placement.granted is not None and placement.granted.label == "64K" and placement.planned is not None
    rig.models.eject(LocalModelId("tiny-Q4_K_M"))
    after = rig.models.status().server
    assert after is not None and after.loaded == {}
    # E14/E16: another process sees and uses the server, and may not stop it while its owner lives.
    other = rig.other()
    try:
        assert other.endpoint() == endpoint and other.ensure_server()
        with pytest.raises(LocalModelsError) as owned:
            other.set_server("stop")
        assert owned.value.kind == "conflict"
    finally:
        other.close()
    pid = int(str(launch["pid"]))
    rig.models.set_server("stop")
    assert not rig.settings.enabled and rig.models.status().server is None
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    rig.models.set_server("start")
    assert rig.settings.enabled and rig.models.status().server is not None


def test_an_orphaned_server_is_replaced_and_a_reused_pid_is_never_adopted(rig: Rig) -> None:
    rig.wait(rig.models.install_runtime(None)[0])
    rig.wait(rig.models.download(LocalModelId("tiny")).job_id)
    assert rig.models.ensure_server()
    first = int(str(_launch(rig)["pid"]))
    state = rig.root / "runtimes" / "llamacpp" / "server.json"
    record = json.loads(state.read_text())
    # E16: the recorded owner is a process that has exited: the server is an orphan.
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    record.update(owner_pid=gone.pid, owner_start_time=1)
    state.write_text(json.dumps(record))
    survivor = rig.other()
    try:
        assert survivor.endpoint() is not None
        assert survivor.ensure_server()
        assert int(str(_launch(rig)["pid"])) != first
        assert not psutil.pid_exists(first) or psutil.Process(first).status() == psutil.STATUS_ZOMBIE
        # E15: a record naming a live pid of another incarnation is not a server.
        current = json.loads(state.read_text())
        current.update(start_time=int(current["start_time"]) + 10_000)
        state.write_text(json.dumps(current))
        assert survivor.runtime.live() is None
    finally:
        survivor.close()


def test_quickstart_installs_prices_again_downloads_serves_and_assigns(rig: Rig) -> None:
    # Before the engine is installed this machine reads small (only `split` fits); the installed engine
    # sees the card, and the pick changes to `tiny` before any byte is fetched (E4).
    rig.budget[0] = fit.Budget(usable_vram=4 * GIB, total_device=5 * GIB, ram_available=0, uma=True, platform="linux")
    engines = rig.models.engines

    def priced() -> fit.Budget:
        return DISCRETE if engines.installed("auto") is not None else rig.budget[0]

    rig.models.hardware = FixedProbe(priced)
    gate = Gate(after=1024)
    rig.files.gates["/org/tiny/resolve/main/tiny-Q4_K_M.gguf"] = gate
    started = rig.models.quickstart(None)
    assert started.needs_runtime and started.needs_download and started.model_id == "split"
    assert started.job_id is not None
    rig.wait(started.job_id, lambda v: v.phase == "downloading")
    # E21: one setup at a time.
    with pytest.raises(LocalModelsError) as busy:
        rig.models.quickstart(None)
    assert busy.value.kind == "conflict" and str(busy.value) == "Setup is already running"
    gate.open.set()
    done = rig.wait(started.job_id)
    assert done.status == "done", done.error
    assert done.target == "Tiny" and done.model_id == "tiny"
    assert done.detail == "Tiny is ready — new chats use it"
    assert rig.settings.assigned == ["tiny-Q4_K_M"] and rig.settings.enabled
    assert rig.models.status().server is not None
    again = rig.models.quickstart(None)
    assert not again.needs_runtime and again.download_bytes == 4096  # only the draft that 404s
    assert rig.wait(again.job_id).status == "done"


def test_no_recommendation_refuses_quickstart_and_explicit_models_still_price(rig: Rig) -> None:
    # E5: an integrated GPU where nothing reaches the speed floor: no pick, every model still listed.
    rig.budget[0] = fit.Budget(usable_vram=int(0.000_003 * GIB), total_device=0, ram_available=8 * GIB, uma=True,
                               cpu_engine=True)
    rows = rig.models.catalog_rows()
    assert all(r.recommended is None for r in rows)
    assert [type(r.fit).__name__ for r in rows] == ["Fits", "Fits"]
    with pytest.raises(LocalModelsError) as refused:
        rig.models.quickstart(None)
    assert refused.value.kind == "conflict" and "No automatic recommendation" in str(refused.value)


def test_the_library_lists_only_whole_models_and_moves_legacy_ones_in(rig: Rig, monkeypatch: pytest.MonkeyPatch,
                                                                     tmp_path: Path) -> None:
    library = rig.models.library
    library.models.mkdir(parents=True)
    (library.models / "a-00001-of-00002.gguf").write_bytes(b"x" * 10)
    (library.models / "a-00002-of-00002.gguf").write_bytes(b"y" * 30)
    (library.models / "b-00001-of-00003.gguf").write_bytes(b"x")
    (library.models / "b-00003-of-00003.gguf").write_bytes(b"x")
    (library.models / "dangling.gguf").symlink_to(tmp_path / "nowhere.gguf")
    (library.models / "notes.txt").write_text("x")
    # E1/E2: the incomplete split and the dangling link are not models; the split is sized by every part.
    assert [(m.id, m.size_bytes) for m in library.staged()] == [("a", 40)]
    assert library.staged_ids() == ["a"]
    with pytest.raises(LocalModelsError):
        rig.models.activate(LocalModelId("b"))  # a split still downloading is not a model to serve
    # E3: a model left in a profile's old models directory moves into the machine's.
    legacy = rig.root / "profiles" / "work" / "models"
    (legacy / "assets").mkdir(parents=True)
    (legacy / "old.gguf").write_bytes(b"z")
    (legacy / "a-00001-of-00002.gguf").write_bytes(b"keep")
    (legacy / "assets" / "mmproj-old.gguf").write_bytes(b"m")
    assert [m.id for m in rig.models.status().models] == ["a", "old"]
    assert (legacy / "a-00001-of-00002.gguf").read_bytes() == b"keep"  # same name present: left alone
    assert (library.assets / "mmproj-old.gguf").is_file() and not (legacy / "assets").exists()
    # E17: no hard links on this platform: a symlink, and the original stays when Hermes deletes it.
    source = tmp_path / "mine.gguf"
    source.write_bytes(b"weights")
    monkeypatch.delattr(os, "link")
    assert rig.models.sideload(source) == ("mine", False)
    assert (library.models / "mine.gguf").is_symlink()
    assert rig.models.sideload(source) == ("mine", True)
    with pytest.raises(LocalModelsError):
        rig.models.sideload(tmp_path / "notes.txt")
    # E22: delete removes every part; nothing on disk is a 404.
    rig.models.delete(LocalModelId("a"))
    assert not list(library.models.glob("a-*.gguf"))
    rig.models.delete(LocalModelId("mine"))
    assert source.read_bytes() == b"weights"
    with pytest.raises(LocalModelsError) as missing:
        rig.models.delete(LocalModelId("a"))
    assert missing.value.kind == "not_found"


def test_browsed_downloads_stage_under_the_first_files_name(rig: Rig) -> None:
    started = rig.models.download_browsed("org/split", ["split-Q4_K_M-00001-of-00002.gguf",
                                                        "split-Q4_K_M-00002-of-00002.gguf", "README.md"])
    assert started.model_id == "split-Q4_K_M"
    view = rig.wait(started.job_id)
    assert view.status == "done", view.error
    assert view.target == "split-Q4_K_M (from org/split)" and view.transfer.done == 5120
    assert rig.models.library.staged_ids() == ["split-Q4_K_M"]
    assert rig.models.download_browsed("org/split", ["split-Q4_K_M-00001-of-00002.gguf"]).already_downloaded
    with pytest.raises(LocalModelsError):
        rig.models.download_browsed("org/split", ["README.md"])


def test_a_catalog_of_another_schema_is_ignored(rig: Rig) -> None:
    shipped = catalog.Catalog.packaged()
    with pytest.raises(catalog.CatalogError):
        Catalog.parse({"schema_version": 2, "models": []})
    with pytest.raises(catalog.CatalogError):
        Catalog.parse({"schema_version": 3, "models": [{"id": "x"}]})
    newer = json.loads(Path(catalog.__file__).with_name("catalog.json").read_text())
    newer["models"] = newer["models"][:1]
    rig.files.files["/catalog.json"] = json.dumps({**newer, "schema_version": 4}).encode()
    models = LocalModels(rig.root, lambda: rig.settings, rig.models.engines, environ={}, hub_endpoint=rig.files.url,
                         catalog_url=f"{rig.files.url}/catalog.json", hardware=rig.models.hardware)
    try:
        # E9: the first read fetches at once (never "refreshed at boot"); another schema keeps what shipped.
        models.catalog_rows()
        assert rig.files.fetched.wait(30)
        models.refresh_catalog()
        assert models.catalog == shipped
        rig.files.files["/catalog.json"] = json.dumps(newer).encode()
        models.refresh_catalog()
        assert [e.id for e in models.catalog.entries] == [newer["models"][0]["id"]]
    finally:
        models.close()


def test_a_llamacpp_turn_routes_to_the_managed_server(rig: Rig) -> None:
    request = RouteRequest(provider="llamacpp", model="tiny-Q4_K_M")
    with home.bind(Home.at(rig.root)):
        with pytest.raises(RouteError):
            resolve(request, {})
        rig.wait(rig.models.install_runtime(None)[0])
        rig.wait(rig.models.download(LocalModelId("tiny")).job_id)
        assert rig.models.ensure_server()
        endpoint = rig.models.endpoint()
        assert endpoint is not None
        route = resolve(request, {})
    assert route.local_runtime and route.model == "tiny-Q4_K_M"
    assert str(route.endpoint).rstrip("/") == endpoint.base_url and route.api_key.reveal() == endpoint.api_key


def test_the_server_comes_back_on_start_when_the_profile_has_it_on(rig: Rig) -> None:
    assert rig.models.start_if_enabled() is None  # off, and nothing to serve
    rig.wait(rig.models.install_runtime(None)[0])
    rig.wait(rig.models.download(LocalModelId("tiny")).job_id)
    assert rig.models.start_if_enabled() is None  # a model, but the profile has the server off
    rig.settings.enabled = True
    later = rig.other()
    try:
        boot = later.start_if_enabled()
        assert boot is not None and boot.wait(WAIT) is not None
        assert later.status().server is not None
    finally:
        later.close()
    assert rig.models.status().server is None  # the process that started it stopped it on close
