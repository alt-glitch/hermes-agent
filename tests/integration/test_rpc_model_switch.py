"""A slash model switch changes one owner and refuses invalid intent before any write."""

from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_rpc_session_actions import ROOT
from tests.integration.test_rpc_session_effort import _seed
from tests.integration.test_rpc_settings import Client


@pytest.mark.parametrize("args", [
    "next --reasoning typo --global", "next --once --global", "reset --session",
    "next --provider", "next --bogus", "next --session --global", "next --provider absent",
])
def test_refused_switch_keeps_both_owners(tmp_path: Path, args: str) -> None:
    config = _seed(tmp_path)
    with closing(Client(tmp_path)) as client:
        before = client.ok("sessions.get", ROOT)
        assert client.fails("commands.run", {**ROOT, "request": "switch", "line": "/model " + args}) == "invalid_params"
        assert client.ok("sessions.get", ROOT) == before
    assert (tmp_path / "config.yaml").read_bytes() == config


def test_slash_effort_and_reset_travel_with_the_session(tmp_path: Path) -> None:
    config = _seed(tmp_path)
    with closing(Client(tmp_path)) as client:
        client.ok("commands.run", {**ROOT, "request": "switch",
                                   "line": "/model next —provider custom \u2013reasoning low --session"})
        after = client.ok("sessions.get", ROOT)
        assert (after["model"], after["provider"], after["reasoning"]) == ("next", "custom", "low")
        client.ok("commands.run", {**ROOT, "request": "reset", "line": "/model reset"})
        reset = client.ok("sessions.get", ROOT)
        assert (reset["model"], reset["provider"], reset["reasoning"]) == ("local-model", "custom", None)
    assert (tmp_path / "config.yaml").read_bytes() == config


def test_global_switch_saves_both_model_and_effort(tmp_path: Path) -> None:
    _seed(tmp_path)
    with closing(Client(tmp_path)) as client:
        client.ok("commands.run", {**ROOT, "request": "switch",
                                   "line": "/model next --provider custom --reasoning low --global"})
        after = client.ok("sessions.get", ROOT)
        assert (after["model"], after["provider"], after["reasoning"]) == ("next", "custom", "low")
    with closing(Client(tmp_path)) as client:
        info = client.ok("session.info", {"session": "fresh", "create": {"source": "tui"}})
        assert (info["model"], info["provider"], info["reasoning"]) == ("next", "custom", "low")


def test_plan_only_reads_and_a_stale_global_save_cannot_overwrite_an_edit(tmp_path: Path) -> None:
    config = _seed(tmp_path)
    with closing(Client(tmp_path)) as client:
        plan = client.ok("models.plan", {"args": "next --reasoning low --global"})
        assert plan["step"] == {"kind": "apply", "choice": {"provider": "custom", "model": "next"}, "reasoning": "low"}
        assert plan["persist"]
        assert client.ok("models.plan", {"args": "--provider custom"})["step"] == {"kind": "pick", "provider": "custom"}
        assert client.ok("sessions.get", ROOT)["model"] == "local-model"
        assert (tmp_path / "config.yaml").read_bytes() == config
        path = tmp_path / "config.yaml"
        changed = config.replace(b"local-model", b"later")
        path.write_bytes(changed)
        assert client.fails("models.set_default", {"choice": plan["step"]["choice"], "revision": plan["revision"],
                                                   "reasoning": "low"}) == "conflict"
        assert path.read_bytes() == changed


@pytest.mark.parametrize(("setting", "persist"), [("true", True), ("false", False), ('"false"', False)])
def test_only_a_boolean_opt_in_persists_an_unscoped_switch(tmp_path: Path, setting: str, persist: bool) -> None:
    config = _seed(tmp_path).replace(b"model:\n", f"model:\n  persist_switch_by_default: {setting}\n".encode())
    (tmp_path / "config.yaml").write_bytes(config)
    with closing(Client(tmp_path)) as client:
        assert client.ok("models.plan", {"args": "next --provider custom"})["persist"] is persist
        assert not client.ok("models.plan", {"args": "next --session"})["persist"]
    assert (tmp_path / "config.yaml").read_bytes() == config
