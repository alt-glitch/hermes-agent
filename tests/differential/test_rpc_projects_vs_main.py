"""Portal's two creation paths leave the same defaults in an interchangeable projects.db."""

from contextlib import closing
from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline
from tests.integration.test_rpc_settings import Client

BASELINE = """
import json, sys
from pathlib import Path
from hermes_cli import projects_db as projects
home = Path(json.load(sys.stdin))
db = projects.connect(home / "projects.db")
seen = [p.to_dict() for p in projects.list_projects(db)]
active = projects.get_active_id(db)
db.close()
db = projects.connect(home / "main.db")
for name, folders in (("  Launch prep  ", []), ("Résumé 2", [str(home / "work")])):
    projects.create_project(db, name=name, folders=folders, primary_path=folders[0] if folders else None)
print(json.dumps([seen, active, [p.to_dict() for p in projects.list_projects(db)], projects.get_active_id(db)]))
db.close()
"""

EDITS = """
import json, sys
from pathlib import Path
from hermes_cli import projects_db as projects
home = Path(json.load(sys.stdin))
db = projects.connect(home / "projects.db")
seen = [p.to_dict() for p in projects.list_projects(db)]
active = projects.get_active_id(db)
db.close()
db = projects.connect(home / "main.db")
pid = projects.create_project(db, name="Draft")
projects.set_active(db, pid)
projects.add_folder(db, pid, str(home / "one"))
projects.add_folder(db, pid, str(home / "two"), label="Other")
projects.update_project(db, pid, name="  Launch  ", icon="book", color="#789abc")
projects.update_project(db, pid, icon="")
print(json.dumps([seen, active, projects.get_project(db, pid).to_dict(), projects.get_active_id(db)]))
db.close()
"""


@requires_baseline
def test_project_edits_keep_slug_and_first_folder_and_match_main(tmp_path: Path) -> None:
    first, second = tmp_path / "one", tmp_path / "two"
    first.mkdir()
    second.mkdir()
    with closing(Client(tmp_path)) as client:
        pid = client.ok("projects.create", {"name": "Draft"})["id"]
        ref = {"id": pid}
        client.ok("projects.set_active", ref)
        client.ok("projects.add_folder", {**ref, "path": str(first)})
        client.ok("projects.add_folder", {**ref, "path": str(second), "label": "Other"})
        update = {"name": "  Launch  ", "icon": "book", "color": "#789abc"}
        client.ok("projects.update", {**ref, **update})
        project = client.ok("projects.update", {**ref, "icon": ""})
        assert client.ok("projects.list") == {"active_id": pid, "projects": [project]}
    seen, active, expected, old_active = run_baseline(EDITS, str(tmp_path))
    assert seen == [project] and active == pid
    assert expected["id"] == old_active
    for row in (project, expected):
        assert row.pop("id").startswith("p_") and row.pop("created_at") > 0
        for folder in row["folders"]:
            assert folder.pop("added_at") > 0
    assert project == expected


@requires_baseline
def test_named_projects_match_main_folder_optional_defaults_and_open_in_main(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    with closing(Client(tmp_path)) as client:
        projects = [client.ok("projects.create", {"name": "  Launch prep  "}),
                    client.ok("projects.create", {"name": "Résumé 2", "folder": str(work)})]
        assert client.ok("projects.list")["projects"] == projects
    seen, active, original, old_active = run_baseline(BASELINE, str(tmp_path))
    assert active == old_active is None
    assert seen == projects
    for project, expected in zip(projects, original, strict=True):
        for item in (project, expected):
            assert item.pop("id").startswith("p_") and item.pop("created_at") > 0
            for folder in item["folders"]:
                assert folder.pop("added_at") > 0
        assert project == expected
