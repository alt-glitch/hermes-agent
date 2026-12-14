"""A memory factory cannot hand two sessions the same live instance."""

import gc
import weakref
from collections.abc import Mapping
from pathlib import Path

import pytest
from hermes_plugin.memory import MemoryProvider
from tests.integration.test_plugin_memory import CONFIG, install

from hermes.core.home import Home
from hermes.plugins import Plugins, bind_memory


class Notes(MemoryProvider):
    name = "notebook"

    def __init__(self) -> None:
        self.events: list[str] = []
        self.fail = ""

    def __eq__(self, other: object) -> bool:
        # Deliberately unhashable. Equal providers can still be independent objects.
        return isinstance(other, Notes)

    def configure(self, settings: Mapping[str, object]) -> None:
        self.events.append("configure")
        if self.fail == "configure":
            raise RuntimeError("bad settings")

    def shutdown(self) -> None:
        self.events.append("shutdown")
        if self.fail == "shutdown":
            raise RuntimeError("cleanup failed")


def _host(path: Path, monkeypatch: pytest.MonkeyPatch, instance: object) -> Plugins:
    install(path)
    (path / "config.yaml").write_text(CONFIG)
    plugins = Plugins.open(Home.at(path), {})
    monkeypatch.setattr(plugins, "call", lambda *args, **kwargs: instance)
    return plugins


def test_a_provider_never_moves_with_a_shared_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    notes = Notes()
    first = _host(tmp_path / "one", monkeypatch, notes)
    second = _host(tmp_path / "two", monkeypatch, notes)
    held = bind_memory(first, notes.name, {})
    assert held is not None
    assert bind_memory(second, notes.name, {}) is None
    assert bind_memory(first, notes.name, {}, probe=True) is None
    assert notes.events == ["configure"]
    held.close()
    assert bind_memory(second, notes.name, {}) is None
    assert notes.events == ["configure", "shutdown"]
    fresh = bind_memory(first, notes.name, {})
    assert fresh is not None
    held.close()
    assert not held.available() and fresh.available()
    fresh.close()
    assert notes.events == ["configure", "shutdown"] * 2


@pytest.mark.parametrize("phase", ["configure", "shutdown"])
def test_provider_failure_releases_the_same_profile_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str,
) -> None:
    notes = Notes()
    notes.fail = phase
    plugins = _host(tmp_path, monkeypatch, notes)
    old = bind_memory(plugins, notes.name, {})
    if phase == "configure":
        assert old is None
    else:
        assert old is not None
        old.close()
    notes.fail = ""
    fresh = bind_memory(plugins, notes.name, {})
    assert fresh is not None
    fresh.close()
    assert notes.events == ["configure", "shutdown"] * 2


def test_identity_claims_are_weak_and_do_not_depend_on_provider_equality(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    one, two = Notes(), Notes()
    ref = weakref.ref(one)
    with monkeypatch.context() as context:
        first = bind_memory(_host(tmp_path / "one", context, one), one.name, {})
        second = bind_memory(_host(tmp_path / "two", context, two), two.name, {})
        assert first is not None and second is not None
        first.close()
        second.close()
    del first, one
    gc.collect()
    assert ref() is None


def test_untrackable_factory_result_is_refused_without_calling_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Proxy:
        __slots__ = ()
        __class__ = MemoryProvider
        name = "notebook"

        def configure(self, _settings: object) -> None:
            observed.append("configured")

    observed: list[str] = []
    proxy = Proxy()
    with pytest.raises(TypeError):
        weakref.ref(proxy)
    assert bind_memory(_host(tmp_path, monkeypatch, proxy), "notebook", {}) is None
    assert observed == []


def test_stale_weakref_cleanup_does_not_erase_a_reused_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes.plugins.bindings import memory

    # Simulate a delayed finalizer after Python reuses an object id.
    monkeypatch.setattr(memory, "id", lambda _item: -1, raising=False)
    with monkeypatch.context() as context:
        first = bind_memory(_host(tmp_path / "one", context, Notes()), "notebook", {})
        assert first is not None
        stale = memory.CLAIMS._table[-1].provider
        first.close()
    second = bind_memory(_host(tmp_path / "two", monkeypatch, Notes()), "notebook", {})
    assert second is not None
    del first
    gc.collect()
    assert stale() is None and second.available()
    second.close()


def test_timed_out_worker_keeps_its_claim_only_until_it_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    notes = Notes()
    plugins = _host(tmp_path, monkeypatch, notes)
    plugins.hook_timeout = 0.25
    old = bind_memory(plugins, notes.name, {})
    assert old is not None
    release, started = threading.Event(), threading.Event()

    def blocking() -> bool:
        started.set()
        release.wait(5)
        return True

    try:
        assert not old.invoke("is_available", blocking, False)
        assert started.is_set()
        old.close()
        assert bind_memory(plugins, notes.name, {}) is None
    finally:
        release.set()
        for thread in old.activation.stuck.running:
            thread.join(2)
    fresh = bind_memory(plugins, notes.name, {})
    assert fresh is not None
    fresh.close()
