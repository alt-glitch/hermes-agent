"""Reopening a saved custom chat cannot move its conversation to a different endpoint."""

import sqlite3
from pathlib import Path

import pytest
from tests.integration.test_agent_session import provider

from hermes.agent import Session, SessionOptions
from hermes.model import RouteError
from hermes.store.catalog import Catalog
from hermes.store.sessions import open_state


@pytest.mark.parametrize("change", ["removed", "changed", "legacy"])
def test_saved_custom_endpoint_requires_reselection_if_its_destination_changes(tmp_path: Path, change: str) -> None:
    with provider(tmp_path, [{"text": "one"}]) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path / "work", session_id="previous") as session:
            session.run_turn("private history")
        with sqlite3.connect(home.path / "state.db") as db:
            if change != "legacy":
                db.execute("UPDATE sessions SET billing_provider='custom:lab' WHERE id='previous'")
        config = home.path / "config.yaml"
        config.write_text(config.read_text().replace("/v1", "/other/v1") +
                          ("providers:\n  lab:\n    base_url: http://127.0.0.1:1/v1\n" if change == "changed" else ""))
        before = log.read_bytes()
        with pytest.raises(RouteError), Session.resume(home, "previous", environ=environ):
            pytest.fail("A different destination received the existing conversation")
        assert log.read_bytes() == before
        # Explicitly reselecting a model is a fresh decision. The new URL becomes the next pin.
        store = open_state(home.path)
        try:
            Catalog(store).update("previous", model="new-model", provider="custom")
        finally:
            store.close()
        with Session.resume(home, "previous", environ=environ) as selected:
            assert selected.route.endpoint.url.endswith("/other/v1")
        config.write_text(config.read_text().replace("/other/v1", "/third/v1"))
        with pytest.raises(RouteError), Session.resume(home, "previous", environ=environ):
            pytest.fail("The explicit choice did not bind its new destination")


def test_a_named_choice_replaces_an_automatic_endpoint_and_credentials(tmp_path: Path) -> None:
    with provider(tmp_path, []) as (home, environ, _):
        config = home.path / "config.yaml"
        config.write_text(config.read_text().replace("provider: custom", "provider: auto") +
                          "  api_key: previous\n  default_headers: {X-Private: previous}\n"
                          "providers:\n  lab:\n    base_url: http://127.0.0.1:1/v1\n    api_key: chosen\n")
        with Session.open(home, environ=environ, cwd=tmp_path / "work",
                          options=SessionOptions(provider="custom:lab")) as session:
            assert session.route.endpoint.url == "http://127.0.0.1:1/v1"
            assert session.route.api_key.reveal() == "chosen"
            assert "X-Private" not in dict(session.route.headers)
