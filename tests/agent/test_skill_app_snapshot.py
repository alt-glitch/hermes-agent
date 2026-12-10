"""Application requirements survive disk and in-process skill-index reuse."""

import sys

from hermes_platform import declaration


def test_application_gate_rechecks_snapshot_without_losing_description(tmp_path, monkeypatch):
    """The index rows are cached on disk and in memory, but the required-app gate is evaluated on every
    build: an app appearing or disappearing shows or hides its skill, and the row keeps its description."""
    from agent import prompt_builder as pb

    monkeypatch.setattr(declaration, "_REGISTRY", {})
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    skill = tmp_path / "skills" / "app-guide" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(
        "---\nname: app-guide\ndescription: Application instructions.\n"
        "requires_apps: [thing]\n---\nHelp with the application.\n", encoding="utf-8",
    )
    app = tmp_path / "application.exe"
    declaration.register("thing", declaration.parse_declaration(
        "thing", {sys.platform: {"presence": "executable", "location": str(app)}},
        {"app": True}, where="test-plugin/plugin.yaml",
    ))
    pb.clear_skills_system_prompt_cache()
    assert "app-guide" not in pb.build_skills_system_prompt()
    assert (tmp_path / ".skills_prompt_snapshot.json").is_file()
    app.write_text("presence fixture", encoding="utf-8")
    assert "app-guide: Application instructions." in pb.build_skills_system_prompt()
    app.unlink()
    assert "app-guide" not in pb.build_skills_system_prompt()
    pb.clear_skills_system_prompt_cache()
    assert "app-guide" not in pb.build_skills_system_prompt()
