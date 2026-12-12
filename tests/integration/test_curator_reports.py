"""Completed curator reports belong to one pass and the profile that requested it."""

import json
from pathlib import Path

import pytest
from tests.integration.test_curator_ownership import _library
from tests.integration.test_plugins_curator import PLUGIN
from tests.integration.test_profile_ownership import _mark

from hermes.core import fs
from hermes.core.home import Home
from hermes.services import maintenance

OBSERVE = '''
import json
from pathlib import Path

def finished(event, plugin):
    root = Path(event.run_dir)
    data = json.loads(Path(event.run_json_path).read_bytes())
    status = root.parents[2] / "skills/.curator_state"
    receipt = {
        "profile": plugin.profile,
        "files": [event.run_json_path, event.report_md_path],
        "preview": event.dry_run,
        "state": json.loads(status.read_bytes()) if status.is_file() else None,
        "title": Path(event.report_md_path).read_text().splitlines()[0],
        "summary": data["llm_summary"],
    }
    with (plugin.root / "received").open("a") as stream:
        print(json.dumps(receipt), file=stream)
'''


def _install(home: Home, *, enabled: bool = True) -> Path:
    home.path.mkdir(parents=True, exist_ok=True)
    folder = home.path / "plugins/observer"
    folder.mkdir(parents=True)
    if enabled:
        (home.path / "config.yaml").write_text("plugins:\n  enabled: [observer]\n")
    (folder / "plugin.toml").write_text(PLUGIN.format(api="1.3", event="curator.end"))
    (folder / "observe.py").write_text(OBSERVE)
    return folder / "received"


@pytest.mark.parametrize("preview", [True, False])
def test_prune_only_notifies_the_selected_profile_after_both_reports(tmp_path: Path, preview: bool) -> None:
    root = _install(Home.at(tmp_path))
    home = Home.at(tmp_path / "profiles/work")
    observed = _install(home)
    local = _library(home.path)
    before = (local / ".usage.json").read_bytes()
    assert "1 archived" in maintenance.review(home, {}, preview=preview)
    assert not root.exists()
    event = json.loads(observed.read_text())
    assert event["profile"] == "work" and event["preview"] == preview
    assert event["summary"] == "skipped (consolidation off)"
    folder, = (home.path / "logs/curator").iterdir()
    assert event["files"] == [str(folder / "run.json"), str(folder / "REPORT.md")]
    record = json.loads((folder / "run.json").read_bytes())
    assert not record["model"] and record["tool_calls"] == []
    assert record["auto_transitions"]["archived"] == int(not preview)
    assert record["auto_transitions"]["marked_stale"] == 0
    assert not (home.path / "state.db").exists()
    if preview:
        assert event["title"] == "# Curator preview" and event["state"] is None
        assert not (local / ".curator_state").exists() and not (local / ".archive").exists()
        assert (local / ".usage.json").read_bytes() == before and (local / "tea/SKILL.md").is_file()
    else:
        assert event["title"] == "# Curator review" and event["state"]["run_count"] == 1
        assert event["state"]["last_report_path"] == str(folder)
        assert "consolidation off" in event["state"]["last_run_summary"]
        assert (local / ".archive/tea/SKILL.md").is_file()


def test_model_preview_without_candidates_reports_once_without_pushing_the_next_run(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    observed = _install(home)
    assert "no candidates" in maintenance.review(home, {}, consolidate=True, preview=True)
    event = json.loads(observed.read_text())
    assert event["preview"] and event["state"]["last_report_path"]
    assert "last_run_at" not in event["state"] and "run_count" not in event["state"]
    assert not (tmp_path / "state.db").exists()


@pytest.mark.parametrize("fail", ["run.json", "REPORT.md"])
def test_failed_report_never_reannounces_an_earlier_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail: str,
) -> None:
    home = Home.at(tmp_path)
    observed = _install(home)
    maintenance.review(home, {})
    first = observed.read_bytes()
    old = json.loads(first)["state"]["last_report_path"]
    write = fs.atomic_write

    def publish(path, *args, **kwargs):
        if path.name == fail:
            raise OSError("report partition full")
        return write(path, *args, **kwargs)

    monkeypatch.setattr(fs, "atomic_write", publish)
    assert "report unavailable" in maintenance.review(home, {})
    assert observed.read_bytes() == first
    state = json.loads((home.path / "skills/.curator_state").read_bytes())
    assert state["run_count"] == 2 and state["last_report_path"] == old


@pytest.mark.parametrize("disabled", [True, False])
def test_only_enabled_observers_are_loaded_and_callback_failure_does_not_fail_the_pass(
    tmp_path: Path, disabled: bool, caplog: pytest.LogCaptureFixture,
) -> None:
    home = Home.at(tmp_path)
    observed = _install(home, enabled=not disabled)
    code = OBSERVE + '    raise RuntimeError("private callback details")\n'
    observed.with_name("observe.py").write_text(code)
    assert "checked" in maintenance.review(home, {})
    assert observed.exists() != disabled
    assert "private callback details" not in caplog.text
    assert len(list((home.path / "logs/curator").glob("*/REPORT.md"))) == 1


def test_a_profile_handoff_before_notification_blocks_plugin_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = Home.at(tmp_path)
    observed = _install(home)
    write = fs.atomic_write

    def publish(path, *args, **kwargs):
        result = write(path, *args, **kwargs)
        if path.name == "REPORT.md":
            _mark(tmp_path, "default")
        return result

    monkeypatch.setattr(fs, "atomic_write", publish)
    with pytest.raises(ValueError, match="runs elsewhere"):
        maintenance.review(home, {})
    assert not observed.exists()


def test_a_plain_preview_retains_the_prior_status_and_activity_bytes(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    observed = _install(home)
    local = _library(home.path)
    status = local / ".curator_state"
    status.write_bytes(b'{"last_run_summary":"operator note", "run_count":4, "paused":true}\n')
    files = {p: p.read_bytes() for p in local.rglob("*") if p.is_file()}
    maintenance.review(home, {}, preview=True)
    assert files == {p: p.read_bytes() for p in local.rglob("*") if p.is_file()}
    assert json.loads(observed.read_text())["state"] == json.loads(status.read_bytes())


def test_replacing_a_report_before_notification_skips_the_observer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = Home.at(tmp_path)
    observed = _install(home)
    write = fs.atomic_write

    def replace(path, *args, **kwargs):
        result = write(path, *args, **kwargs)
        if path.name == ".curator_state":
            state = json.loads(path.read_bytes())
            if "last_report_path" in state:
                report = Path(state["last_report_path"]) / "REPORT.md"
                report.rename(report.with_name("retained"))
                report.write_text("Replacement")
        return result

    monkeypatch.setattr(fs, "atomic_write", replace)
    maintenance.review(home, {})
    assert not observed.exists()


def test_disabling_an_observer_during_its_first_callback_prevents_later_activation(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    observed = _install(home)
    manifest = observed.with_name("plugin.toml")
    declaration = manifest.read_text()
    manifest.write_text(declaration + '\n[[hook]]\nevent = "curator.end"\nhandler = "observe:again"\n')
    observed.with_name("observe.py").write_text(OBSERVE + '''
    (plugin.root.parents[1] / "config.yaml").write_text("plugins: {disabled: [observer]}")
def again(event, plugin):
    (plugin.root / "unexpected").touch()
''')
    maintenance.review(home, {})
    assert observed.exists() and not observed.with_name("unexpected").exists()


@pytest.mark.parametrize("replacement", ["link", "file"])
def test_replacing_the_last_report_during_publication_cannot_claim_the_notification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replacement: str,
) -> None:
    home = Home.at(tmp_path)
    observed = _install(home)
    other = home.path / "other"
    other.write_text("Unrelated")
    write = fs.atomic_write

    def redirect(path, *args, **kwargs):
        result = write(path, *args, **kwargs)
        if path.name == "REPORT.md":
            path.rename(path.with_name("retained"))
            if replacement == "link":
                try:
                    path.symlink_to(other)
                except OSError as error:
                    pytest.skip(f"this host cannot create a file link: {error}")
            else:
                path.write_bytes(other.read_bytes())
        return result

    monkeypatch.setattr(fs, "atomic_write", redirect)
    assert "report unavailable" in maintenance.review(home, {})
    assert not observed.exists() and other.read_text() == "Unrelated"
