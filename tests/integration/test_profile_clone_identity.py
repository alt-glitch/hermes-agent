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
