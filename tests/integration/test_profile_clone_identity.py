"""A clone must get its settings and credentials from the same profile generations."""

from pathlib import Path

import pytest

from hermes.core.home import Home, ProfileId
from hermes.core.profiles import clone


@pytest.mark.parametrize("changed", ["source", "launch"])
@pytest.mark.parametrize("during_copy", [False, True])
def test_replacing_the_source_directory_aborts_before_publication(
    tmp_path: Path, changed: str, during_copy: bool,
) -> None:
    source = Home.at(tmp_path / "profiles" / "source")
    launch = Home.at(tmp_path / "profiles" / "launch")
    for home in (source, launch):
        home.path.mkdir(parents=True)
        (home.path / "config.yaml").write_text("model: local\n")
    (source.path / "auth.json").write_text("{}")
    (launch.path / ".env").write_text("OPENAI_API_KEY=synthetic-key\n")
    path = source.path if changed == "source" else launch.path

    def replace() -> None:
        path.rename(tmp_path / "original")
        path.mkdir()
        (path / "config.yaml").write_text("model: other\n")
        (path / ".env").write_text("OPENAI_API_KEY=other-account\n")
        (path / "auth.json").write_text('{"providers":{}}')

    def copy_logins(auth: Path, staging: Path) -> None:
        assert during_copy, "the replaced source should have been refused before copying"
        (staging / "auth.json").write_bytes(auth.read_bytes())
        replace()

    prepared = clone.prepare(clone.CloneRequest(source=source, launch=launch, copy_logins=copy_logins, soul="new"))

    def build(staging: Path) -> None:
        clone.build(staging, prepared)

    if not during_copy:
        replace()
    with pytest.raises(clone.CloneRefused) as error:
        source.store.create(ProfileId.parse("result"), build)
    assert error.value.reason is clone.Refusal.SOURCE_CHANGED
    assert not (tmp_path / "profiles" / "result").exists()
    assert (path / ".env").read_text() == "OPENAI_API_KEY=other-account\n"


@pytest.mark.parametrize("action", ["clone", "export", "import"])
def test_private_account_and_runtime_files_never_travel_with_a_profile(tmp_path: Path, action: str) -> None:
    import tarfile

    from hermes.core.profiles import archive

    root = Home.at(tmp_path / "home")
    source = root.store.home(ProfileId.parse("work"))
    private = ("shared/nous_auth.json", "shared/guest_handoff.json", "shared/guest_handoff.json.bak",
               "shared/nous_auth.lock", "shared/guest_handoff.json.lock", "Guest_Handoff.JSON",
               "login-override/nous_auth.json", "gateway.lock", "gateway/loopback.json",
               "rpc/endpoint.json", "rpc/busy/test")
    public = ("config.yaml", "shared/readme.txt", "login-override/note.txt", "workspace/rpc/endpoint.json")
    for name in (*private, *public):
        path = source.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"token":"anon_synthetic"}' if name in private else "model: local\n")

    def entries(home: Home) -> set[str]:
        return {path.relative_to(home.path).as_posix() for path in home.path.rglob("*") if path.is_file()}

    bundle = tmp_path / "work.tgz"
    if action == "clone":
        request = clone.CloneRequest(source=source, launch=source, mode=clone.CloneMode.CLONE_ALL,
                                     keep_channels=True, soul="new")
        prepared = clone.prepare(request)
        def build(staging: Path) -> None:
            clone.build(staging, prepared)
        carried = entries(root.store.create(ProfileId.parse("copy"), build))
    elif action == "export":
        archive.export_profile(root.store, source.profile, str(bundle))
        with tarfile.open(bundle) as result:
            carried = {entry.name.removeprefix("work/") for entry in result if entry.isfile()}
    else:
        with tarfile.open(bundle, mode="w:gz") as supplied:
            supplied.add(source.path, arcname="work")
        carried = entries(archive.import_profile(root, bundle, {}, name="copy"))
    assert entries(source) == set(private) | set(public)
    assert set(public) <= carried
    assert not (set(private) & carried)
