"""The CLI and the desktop work against the same Hub files and skill catalog."""

import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.tools.knowledge.skills import hub_sources

NAME = "river-walk"
IDENT = "official/travel/notes/river-walk"
CONTENT = "---\nname: river-walk\ndescription: Write down your walk\n---\nRecord the weather.\n"


def source(home: Path) -> Path:
    optional = home / "optional"
    path = optional / IDENT.removeprefix("official/")
    (path / "scripts").mkdir(parents=True)
    (path / "SKILL.md").write_text(CONTENT)
    (path / "scripts" / "note.py").write_text("print('sunny')\n")
    (path / ".hidden").write_text("private")
    (home / ".env").write_text(f"HERMES_OPTIONAL_SKILLS={optional}\n")
    return path


def cli(home: Path, *args: str, reply: str = "") -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "HERMES_HOME": str(home), "HERMES_OPTIONAL_SKILLS": str(home / "optional"),
           "HERMES_BUNDLED_SKILLS": str(home / "none"), "COLUMNS": "110", "NO_COLOR": "1"}
    return subprocess.run([str(Path(sys.executable).with_name("hermes")), "skills", *args], text=True, input=reply,
                          capture_output=True, check=False, env=env, cwd=home, timeout=30)


def test_review_all_files_stale_reject_then_install_list_and_keep_a_backup(tmp_path: Path) -> None:
    folder = source(tmp_path)
    local = tmp_path / "skills"
    target = local / IDENT.removeprefix("official/")
    client = Client(tmp_path)
    try:
        client.ok("session.follow", {"session": None})
        row, = client.ok("skills.catalog")["skills"]
        assert row["identifier"] == IDENT and row["name"] == NAME and not row["installed"]
        item = {"identifier": IDENT}
        review = client.ok("skills.preview", item)
        assert review["content"] == CONTENT
        assert review["files"] == ["SKILL.md", "scripts/note.py"]
        assert not target.exists()
        (folder / "scripts" / "note.py").write_text("print('rain')\n")
        assert client.fails("skills.install", {**item, "revision": review["revision"]}) == "conflict"
        assert not target.exists()
        args = {**item, "revision": client.ok("skills.preview", item)["revision"]}
        assert client.ok("skills.install", args)["ok"]
        assert client.events[-1] == {"kind": "config.changed", "keys": ["skills"]}
        assert client.fails("skills.install", args) == "conflict"
        assert client.ok("skills.catalog")["skills"][0]["installed"]
        assert (target / "scripts" / "note.py").read_text() == "print('rain')\n"
        assert not (target / ".hidden").exists()
        assert "up_to_date" in cli(tmp_path, "check").stdout
        skills = client.ok("skills.list")["skills"]
        skill = next(item for item in skills if item["name"] == NAME)
        assert skill["source"] == "hub" and skill["command"]
        request = {"name": NAME}
        doc = client.ok("skills.view", request)
        modified = CONTENT + "Check the wind.\n"
        (target / "SKILL.md").write_text(modified)
        assert client.fails("skills.uninstall", {**request, "revision": doc["revision"]}) == "conflict"
        updated = client.ok("skills.view", request)
        assert client.ok("skills.uninstall", {**request, "revision": updated["revision"]})["ok"]
        assert not target.exists()
        assert next((local / ".hub/removed").rglob("SKILL.md")).read_text() == modified
        assert not client.ok("skills.catalog")["skills"][0]["installed"]
        assert client.fails("skills.view", request) == "not_found"
    finally:
        client.close()


def test_cli_preserves_nested_category_and_makes_review_and_consent_meaningful(tmp_path: Path) -> None:
    source(tmp_path)
    assert json.loads(cli(tmp_path, "search", "walk", "--json").stdout)[0]["identifier"] == IDENT
    assert "river-walk" in cli(tmp_path, "browse").stdout
    assert "Record the weather." in cli(tmp_path, "inspect", NAME).stdout
    assert cli(tmp_path, "install", NAME, reply="n\n").returncode != 0
    target = tmp_path / "skills" / "personal" / NAME
    assert cli(tmp_path, "install", NAME, "--category", "personal", "-y").returncode == 0
    assert (target / "SKILL.md").read_text() == CONTENT
    assert "up_to_date" in cli(tmp_path, "check").stdout
    assert cli(tmp_path, "uninstall", NAME, reply="n\n").returncode != 0 and target.exists()
    assert cli(tmp_path, "uninstall", NAME, "-y").returncode == 0 and not target.exists()
    assert "INSTALL river-walk official:builtin" in (tmp_path / "skills/.hub/audit.log").read_text()


def test_no_overwriting_categories_redirects_or_corrupt_lock(tmp_path: Path) -> None:
    source(tmp_path)
    local = tmp_path / "skills"
    bucket = local / "personal" / NAME
    bucket.mkdir(parents=True)
    (bucket / "notes").write_text("mine")
    base = ("install", NAME, "-y", "--category")
    for path in ("personal", "../escape", ".hub"):
        assert cli(tmp_path, *base, path).returncode != 0
    assert (bucket / "notes").read_text() == "mine"
    (local / "redirect").symlink_to(tmp_path, target_is_directory=True)
    assert cli(tmp_path, *base, "redirect").returncode != 0 and not (tmp_path / NAME).exists()
    lock = local / ".hub/lock.json"
    lock.write_text('{"installed": {')
    assert cli(tmp_path, *base, "travel").returncode != 0 and not (local / "travel").exists()
    assert lock.read_text() == '{"installed": {'


def test_upstream_archive_accepts_only_regular_files_inside_one_skill() -> None:
    def archive(name: str) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as package:
            package.writestr("project-head/.hermes/skills/notes/SKILL.md", CONTENT)
            package.writestr("project-head/other/SKILL.md", "unrelated")
            package.writestr(f"project-head/.hermes/skills/notes/{name}", "script")
        return buffer.getvalue()

    selected = hub_sources.from_archive(archive("scripts/record.py"), ".hermes/skills/notes")
    assert set(selected) == {"SKILL.md", "scripts/record.py"}
    with pytest.raises(ValueError):
        hub_sources.from_archive(archive("../bad"), ".hermes/skills/notes")
