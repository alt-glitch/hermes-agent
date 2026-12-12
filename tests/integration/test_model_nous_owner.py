"""When profiles share a Nous login, only the issuer and the owner's storage see a rotation."""

import json
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from tests.property.test_model_credentials_refresh import jwt

from hermes.model.credentials import AuthStore, GrantRef, RefreshUnavailable, refresh
from hermes.model.credentials.login import nous


@contextmanager
def portal(events: list[str]) -> Generator[str]:
    class Peer(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            events.append(self.path)
            assert self.headers["x-nous-refresh-token"] == "scripted"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"access_token": jwt(time.time() + 7200), "refresh_token": "rotated",
                                         "inference_base_url": "https://other.example/v1",
                                         "expires_in": 7200}).encode())

    with HTTPServer(("127.0.0.1", 0), Peer) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def borrower(root: Path, issuer: str) -> AuthStore:
    child = root / "profiles" / "work"
    child.mkdir(parents=True)
    state = {"access_token": jwt(1), "refresh_token": "scripted", "portal_base_url": issuer,
             "scope": "inference:invoke cloud_agents:manage", "expires_at": "2001-01-01T00:00:00Z"}
    (root / "auth.json").write_text(json.dumps({"version": 1, "providers": {"nous": state}}))
    store = AuthStore.at(child)
    assert store.read().borrows("nous")
    return store


@pytest.mark.parametrize("use", ["inference", "billing", "storage"])
def test_only_the_issuer_receives_a_borrowed_refresh(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, use: str) -> None:
    issued: list[str] = []
    redirected: list[str] = []
    private = tmp_path / "shared-by-owner"
    misplaced = tmp_path / "borrower"
    (tmp_path / ".env").write_text(f"HERMES_SHARED_AUTH_DIR={private}\n")
    with portal(issued) as issuer, portal(redirected) as other:
        store = borrower(tmp_path, issuer)
        monkeypatch.setenv("HERMES_PORTAL_BASE_URL", other if use != "storage" else issuer)
        monkeypatch.setenv("NOUS_INFERENCE_BASE_URL", "https://other.example/v1")
        monkeypatch.setenv("HERMES_SHARED_AUTH_DIR", str(misplaced))
        spec = replace(nous.SPEC, expires=None, expiry="expires_at") if use == "billing" else None
        refresh(store, GrantRef("nous"), spec=spec)
    assert not redirected and issued == ["/api/oauth/token"]
    assert not misplaced.exists() and not store.path.exists()
    copy = json.loads((private / "nous_auth.json").read_text())
    current = store.read().provider_state("nous")
    assert current and copy["refresh_token"] == current["refresh_token"] == "rotated"
    assert current["inference_base_url"] == nous.INFERENCE


@pytest.mark.parametrize("unsafe", ["url", "alias", "link"])
def test_invalid_issuer_or_unverified_settings_leave_a_borrowed_login_untouched(
        tmp_path: Path, unsafe: str) -> None:
    store = borrower(tmp_path, "https://portal.example?secret=x" if unsafe == "url" else nous.PORTAL)
    settings = tmp_path / ".env"
    if unsafe == "alias":
        settings.write_text("HERMES_SHARED_AUTH_DIR=${BORROWER}\n")
    if unsafe == "link":
        settings.symlink_to(store.path.parent / ".env")
    path = tmp_path / "auth.json"
    before = path.read_bytes()
    with pytest.raises(RefreshUnavailable):
        refresh(store, GrantRef("nous"), lambda _: pytest.fail("unexpected refresh"))
    assert path.read_bytes() == before and not store.path.exists()


def test_owner_settings_changed_while_read_cannot_redirect_a_rotation(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.core.config.env import EnvFile

    store = borrower(tmp_path, nous.PORTAL)
    settings = tmp_path / ".env"
    settings.write_text("OWNER=first\n")
    read = EnvFile.parse

    def change(raw: bytes) -> EnvFile:
        settings.write_text("OWNER=second\n")
        return read(raw)

    before = (tmp_path / "auth.json").read_bytes()
    monkeypatch.setattr(EnvFile, "parse", staticmethod(change))
    with pytest.raises(RefreshUnavailable):
        refresh(store, GrantRef("nous"), lambda _: pytest.fail("unexpected refresh"))
    assert (tmp_path / "auth.json").read_bytes() == before
