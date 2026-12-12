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


@pytest.mark.parametrize("whole", [False, True])
def test_clone_keeps_plugin_revision_and_provenance_without_resurrecting_staging(tmp_path: Path, whole: bool) -> None:
    from contextlib import closing

    from tests.integration.test_rpc_settings import Client

    source = tmp_path / "profiles/source"
    plugins = source / "plugins"
    (plugins / "local").mkdir(parents=True)
    (source / "config.yaml").write_text("plugins:\n  enabled: [local]\n")
    metadata = '{"local":{"revision":"abc","pinned":true}}'
    (plugins / ".install-metadata.json").write_text(metadata)
    (plugins / "local/plugin.yaml").write_text("name: local\n")
    (plugins / "local/__init__.py").write_text("raise RuntimeError('never run during clone')\n")
    for name in (".remove-old", ".install-staging", ".update-old", "local/__pycache__"):
        (plugins / name).mkdir()
        (plugins / name / "tree").write_text("ignored")
    if whole:
        home = Home.at(source)
        request = clone.CloneRequest(source=home, launch=home, mode=clone.CloneMode.CLONE_ALL, soul="new")
        prepared = clone.prepare(request)

        def build(staging: Path) -> None:
            clone.build(staging, prepared)

        home.store.create(ProfileId.parse("copied"), build)
    else:
        with closing(Client(tmp_path)) as client:
            client.ok("profiles.create", {"name": "copied", "clone_from": "source", "share_auth": True})
    copied = source.parent / "copied"
    assert not (source / "plugins.lock").exists()
    assert not (copied / "plugins.lock").exists()
    assert "local" in (copied / "config.yaml").read_text()
    assert (copied / "plugins/.install-metadata.json").read_text() == metadata
    assert {p.relative_to(copied / "plugins").as_posix() for p in (copied / "plugins").rglob("*")} == {
        ".install-metadata.json", "local", "local/plugin.yaml", "local/__init__.py"}


@pytest.mark.parametrize("obstacle", ["link", "lock-link", "directory", "first-install", "busy"])
def test_clone_aborts_instead_of_copying_another_plugin_root_or_an_active_install(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, obstacle: str) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from hermes.core.fs import FileLock

    root = tmp_path / "h"
    root.mkdir()
    (root / "config.yaml").write_text("model: demo\n")
    home = Home.at(root)
    plugins, lock = root / "plugins", root / "plugins.lock"
    marker = tmp_path / "private"
    marker.write_text("keep me")
    if obstacle == "link":
        plugins.symlink_to(tmp_path, target_is_directory=True)
    else:
        plugins.mkdir()
    if obstacle == "lock-link":
        lock.symlink_to(marker)
    if obstacle == "directory":
        lock.mkdir()
    if obstacle == "first-install":
        copy = clone._copy_identity

        def install(source: Path, staging: Path, *, sync_imports: bool) -> None:
            copy(source, staging, sync_imports=sync_imports)
            with FileLock.beside(plugins):
                (plugins / "new").mkdir()

        monkeypatch.setattr(clone, "_copy_identity", install)
    request = clone.CloneRequest(source=home, launch=home, soul="new")
    prepared = clone.prepare(request)
    target = ProfileId.parse("copied")

    def build(staging: Path) -> None:
        clone.build(staging, prepared)

    def create() -> None:
        home.store.create(target, build)

    with pytest.raises(clone.CloneRefused) as error:
        if obstacle == "busy":
            with ThreadPoolExecutor(max_workers=1) as pool, FileLock.beside(plugins):
                pool.submit(create).result(timeout=3)
        else:
            create()
    expected = clone.Refusal.SOURCE_CHANGED if obstacle in ("first-install", "busy") else clone.Refusal.PLUGIN_PATH
    assert error.value.reason is expected
    assert not home.store.home(target).path.exists()
    assert marker.read_text() == "keep me"


@pytest.mark.parametrize("changed", ["source", "launch"])
def test_backend_handoff_during_copy_aborts_before_publication(tmp_path: Path, changed: str) -> None:
    from tests.integration.test_profile_ownership import _mark

    source = Home.at(tmp_path / "profiles" / "source")
    launch = Home.at(tmp_path / "profiles" / "launch")
    for home in (source, launch):
        home.path.mkdir(parents=True)
        (home.path / "config.yaml").write_text("model: local\n")
    (source.path / "auth.json").write_text("{}")
    (launch.path / ".env").write_text("OPENAI_API_KEY=fixture\n")

    def transfer(auth: Path, staging: Path) -> None:
        _mark(tmp_path, changed)

    prepared = clone.prepare(clone.CloneRequest(source=source, launch=launch, copy_logins=transfer, soul="new"))

    def build(staging: Path) -> None:
        clone.build(staging, prepared)

    with pytest.raises(clone.CloneRefused) as error:
        source.store.create(ProfileId.parse("copied"), build)
    assert error.value.reason is clone.Refusal.SOURCE_CHANGED
    assert not (tmp_path / "profiles/copied").exists()


def test_host_ownership_registry_does_not_follow_a_whole_home_copy(tmp_path: Path) -> None:
    from tests.integration.test_profile_ownership import _mark

    home = Home.at(tmp_path)
    (tmp_path / "config.yaml").write_text("model: local\n")
    original = _mark(tmp_path, "other")
    request = clone.CloneRequest(source=home, launch=home, mode=clone.CloneMode.CLONE_ALL, soul="new")
    prepared = clone.prepare(request)

    def build(staging: Path) -> None:
        clone.build(staging, prepared)

    home.store.create(ProfileId.parse("copied"), build)
    assert original.is_file()
    assert not (tmp_path / "profiles/copied/profiles_run_elsewhere").exists()


def test_rpc_never_mirrors_a_remote_launchers_keys(tmp_path: Path) -> None:
    from contextlib import closing

    from tests.integration.test_profile_ownership import _mark
    from tests.integration.test_rpc_settings import Client

    (tmp_path / "config.yaml").write_text("model: local\n")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=private-launch\n")
    with closing(Client(tmp_path)) as client:
        _mark(tmp_path, "default")
        client.ok("profiles.create", {"name": "local", "share_auth": True})
    assert b"private-launch" not in (tmp_path / "profiles/local/.env").read_bytes()


def test_marked_clone_source_cannot_supply_bot_detection_or_model_lookups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.integration.test_profile_ownership import _mark

    from hermes.core.config.env import EnvFile
    from hermes.model.profile_seed import build_clone

    launch = Home.at(tmp_path)
    source = Home.at(tmp_path / "profiles" / "source")
    source.path.mkdir(parents=True)
    (source.path / "config.yaml").write_text("{}\n")
    (launch.path / "config.yaml").write_text("model: {provider: openai, default: synthetic}\n")
    (source.path / ".env").write_text("OPENAI_API_KEY=private-source\n")
    _mark(tmp_path, "source")
    resolve = EnvFile.resolve

    def observe(self: EnvFile, environ: dict[str, str]) -> dict[str, str]:
        assert "private-source" not in self.text
        return resolve(self, environ)

    monkeypatch.setattr(EnvFile, "resolve", observe)
    prepared = clone.prepare(clone.CloneRequest(source=source, launch=launch, soul="new"))

    def build(staging: Path) -> None:
        build_clone(staging, prepared, {})

    source.store.create(ProfileId.parse("copied"), build)
    assert (tmp_path / "profiles/copied/.env").read_text() == "OPENAI_API_KEY=private-source\n"


@pytest.mark.parametrize("content", [b"model: [", b"\x80", b"- invalid\n"])
def test_malformed_source_configuration_cannot_be_mistaken_for_an_empty_mapping(
    tmp_path: Path, content: bytes,
) -> None:
    home = Home.at(tmp_path)
    (home.path / "config.yaml").write_bytes(content)
    with pytest.raises(clone.CloneRefused) as error:
        clone.prepare(clone.CloneRequest(source=home, launch=home, soul="new"))
    assert error.value.reason is clone.Refusal.UNREADABLE_CONFIG
