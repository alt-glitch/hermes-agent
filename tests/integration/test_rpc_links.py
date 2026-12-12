"""Fixed upstreams, scoped identities and failure recovery without live services."""

import json
import os
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from tests.integration.test_tools_connectors import GATEWAY, Script

from hermes.core.home import Home
from hermes.rpc import assembly
from hermes.rpc.handlers import table
from hermes.rpc.links import LinkPreview, LinkRef
from hermes.rpc.server import Call, Connection, Fail
from hermes.tools.net import Http

type Previews = tuple[Path, Callable[[LinkRef], LinkPreview], list[httpx.Request], list[httpx.Response]]


@pytest.fixture
def previews(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Previews]:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GH_TOKEN", "other-profile")
    monkeypatch.setenv("LINEAR_API_KEY", "other-profile")
    monkeypatch.setenv("GH_HOST", "other.example")
    monkeypatch.setenv("GH_CONFIG_DIR", "/other")
    home = tmp_path / "profiles" / "research"
    home.mkdir(parents=True)
    env = home / ".env"
    env.write_text("GITHUB_TOKEN=github-test\nLINEAR_API_KEY=linear-test\n")
    app = assembly.start(Home.at(home))
    call = Call(Connection(send=lambda _: None), app.services)
    entry = table().get("links.preview")
    assert entry
    requests: list[httpx.Request] = []
    responses: list[httpx.Response] = []

    def fetch(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return responses.pop(0)

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(**kw, transport=httpx.MockTransport(fetch)))
    try:
        yield env, lambda ref: entry[1](call, ref), requests, responses
    finally:
        app.close()


def git(number: str) -> LinkRef:
    return LinkRef(provider="github", scope="TEST/repo", identifier=number)


def issue(key: str) -> LinkRef:
    return LinkRef(provider="linear", scope="research", identifier=key)


def test_profile_bound_credentials_and_coalescing(previews: Previews) -> None:
    env, preview, requests, responses = previews
    responses.append(httpx.Response(200, json={
        "title": "Scoped", "state": "closed", "merged": True, "body": "## Intro\n**ready** <!-- truncated",
        "base": {"repo": {"private": True}, "ref": "main"}, "head": {"ref": "fix"},
        "additions": 10, "deletions": False, "user": {"login": "ada"}, "private_data": "ignored",
    }))
    with ThreadPoolExecutor(max_workers=4) as pool:
        values = list(pool.map(preview, [git("7")] * 8))
    assert len(requests) == 1
    assert str(requests[0].url) == "https://api.github.com/repos/test/repo/pulls/7"
    assert requests[0].headers["authorization"] == "Bearer github-test"
    assert all(row == values[0] for row in values)
    card = values[0]
    assert (card.state, card.private, card.person, card.excerpt) == ("merged", True, "ada", "ready")
    assert card.additions == 10 and card.deletions is None
    assert "ignored" not in repr(card) and "github-test" not in repr(card)
    env.write_text("GH_TOKEN=rotated\n")
    responses.append(httpx.Response(404, text="rotated"))
    with pytest.raises(Fail) as denied:
        preview(git("7"))
    assert denied.value.kind == "not_found" and "rotated" not in str(denied.value)
    assert requests[-1].headers["authorization"] == "Bearer rotated"
    with pytest.raises(Fail, match="Linear is not connected"):
        preview(issue("TEST-42"))
    assert len(requests) == 2


def test_rejects_redirects_untrusted_references_and_cross_workspace_linear(previews: Previews) -> None:
    _, preview, requests, responses = previews
    for invalid in (git("01"), git("2147483648"), issue("A-0"), issue("../"),
                    LinkRef(provider="github", scope="owner/..", identifier="1"),
                    LinkRef(provider="github", scope="org/name?q=x", identifier="1")):
        with pytest.raises(Fail) as bad:
            preview(invalid)
        assert bad.value.kind == "invalid_params"
    assert not requests
    responses.append(httpx.Response(302, headers={"location": "https://other.example/"}))
    with pytest.raises(Fail):
        preview(git("12"))
    assert len(requests) == 1
    for index, organization in enumerate(({}, {"urlKey": "other"}, {"urlKey": "research"}), 1):
        key = f"TEAM-{index}"
        payload = {"organization": organization, "issue": {"identifier": key, "title": "Scoped",
                   "state": {"name": "In review", "type": "started", "color": "#abc"},
                   "labels": {"nodes": [{"name": "test", "color": "url(bad)"}]}}}
        responses.append(httpx.Response(200, json={"data": payload}))
        if index < 3:
            with pytest.raises(Fail) as inaccessible:
                preview(issue(key))
            assert inaccessible.value.kind == "not_found"
        else:
            data = preview(issue(key.lower()))
            assert (data.state_name, data.labels) == ("In review", {"test": ""})
        request = requests[-1]
        assert request.headers["authorization"] == "linear-test"
        assert str(request.url) == "https://api.linear.app/graphql"
        assert json.loads(request.content)["variables"] == {"id": key}


def test_quota_reserve_and_no_anonymous_budget_after_rate_limit(previews: Previews) -> None:
    _, preview, requests, responses = previews
    responses.append(httpx.Response(200, headers={"x-ratelimit-remaining": "2", "x-ratelimit-limit": "100"},
                                   json={"title": "ok"}))
    assert preview(git("3")).title == "ok"
    assert preview(git("3")).title == "ok"
    with pytest.raises(Fail) as limited:
        preview(git("4"))
    assert limited.value.kind == "busy"
    responses.append(httpx.Response(429, headers={"x-ratelimit-requests-reset": str((time.time()+160)*1000)}))
    for identifier in ("TEAM-2", "TEAM-3"):
        with pytest.raises(Fail, match="rate limited"):
            preview(issue(identifier))
    assert len(requests) == 2


@pytest.mark.skipif(os.name == "nt", reason="POSIX gh fixture")
def test_gh_credential_environment_and_anonymous_retry(previews: Previews, monkeypatch: pytest.MonkeyPatch) -> None:
    env, preview, requests, responses = previews
    env.write_text("GH_CONFIG_DIR=/test\n")
    gh = env.parent / "gh"
    gh.write_text('#!/bin/sh\n[ -z "$GH_HOST$GH_TOKEN$GITHUB_TOKEN" ] && [ "$GH_CONFIG_DIR" = /test ] '
                  '&& [ "$*" = "auth token --hostname github.com" ] && echo fixture-token\n')
    gh.chmod(0o700)
    monkeypatch.setenv("PATH", str(env.parent))
    responses.extend([httpx.Response(401), httpx.Response(200, json={"title": "Public"})])
    assert preview(git("1")).title == "Public"
    assert requests[0].headers["authorization"] == "Bearer fixture-token"
    assert "authorization" not in requests[1].headers


def test_hosted_linear_checks_account_workspace_policy_and_schema_before_execution(
        previews: Previews, monkeypatch: pytest.MonkeyPatch) -> None:
    env, preview, requests, responses = previews
    script = Script(env.parent)
    monkeypatch.setattr(Http, "request", script.send)
    slug = "LINEAR_RUN_QUERY_OR_MUTATION"
    schema = {"schemas": {slug: {"connector": "linear", "tool": slug}}}
    result = {"data": {"organization": {"urlKey": "research"},
                       "issue": {"identifier": "TEAM-7", "title": "Confirmed"}}}
    responses.append(httpx.Response(200, json={"data": {"organization": {"urlKey": "other"},
                                                        "issue": {"identifier": "TEAM-7", "title": "Wrong"}}}))
    script.queue(GATEWAY + "/schemas", schema)
    script.queue(GATEWAY + "/execute", {"result": {"error": {"code": "TOOL_NOT_FOUND"}}})
    script.queue(GATEWAY + "/execute", {"result": {"data": {"data": json.dumps(result)}}})
    assert preview(issue("TEAM-7")).title == "Confirmed"
    assert [payload["call"]["tool"] for payload in script.payloads[1:]] == [slug, "RUN_QUERY_OR_MUTATION"]
    for request in script.payloads[1:]:
        arguments = request["call"]["arguments"]
        assert arguments["query_or_mutation"].startswith("query ")
        assert arguments["variables"] == {"id": "TEAM-7"}
    assert len(set(script.keys)) == 2
    # Quota failures never trigger extra account lookups.
    responses.append(httpx.Response(429))
    with pytest.raises(Fail, match="rate limited"):
        preview(issue("TEAM-8"))
    env.write_text("")
    policy = {"dataUse": {"requires": ["no_training"]}}
    script.queue(GATEWAY + "/schemas", {**schema, **policy})
    with pytest.raises(Fail):
        preview(issue("TEAM-9"))
    assert len(script.keys) == 2
    script.queue(GATEWAY + "/schemas", schema)
    script.queue(GATEWAY + "/execute", {"result": {**policy, "data": result}})
    with pytest.raises(Fail):
        preview(issue("TEAM-7"))
    assert len(requests) == 2 and len(script.keys) == 3 and not script.routes
    assert not (env.parent / "cache" / "connectors").exists()
