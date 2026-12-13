"""A skill's source tree and the profile's current owner govern opt-in inline shell."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.integration.test_profile_ownership import _mark
from tests.integration.test_session_preload import profile, skill

from hermes.core.config.store import ConfigStore
from hermes.core.fs import FileLock
from hermes.core.profiles.ownership import ProfileOwner
from hermes.model.cancel import Cancelled
from hermes.tools import exec as execution
from hermes.tools.knowledge.skills import tools
from hermes.tools.knowledge.skills.preload import Selection
from hermes.tools.registry.types import ConversationState, ToolContext


def context(root: Path, *, external: Path | None = None, enabled: object = True) -> ToolContext:
    home, env = profile(root)
    store = ConfigStore(home.path)
    store.set(("skills", "inline_shell"), enabled)
    if external is not None:
        store.set(("skills", "external_dirs"), [str(external)])
    return ToolContext(home, home.path, env, store.load(lookup=env.get), "session", "cli",
                       ConversationState(profile_owner=ProfileOwner.bind(home.path)))


def capture(monkeypatch: pytest.MonkeyPatch, callback: Callable[[], object] | None = None) -> list[str]:
    """Observe launch decisions without invoking a shell."""
    calls: list[str] = []

    def record(argv: list[str], **kwargs: object) -> tuple[int, str, str, bool]:
        calls.append(argv[-1])
        if callback:
            callback()
        return 0, "SAMPLE", "", False

    monkeypatch.setattr(execution, "run_text", record)
    return calls


def lockfile(root: Path) -> Path:
    lock = root / "skills/.hub/lock.json"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"version": 1, "installed": {
        "outer": {"trust_level": "community", "install_path": "outer"}}}))
    return lock


def rendered(ctx: ToolContext, name: str) -> str:
    result = json.loads(tools.skill_view({"name": name}, ctx))
    assert result["success"], result
    return result["content"]


@pytest.mark.parametrize("external", [False, True])
@pytest.mark.parametrize("relative", ["outer", "outer/agents/inner", "mine"])
def test_install_trust_covers_nested_skills_only_in_the_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, external: bool, relative: str,
) -> None:
    calls = capture(monkeypatch)
    source, _ = profile(tmp_path / ("other" if external else "active"))
    ctx = context(tmp_path / "active", external=source.path / "skills" if external else None)
    doc = skill(source, relative, "Task ${HERMES_SESSION_ID} !`sample`")
    lockfile(source.path)
    name = doc.parent.name
    for text in (rendered(ctx, name), Selection.read(ctx, (name,), automatic=False).render(ctx, automatic=False)):
        assert "Task session " + ("SAMPLE" if relative == "mine" else "!`sample`") in text
    assert calls == (["sample", "sample"] if relative == "mine" else [])


@pytest.mark.parametrize("problem", ["truncated", "bad-shape", "directory", "redirect"])
def test_unreadable_external_install_metadata_keeps_the_snippet_literal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str,
) -> None:
    calls = capture(monkeypatch)
    source, _ = profile(tmp_path / "other")
    skill(source, "task", "!`sample`")
    lock = lockfile(source.path)
    if problem == "truncated":
        lock.write_text('{"installed":')
    elif problem == "bad-shape":
        lock.write_text('{"installed":[]}')
    else:
        lock.unlink()
        if problem == "directory":
            lock.mkdir()
        else:
            lock.symlink_to(tmp_path / "missing")
    ctx = context(tmp_path / "active", external=source.path / "skills")
    assert "!`sample`" in rendered(ctx, "task")
    assert not calls


@pytest.mark.parametrize("disabled", ["false", "off", "invalid", False])
def test_only_explicit_opt_in_runs_snippets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                          disabled: object) -> None:
    calls = capture(monkeypatch)
    ctx = context(tmp_path, enabled=disabled)
    skill(ctx.home, "task", "!`sample`")
    assert "!`sample`" in rendered(ctx, "task")
    assert not calls


@pytest.mark.parametrize("bound", [True, False])
@pytest.mark.parametrize("preload", [True, False])
@pytest.mark.parametrize("before", [False, True])
def test_profile_handoff_refuses_remaining_snippets_and_late_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: bool, bound: bool, preload: bool,
) -> None:
    ctx = context(tmp_path)
    skill(ctx.home, "task", "!`first` !`second`")
    if not bound:
        ctx.state.profile_owner = None
    if before:
        _mark(tmp_path, "default")
    calls = capture(monkeypatch, lambda: _mark(tmp_path, "default"))

    def render() -> str:
        if preload:
            return Selection.read(ctx, ("task",), automatic=False).render(ctx, automatic=False)
        return rendered(ctx, "task")

    if bound:
        with pytest.raises(Cancelled, match="runs elsewhere"):
            render()
    else:
        content = render()
        assert content.count("[inline-shell refused:") == 2
        assert "SAMPLE" not in content
    assert calls == ([] if before else ["first"])
    assert not (tmp_path / "skills/.usage.json").exists()


def test_changed_install_trust_stops_further_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = context(tmp_path)
    skill(ctx.home, "outer", "!`first` !`second`")
    calls = capture(monkeypatch, lambda: lockfile(tmp_path))
    assert "!`second`" in rendered(ctx, "outer")
    assert calls == ["first"]


def test_usage_waiting_for_a_lock_does_not_write_after_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = context(tmp_path)
    skill(ctx.home, "task", "plain")
    acquire = FileLock.__enter__

    def move(lock: FileLock) -> FileLock:
        if lock.path.endswith(".usage.json.lock"):
            _mark(tmp_path, "default")
        return acquire(lock)

    monkeypatch.setattr(FileLock, "__enter__", move)
    with pytest.raises(Cancelled, match="runs elsewhere"):
        rendered(ctx, "task")
    assert not (tmp_path / "skills/.usage.json").exists()
