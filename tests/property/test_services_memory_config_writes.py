"""HON-1's sibling (`notes/bugclasses/cron-time-misc.md`): `main`'s `memory off` / `memory setup` save
`memory.provider` by load, change, save with no lock (`hermes_cli/memory_setup.py` `_save_active_provider`;
45764b83db moved the load later but kept the window), so a config change another process saves in between is
lost. Property: whatever other settings other writers save at the same moment, after `hermes memory off` and
those writes all finish, config.yaml holds every one of them and `memory.provider: ''`.

`off` runs in-process on threads (a process per example would take minutes); the lock it relies on
(`ConfigStore.update`'s file lock) is the same across threads and processes.
"""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.config.yaml import parse
from hermes.services.memory import off

KEYS = st.lists(st.from_regex(r"[a-z][a-z_]{0,8}", fullmatch=True).filter(lambda k: k != "memory"), min_size=1,
                max_size=6, unique=True)


def race(root: Path, keys: list[str]) -> dict:
    store = ConfigStore(root)
    start = threading.Barrier(len(keys) + 1)

    def other(key: str) -> None:
        start.wait()
        ConfigStore(root).set(("extra", key), f"value-{key}")

    threads = [threading.Thread(target=other, args=(k,)) for k in keys]
    for t in threads:
        t.start()
    start.wait()
    off(store, lambda _line: None)
    for t in threads:
        t.join()
    return parse((root / "config.yaml").read_text())


@settings(max_examples=40, deadline=None)
@example(keys=["a", "b", "c", "d", "e", "f"])
@given(keys=KEYS)
def test_memory_off_loses_no_concurrent_setting(keys: list[str]) -> None:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "config.yaml").write_text("_config_version: 57\nmemory:\n  provider: honcho\nextra: {}\n")
        tree = race(root, keys)
    assert "provider" not in (tree.get("memory") or {})
    assert tree["extra"] == {k: f"value-{k}" for k in keys}
