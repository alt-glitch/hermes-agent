"""google is one of the catalog's default plugins (`main`'s catalog entry: `default: ">=1.0.0"`, official): a new
home gets it at its first start, loaded from this build's port, as every home `main` set up got its google plugin."""

from pathlib import Path

from tests.e2e.test_plugins_defaults import CONNECTOR, LEFT_OUT, data, home_at, listed, start


def test_a_new_home_gets_google_at_its_first_start(tmp_path: Path) -> None:
    home = home_at(tmp_path)
    start(home, tmp_path)
    assert listed(home)["google"] == "enabled"
    assert not (home / "plugins" / "google").exists()
    assert data(home)["_default_plugins_enabled"] == sorted(["google", CONNECTOR])


def test_every_default_the_shipped_catalog_names_is_a_shipped_port_or_left_out() -> None:
    """The pass enables ports and fetches nothing: a catalog default with neither a port nor a left-out row would be
    silently missing from every new home, so the shipped catalog may not have one."""
    from hermes.plugins import scope
    from hermes.plugins.installation import catalog, defaults
    from hermes.plugins.runtime import discover

    named = [entry.name for entry in catalog.entries() if entry.default and entry.tier in defaults.TIERS]
    assert CONNECTOR in named and set(LEFT_OUT) <= set(named)
    assert [name for name in named if discover.port_of(name) is None and scope.left_out(name) is None] == []
    assert set(defaults.shipped_defaults()) == {name for name in named if discover.port_of(name) is not None}
