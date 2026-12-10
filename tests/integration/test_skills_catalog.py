"""One catalog answers every skill surface: skills_list, skill_view, the prompt index, slash commands and
skill_manage resolve a name the same way over the four root tiers, refuse the same same-tier collisions,
hide the same disabled skills and edit the copy skill_view showed.

Real skill directories under the test's HERMES_HOME (conftest gives each test its own), a real git
project trusted through config, real config.yaml files.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent.prompt_builder import build_skills_system_prompt
from agent.runtime_cwd import reset_session_cwd, set_session_cwd
from agent.skill_commands import get_skill_commands
from tools.skill_manager_tool import skill_manage
from tools.skills_tool import skill_view, skills_list

_REPO = Path(__file__).resolve().parents[2]


def _skill(root: Path, rel: str, description: str, *, name: str | None = None, body: str = "Do the thing.\n") -> Path:
    skill_dir = root / rel
    skill_dir.mkdir(parents=True, exist_ok=True)
    path = skill_dir / "SKILL.md"
    path.write_text(f"---\nname: {name or Path(rel).name}\ndescription: {description}\n---\n\n{body}", encoding="utf-8")
    return path


def _config(home: Path, skills: dict) -> None:
    (home / "config.yaml").write_text(json.dumps({"skills": skills}), encoding="utf-8")  # JSON is YAML


def _listed() -> dict[str, str]:
    return {s["name"]: s["description"] for s in json.loads(skills_list())["skills"]}


def _view(name: str) -> dict:
    return json.loads(skill_view(name, preprocess=False))


def _index_rows() -> dict[str, str]:
    rows = {}
    for line in build_skills_system_prompt().splitlines():
        if line.strip().startswith("- "):
            name, _, desc = line.strip()[2:].partition(": ")
            rows[name] = desc
    return rows


@pytest.fixture
def home() -> Path:
    return Path(os.environ["HERMES_HOME"])


@pytest.fixture
def tiers(home, tmp_path):
    """A trusted git project, the profile dir, skills.create_dir and one external dir, each holding a
    skill named ``dup`` plus one of its own; the session cwd is the project."""
    project = tmp_path / "repo"
    (project / ".git").mkdir(parents=True)
    roots = {
        "project": project / ".hermes" / "skills", "local": home / "skills",
        "create": tmp_path / "created", "external": tmp_path / "external",
    }
    for tier, root in roots.items():
        _skill(root, "cat/dup", f"Dup from {tier}.")
        _skill(root, f"own-{tier}", f"Only in {tier}.")
    _config(home, {"trusted_project_dirs": [str(project)], "create_dir": str(roots["create"]),
                   "external_dirs": [str(roots["external"])]})
    token = set_session_cwd(str(project))
    yield roots
    reset_session_cwd(token)


def test_lower_tier_wins_on_every_surface(tiers):
    for winner in ("project", "local", "create", "external"):
        listed, rows = _listed(), _index_rows()
        expected = f"Dup from {winner}."
        assert listed["dup"] == expected
        assert rows["dup"] == (f"[project] {expected}" if winner == "project" else expected)
        assert _view("dup")["skill_dir"] == str(tiers[winner] / "cat" / "dup")
        assert get_skill_commands()["/dup"]["skill_dir"] == str(tiers[winner] / "cat" / "dup")
        assert {f"own-{t}" for t in tiers} <= set(listed) & set(rows)
        (tiers[winner] / "cat" / "dup" / "SKILL.md").unlink()  # the next tier takes over
    assert "dup" not in _listed() and "dup" not in _index_rows()


def test_same_tier_collision_is_refused_everywhere(home):
    _skill(home / "skills", "one/twin", "First twin.")
    _skill(home / "skills", "two/twin", "Second twin.")
    refused = _view("twin")
    assert refused["success"] is False
    assert refused["error"].startswith("Ambiguous skill name 'twin': use one of one/twin, two/twin.")
    assert {"one/twin", "two/twin"} <= set(_listed()) and "twin" not in _listed()
    assert {"one/twin", "two/twin"} <= set(_index_rows())
    assert "/twin" not in get_skill_commands()
    assert _view("two/twin")["description"] == "Second twin."
    managed = json.loads(skill_manage(action="patch", name="twin", old_string="Do the thing.", new_string="X."))
    assert managed["success"] is False and "Ambiguous skill name 'twin'" in managed["error"]
    managed = json.loads(skill_manage(action="patch", name="two/twin", old_string="Do the thing.", new_string="X."))
    assert managed["success"] is True
    assert "X." in (home / "skills" / "two" / "twin" / "SKILL.md").read_text()
    assert "X." not in (home / "skills" / "one" / "twin" / "SKILL.md").read_text()


@pytest.mark.parametrize("disabled", [["github", "hermes-agent"], "['github', 'hermes-agent']"],
                         ids=["list", "json-string"])
def test_disabled_skills_agree_across_surfaces(home, disabled):
    for name in ("github", "git", "hermes-agent"):
        _skill(home / "skills", f"tools/{name}", f"The {name} skill.")
    _config(home, {"disabled": disabled})
    listed, rows, commands = _listed(), _index_rows(), get_skill_commands()
    assert "github" not in listed and "github" not in rows and "/github" not in commands
    assert "is disabled" in _view("github")["error"]
    # A name that is a substring of the JSON text is not disabled; the essential skill never is.
    for name in ("git", "hermes-agent"):
        assert name in listed and name in rows and f"/{name}" in commands
        assert _view(name)["success"] is True


def test_skill_manage_edits_the_copy_skill_view_showed(tiers):
    viewed = Path(_view("dup")["skill_dir"]) / "SKILL.md"
    assert viewed == tiers["project"] / "cat" / "dup" / "SKILL.md"
    result = json.loads(skill_manage(action="patch", name="dup", old_string="Do the thing.", new_string="Patched."))
    assert result["success"] is True, result
    assert "Patched." in viewed.read_text()
    for tier in ("local", "create", "external"):
        assert "Patched." not in (tiers[tier] / "cat" / "dup" / "SKILL.md").read_text()


def test_rejected_manifest_is_not_a_skill_anywhere(home):
    broken = home / "skills" / "broken"
    broken.mkdir(parents=True)
    (broken / "SKILL.md").write_text("---\nname: broken\ndescription: a: b: [\n---\nbody\n", encoding="utf-8")
    _skill(home / "skills", "fine", "Fine skill.")
    assert "broken" not in _listed() and "broken" not in _index_rows() and "/broken" not in get_skill_commands()
    assert "fine" in _listed()
    assert "invalid SKILL.md" in _view("broken")["error"]


def test_edits_show_without_a_restart_and_in_a_fresh_process(home):
    path = _skill(home / "skills", "notes", "Old words.")
    assert _index_rows()["notes"] == "Old words."
    path.write_text("---\nname: notes\ndescription: New words.\n---\n\nBody.\n", encoding="utf-8")
    _skill(home / "skills", "added", "Added later.")
    assert _index_rows()["notes"] == "New words." and _index_rows()["added"] == "Added later."
    assert (home / ".skills_prompt_snapshot.json").is_file()
    # A fresh interpreter starts from the rows file: it must see the same index, and a change made
    # after the file was written.
    path.write_text("---\nname: notes\ndescription: Newest words.\n---\n\nBody.\n", encoding="utf-8")
    script = ("from agent.prompt_builder import build_skills_system_prompt as b; import sys; "
              "sys.stdout.write(b())")
    out = subprocess.run([sys.executable, "-c", script], cwd=_REPO, capture_output=True, text=True,
                         env={**os.environ, "HERMES_HOME": str(home)}, check=True).stdout
    assert "- notes: Newest words." in out and "- added: Added later." in out
    assert out == build_skills_system_prompt()


def test_only_skill_file_changes_move_the_change_signature(home, tmp_path):
    """The gateway's skills.changed watcher signs every published scope each poll: artifacts and
    excluded dirs inside a skill must not read as a change, while an edit, an install, a same-size
    mtime-preserving atomic replace and a moved external root must."""
    import os

    from agent.skill_commands import published_scopes_signature
    skill = _skill(home / "skills", "cat/alpha", "Alpha.", body="AAAA\n").parent
    before = published_scopes_signature()
    (skill / "preview.png").write_bytes(b"\x89PNG")
    for excluded in ("__pycache__", ".git", "references"):
        (skill / excluded).mkdir()
        (skill / excluded / "SKILL.md").write_text("---\nname: nope\n---\n", encoding="utf-8")
    assert published_scopes_signature() == before

    md = skill / "SKILL.md"
    stat = md.stat()
    staged = skill / "SKILL.md.tmp"
    staged.write_text(md.read_text(encoding="utf-8").replace("AAAA", "BBBB"), encoding="utf-8")
    os.utime(staged, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    os.replace(staged, md)
    replaced = published_scopes_signature()
    assert replaced != before

    _skill(home / "skills", "cat/beta", "Beta.")
    assert published_scopes_signature() != replaced

    old_ext, new_ext = tmp_path / "ext-old", tmp_path / "ext-new"
    _skill(old_ext, "gamma", "Gamma.")
    _config(home, {"external_dirs": [str(old_ext)]})
    assert get_skill_commands()["/gamma"]["skill_md_path"].startswith(str(old_ext))
    signed = published_scopes_signature()
    os.rename(old_ext, new_ext)
    _config(home, {"external_dirs": [str(new_ext)]})
    assert published_scopes_signature() != signed
    assert get_skill_commands()["/gamma"]["skill_md_path"].startswith(str(new_ext))


def test_an_app_becoming_available_offers_its_skill_without_a_file_change(home, tmp_path, monkeypatch):
    """The offer gates are evaluated on every call, not frozen into the cached command map or index."""
    from hermes_platform import declaration
    monkeypatch.setattr(declaration, "_REGISTRY", {})
    _skill(home / "skills", "needs-app", "Needs an app.", body="Use it.\n")
    md = home / "skills" / "needs-app" / "SKILL.md"
    md.write_text(md.read_text(encoding="utf-8").replace("---\n", "---\nrequires_apps: [demo-app]\n", 1),
                  encoding="utf-8")
    app = tmp_path / "demo-app.exe"
    declaration.register("demo-app", declaration.parse_declaration(
        "demo-app", {sys.platform: {"presence": "executable", "location": str(app)}},
        {"app": True}, where="test-plugin/plugin.yaml"))
    assert "/needs-app" not in get_skill_commands() and "needs-app" not in _index_rows()
    app.write_text("present", encoding="utf-8")
    assert "/needs-app" in get_skill_commands() and "needs-app" in _index_rows()
