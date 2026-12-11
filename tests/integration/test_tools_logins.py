"""A named profile reads the root's sign-ins where it has none of its own (compat's finding on real homes: a
named profile picked a keyless search provider where `main` searched through the Nous gateway): the web
tools' Nous gateway token, the xAI login behind x_search, and the image tool's gateway check."""
from __future__ import annotations

import json
from pathlib import Path

from hermes.tools.net import logins
from hermes.tools.toolsets._platform import Facts
from hermes.tools.web._settings import WebSettings


def _write(home: Path, document: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "auth.json").write_text(json.dumps(document))


ROOT = {"providers": {"nous": {"access_token": "root-nous"},
                      "xai-oauth": {"tokens": {"access_token": "root-xai", "refresh_token": "r"}}},
        "credential_pool": {"openrouter": [{"access_token": "root-pool"}]}}


def _web(home: Path) -> WebSettings:
    return WebSettings({}, None, {}, home)


def test_a_named_profile_borrows_what_it_lacks(tmp_path: Path) -> None:
    root, work = tmp_path / "root", tmp_path / "root" / "profiles" / "work"
    _write(root, ROOT)
    work.mkdir(parents=True)                       # share_auth: no auth.json of its own
    assert _web(work).gateway_token() == "root-nous" and _web(work).entitled_gateway_token() == "root-nous"
    assert Facts.read(work, {}).xai_credentials
    assert logins.access_token(logins.login(work, "xai-oauth")) == "root-xai"
    assert [r["access_token"] for r in logins.pool(work, "openrouter")] == ["root-pool"]


def test_its_own_login_wins_and_the_root_reads_only_its_own(tmp_path: Path) -> None:
    root, work = tmp_path / "root", tmp_path / "root" / "profiles" / "work"
    _write(root, ROOT)
    _write(work, {"providers": {"nous": {"access_token": "work-nous"}},
                  "credential_pool": {"openrouter": [{"access_token": "work-pool"}]}})
    assert _web(work).gateway_token() == "work-nous"
    assert [r["access_token"] for r in logins.pool(work, "openrouter")] == ["work-pool"]
    lone = tmp_path / "lone"                        # a root with no sign-in sees none, profiles or not
    lone.mkdir()
    assert _web(lone).gateway_token() == "" and not Facts.read(lone, {}).xai_credentials
