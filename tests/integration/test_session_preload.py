"""Skills pin to one profile and conversation. No provider call is needed to inspect the request prefix."""

import json
from pathlib import Path

import pytest

from hermes.agent import Session, SessionOptions, UserMessage
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.skills.preload import Unavailable


def profile(path: Path) -> tuple[Home, dict[str, str]]:
    home = Home.at(path)
    path.mkdir(parents=True, exist_ok=True)
    (path / "config.yaml").write_text(
        "model:\n  provider: custom\n  default: sample\n  base_url: http://127.0.0.1:12344/v1\n")
    return home, {"HOME": str(path), "HERMES_HOME": str(path), "HERMES_BUNDLED_SKILLS": str(path / "empty"),
                  "OPENAI_API_KEY": "sk-fake-test"}


def skill(home: Home, path: str, text: str) -> Path:
    folder = home.path / "skills" / path
    folder.mkdir(parents=True, exist_ok=True)
    doc = folder / "SKILL.md"
    doc.write_text(f"---\nname: {folder.name}\ndescription: Demo\n---\n\n{text}\n")
    return doc


def test_deduplicates_aliases_and_freezes_auto_and_explicit_skills(tmp_path: Path) -> None:
    home, env = profile(tmp_path)
    first = skill(home, "catalog/map", "Use ${HERMES_SKILL_DIR}, task ${HERMES_SESSION_ID}.")
    other = skill(home, "tally", "Count the marks.")
    (other.parent / "references").mkdir()
    (other.parent / "references/units.md").write_text("Units")
    store = ConfigStore(home.path)
    store.set(("skills", "auto_load"), ["map", "catalog/map", "typo"])
    options = SessionOptions(platform="desktop", skills=("catalog:map", "tally", "tally", "unknown"))
    with Session.open(home, environ=env, cwd=tmp_path, options=options) as session:
        sid, prompt = session.id, session.transcript.system
        assert prompt.count(f"Use {first.parent}, task {sid}.") == 1
        assert prompt.count("Count the marks.") == 1
        assert 'The "map" skill is auto-loaded' in prompt and '"tally" skill preloaded.' in prompt
        assert "references/units.md" in prompt
        assert "typo" not in prompt and "unknown" not in prompt
        session.transcript.append_user(UserMessage.typed("Map it."))
        skill(home, "catalog/map", "Changed map.")
        skill(home, "tally", "Changed count.")
        session.context_breakdown()
    with Session.resume(home, sid, environ=env) as resumed:
        assert resumed.transcript.system == prompt
        resumed.context_breakdown()
        assert "Count the marks." in resumed.transcript.system
    counters = json.loads((tmp_path / "skills/.usage.json").read_text())
    assert counters["map"]["use_count"] == counters["tally"]["use_count"] == 1
    with Session.open(home, environ=env, cwd=tmp_path) as new:
        assert "Changed map." in new.transcript.system
        assert "Changed count." not in new.transcript.system


def test_auto_load_does_not_cross_home_or_policy_boundaries(tmp_path: Path) -> None:
    one, env = profile(tmp_path / "one")
    two, _ = profile(tmp_path / "two")
    for home in (one, two):
        skill(home, "trip", f"Only {home.path.name} here.")
        ConfigStore(home.path).set(("skills", "auto_load"), ["trip", "missing"])
    with Session.open(two, environ=env, cwd=tmp_path) as session:
        assert "Only two here." in session.transcript.system and "Only one here." not in session.transcript.system
    for options in (SessionOptions(ignore_rules=True), SessionOptions(toolsets=("file",))):
        with Session.open(one, environ=env, cwd=tmp_path, options=options) as session:
            assert "Only one here." not in session.transcript.system
    assert not (one.path / "skills/.usage.json").exists()


def test_unknown_ambiguous_disabled_and_isolated_requests_are_not_forced(tmp_path: Path) -> None:
    home, env = profile(tmp_path)
    for path in ("one/test", "two/test", "disabled", "off-here"):
        skill(home, path, f"Contents of {path}")
    store = ConfigStore(tmp_path)
    store.set(("skills", "disabled"), ["disabled"])
    store.set(("skills", "platform_disabled"), {"cli": ["off-here"]})
    for name in ("missing", "test", "disabled", "off-here", "../other"):
        with pytest.raises(Unavailable, match="Ambiguous" if name == "test" else "--skills"):
            Session.open(home, environ=env, cwd=tmp_path, options=SessionOptions(skills=(name,)))
    with pytest.raises(Unavailable, match="isolated"):
        isolated = SessionOptions(skills=("one/test",), ignore_user_config=True)
        Session.open(home, environ=env, cwd=tmp_path, options=isolated)
    assert not (home.path / "state.db").exists()
    options = SessionOptions(skills=("one/test",), ignore_rules=True)
    with Session.open(home, environ=env, cwd=tmp_path, options=options) as session:
        assert "Contents of one/test" in session.transcript.system
        assert "Contents of two/test" not in session.transcript.system
