"""Vault metadata, writes and failures through a running gateway with synthetic inputs."""

import json
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.tools.browser.vault.store import VaultStore


def test_vault_partial_edit_and_remove_never_echo_the_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    client = Client(tmp_path)
    password = "synthetic-password"
    seed = "JBSWY3DPEHPK3PXP"
    try:
        assert client.ok("vault.list") == {"items": []}
        draft = {"category": "login", "origin": "https://APP.example:443/login", "label": "Lab",
                 "secret": {"identifier_type": "username", "identifier": "test", "password": password,
                            "otp_secret": seed}}
        item = client.ok("vault.add", draft)
        assert item["origin"] == "https://app.example" and item["has_otp"]
        assert password not in json.dumps(item) and seed not in json.dumps(item)
        handle = {"id": item["id"]}
        edited = client.ok("vault.update", {**handle, "label": "Revised", "secret": {"otp_secret": ""}})
        assert edited == {**item, "label": "Revised", "has_otp": False}
        failed = client.call("vault.update", {**handle, "secret": {"otp_secret": "private!invalid!otp"}})
        assert "error" in failed and "private" not in json.dumps(failed)
        assert client.ok("vault.list") == {"items": [edited]}
        store = VaultStore(tmp_path)
        assert store.snapshot()[item["id"]][1] == {"password": password}
        assert password.encode() not in store.path.read_bytes()
        client.ok("vault.remove", handle)
        assert client.fails("vault.update", {**handle, "label": "lost"}) == "not_found"
        assert client.fails("vault.remove", handle) == "not_found"
        assert client.ok("vault.list") == {"items": []}
    finally:
        client.close()


def test_vault_checkout_and_damage_leave_original_intact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    client = Client(tmp_path)
    try:
        inputs = {
            "address": {"address_line1": "private road", "city": "Example", "postal_code": "12345", "country": "XX"},
            "payment": {"card_number": "not-a-real-card", "exp_month": "09", "exp_year": "2099", "cvc": "000"},
        }
        for kind, values in inputs.items():
            request = {"category": kind, "label": kind, "origin": "https://example.test/", "secret": values}
            assert client.fails("vault.add", {**request, "secret": {}}) == "conflict"
            item = client.ok("vault.add", request)
            assert client.ok("vault.update", {"id": item["id"], "label": "changed"}) == {**item, "label": "changed"}
            assert VaultStore(tmp_path).snapshot()[item["id"]][1] == values
        listing = json.dumps(client.ok("vault.list"))
        assert "not-a-real-card" not in listing and "private road" not in listing
        path = VaultStore(tmp_path).path
        path.write_bytes(b"broken")
        assert client.fails("vault.list") == "conflict"
        assert client.fails("vault.remove", {"id": "any"}) == "conflict"
        assert path.read_bytes() == b"broken"
    finally:
        client.close()
