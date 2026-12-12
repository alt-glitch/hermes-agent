"""Operator descriptions, generated routing hints, and updates while the model runs."""

import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from tests.differential import routed_provider
from tests.integration.test_rpc_settings import Client

from hermes.core.home import Home
from hermes.tools.knowledge import profiles

HERMES = Path(sys.executable).with_name("hermes")


def test_handwritten_legacy_descriptions_do_not_need_an_auto_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = Home.at(tmp_path)
    path = tmp_path / "profile.yaml"
    before = "description: My own words\n"
    path.write_text(before)
    monkeypatch.setattr(profiles, "ask", lambda *_args, **_kwargs: '{"description":"Generated"}')
    assert profiles.missing(home) == []
    with pytest.raises(ValueError, match="user-authored"):
        profiles.describe(home, home, {}, overwrite=False)
    assert path.read_text() == before
    assert profiles.describe(home, home, {}, overwrite=True) == "Generated"
    assert profiles.missing(home) == [home]


@pytest.mark.parametrize("reply", ['{"description":"trunca', '```JSON\n{"descr', '{"missing":"value"}'])
def test_truncated_or_unusable_json_leaves_profile_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: str,
) -> None:
    home = Home.at(tmp_path)
    path = tmp_path / "profile.yaml"
    before = "# Operator profile\ndescription: First draft\ndescription_auto: true\n"
    path.write_text(before)
    monkeypatch.setattr(profiles, "ask", lambda *_args, **_kwargs: reply)
    with pytest.raises(ValueError, match="LLM"):
        profiles.describe(home, home, {}, overwrite=True)
    assert path.read_text() == before


def test_concurrent_manual_change_wins_over_model_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = Home.at(tmp_path)
    path = tmp_path / "profile.yaml"

    def generate(*_args: object, **_kwargs: object) -> str:
        path.write_text("description: Written during inference\n")
        return "Generated prose"

    monkeypatch.setattr(profiles, "ask", generate)
    with pytest.raises(ValueError, match="profile changed"):
        profiles.describe(home, home, {}, overwrite=True)
    assert path.read_text() == "description: Written during inference\n"


def test_profile_description_uses_only_skill_names_and_model_on_the_active_route(tmp_path: Path) -> None:
    home = tmp_path / "home"
    target = home / "profiles" / "writer"
    skill = target / "skills" / "writing" / "outlines"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("Private skill body")
    (target / "config.yaml").write_text("model:\n  provider: custom\n  default: writer-model\n")
    (target / "profile.yaml").write_text("# Keep this\ndisplay_name: Writer\n")
    (home / "profile.yaml").write_text("description: Leave this alone\n")
    log = tmp_path / "describe.jsonl"
    server = routed_provider.serve({}, log, aux_text='{"description":"Produces outlines."}')
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            "auxiliary:\n  profile_describer:\n    model: profile-helper\n"
        )
        cli = subprocess.run(
            [str(HERMES), "profile", "describe", "--all", "--auto"],
            env={"HOME": str(tmp_path), "HERMES_HOME": str(home)}, capture_output=True, text=True, timeout=30,
        )
        assert cli.returncode == 0, cli.stderr
        assert cli.stdout.strip() == "Described 'writer': Produces outlines."
        with closing(Client(home)) as client:
            result = client.ok("profiles.describe", {"name": "writer"})
            assert result["display_name"] == "Writer" and result["description"] == "Produces outlines."
        assert (home / "profile.yaml").read_text() == "description: Leave this alone\n"
        stored = (target / "profile.yaml").read_text()
        assert "# Keep this" in stored and "description_auto: true" in stored
        calls = [json.loads(line)["body"] for line in log.read_text().splitlines()]
        assert len(calls) == 2
        for call in calls:
            assert call["model"] == "profile-helper"
            prompt = json.dumps(call["messages"])
            assert "writing/outlines" in prompt and "writer-model" in prompt
            assert "Private skill body" not in prompt
    finally:
        server.shutdown()
        server.server_close()


def test_archive_rejects_interrupted_import_and_preserves_local_selection(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    archive = tmp_path / "work.tgz"
    with closing(Client(home)) as client:
        fields = {"title": "Hand off", "body": "Keep files", "priority": 2, "assignee": "default", "model": None,
                  "effort": "inherit"}
        card = client.ok("kanban.create", {"board": "default", "request": "a", "fields": fields,
                                           "workspace": "scratch"})
        target = {"board": "default", "task": card["id"]}
        client.ok("kanban.attach", {**target, "filename": "test.txt", "content": "SGk="})
        export = {"board": "default", "destination": str(archive)}
        assert client.ok("kanban.export_board", export) == {"destination": str(archive)}
        bad = {**export, "destination": str(home / "kanban.db")}
        assert client.fails("kanban.export_board", bad) == "invalid_params"
        pack = archive.read_bytes()
        archive.write_bytes(pack[:len(pack) // 2])
        assert client.fails("kanban.import_board", {"archive": str(archive)}) == "invalid_params"
        assert len(client.ok("kanban.boards")["boards"]) == 1
        archive.write_bytes(pack)
        result = client.ok("kanban.import_board", {"archive": str(archive)})
        assert result["board"] == "default-2" and result["requested_board"] == "default"
        assert client.ok("kanban.boards")["current"] == "default"
        for board in ("default-2", "default"):
            ref = {**target, "board": board}
            item = client.ok("kanban.detail", ref)["attachments"][0]
            assert client.ok("kanban.download", {**ref, "id": item["id"]})["content"] == "SGk="
