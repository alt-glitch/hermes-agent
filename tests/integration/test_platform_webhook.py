"""Generic webhooks through the real gateway process: this test plays GitHub, GitLab and other senders
(`webhook_standin.py`), a recording `gh` stands in for the GitHub CLI, `tests/e2e/fake_provider.py` is
the model.

What a webhook user sees: a signed GitHub pull-request event runs the agent once on the route's
rendered prompt and the answer lands as one PR comment, also when GitHub redelivers it; a bad, missing,
body-only or wrongly pinned signature gets the same 404 as an unknown route and runs nothing; events
and filters that do not match are ignored with 200; a `deliver_only` route comments without the model
and says 502 when the comment fails; a burst past the rate limit gets 429; a script can veto an event;
a route added to `webhook_subscriptions.json` is live without a restart; a route without a secret
keeps the platform down and says why.
"""
from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import World, free_port, log_says, user_texts
from webhook_standin import fake_gh, gh_calls, post

pytestmark = pytest.mark.platforms("posix")
PR: dict[str, Any] = {"action": "opened", "number": 42, "repository": {"full_name": "acme/widgets"},
      "pull_request": {"title": "Fix the frobnicator", "user": {"login": "ada"}, "number": 42}}


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def _start(world: World, tmp_path: Path, steps: list[dict[str, object]], routes: str, *,
           extra: str = "") -> tuple[Path, Path, int, Path]:
    port = free_port()
    gh, record = fake_gh(tmp_path)
    config = (f"platforms:\n  webhook:\n    home_channel: log\n    extra:\n      host: 127.0.0.1\n      port: {port}\n"
              f"      secret: s3cret\n      gh_command: {gh}\n{extra}      routes:\n{routes}")
    home, log = world.gateway(steps, config=config, env={"WEBHOOK_ENABLED": "true", "WEBHOOK_ALLOW_ALL_USERS": "true"},
                              strip=("WEBHOOK_",))
    log_says(home, "[webhook] Listening on")
    return home, log, port, record


GITHUB_ROUTE = """\
        github-pr:
          events: ["pull_request"]
          signature: github
          prompt: "Review PR #{number}: {pull_request.title} by {pull_request.user.login}"
          deliver: github_comment
          deliver_extra:
            repo: "{repository.full_name}"
            pr_number: "{number}"
"""


def _wait(probe: Callable[[], Any], timeout: float = 30) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if found := probe():
            return found
        time.sleep(0.05)
    raise AssertionError("never happened")


def test_a_github_event_runs_once_and_comments(world: World, tmp_path: Path) -> None:
    _home, log, port, record = _start(world, tmp_path, [{"text": "**LGTM** with one nit"}], GITHUB_ROUTE)
    status, answer = post(port, "github-pr", PR, delivery="gh-1", event="pull_request")
    assert status == 202 and answer == {"status": "accepted", "route": "github-pr", "event": "pull_request",
                                        "delivery_id": "gh-1"}
    _wait(lambda: gh_calls(record))
    assert post(port, "github-pr", PR, delivery="gh-1", event="pull_request")[0] == 202   # GitHub's redelivery
    time.sleep(1.5)
    assert gh_calls(record) == [["pr", "comment", "42", "--repo", "acme/widgets", "--body", "**LGTM** with one nit"]]
    assert user_texts(log) == ["Review PR #42: Fix the frobnicator by ada"]
    status, answer = post(port, "github-pr", PR, delivery="gh-2", event="push")
    assert (status, answer) == (200, {"status": "ignored", "event": "push"})


def test_bad_signatures_look_like_unknown_routes(world: World, tmp_path: Path) -> None:
    routes = GITHUB_ROUTE + '        alerts:\n          signature: generic\n          prompt: "Alert: {detail}"\n'
    home, log, port, record = _start(world, tmp_path, [{"text": "noted"}], routes)
    unknown = post(port, "nope", PR)
    assert unknown == (404, {"error": "Unknown route: nope"})
    refused = (404, {"error": "Unknown route: github-pr"})
    assert post(port, "github-pr", PR, secret="wrong", event="pull_request") == refused
    assert post(port, "github-pr", PR, scheme="none", event="pull_request")[0] == 404
    assert post(port, "github-pr", PR, scheme="v2", event="pull_request")[0] == 404   # pinned to github
    assert post(port, "alerts", {"detail": "disk"}, scheme="v1")[0] == 404           # body-only V1
    assert post(port, "alerts", {"detail": "disk"}, scheme="v2", stamp=int(time.time()) - 900)[0] == 404
    assert post(port, "alerts", {"detail": "disk full"}, scheme="v2", delivery="a-1")[0] == 202
    assert post(port, "alerts", {"detail": "cpu"}, scheme="standard", delivery="a-2")[0] == 202
    _wait(lambda: len(user_texts(log)) >= 2)
    time.sleep(0.5)
    assert sorted(user_texts(log)) == ["Alert: cpu", "Alert: disk full"]
    text = (home / "logs" / "gateway.log").read_text()
    assert "Invalid signature for route github-pr" in text and "legacy body-only HMAC" in text
    assert "is pinned to signature 'github'" in text and gh_calls(record) == []


def test_filters_scripts_rate_limits_and_direct_delivery(world: World, tmp_path: Path) -> None:
    routes = GITHUB_ROUTE.replace('events: ["pull_request"]', 'events: ["pull_request"]\n          filters:\n'
                                  '            - field: "pull_request.user.login"\n              equals: "ada"')
    routes += ("        notify:\n          signature: gitlab\n          deliver: github_comment\n"
               "          deliver_only: true\n"
               '          prompt: "Deployed {ref}"\n          deliver_extra: {repo: acme/widgets, pr_number: "7"}\n'
               "        vetted:\n          script: veto.py\n        chatty:\n          deliver: telegram\n"
               "          deliver_only: true\n")
    home, log, port, record = _start(world, tmp_path, [{"text": "ok"}], routes, extra="      rate_limit: 2\n")
    (home / "scripts").mkdir()
    (home / "scripts" / "veto.py").write_text("import json, sys\npayload = json.load(sys.stdin)\n"
                                              "print('[SILENT]' if payload.get('skip') else json.dumps(payload))\n")
    other = PR | {"pull_request": PR["pull_request"] | {"user": {"login": "mallory"}}}
    assert post(port, "github-pr", other, event="pull_request") == (200, {"status": "ignored", "reason": "filter",
                                                                          "route": "github-pr"})
    status, answer = post(port, "notify", {"ref": "v1.2"}, scheme="gitlab", delivery="n-1")
    assert status == 200 and answer["status"] == "delivered" and answer["target"] == "github_comment"
    assert gh_calls(record) == [["pr", "comment", "7", "--repo", "acme/widgets", "--body", "Deployed v1.2"]]
    record.with_suffix(".fail").write_text("1")
    assert post(port, "notify", {"ref": "v1.3"}, scheme="gitlab", delivery="n-2")[0] == 502
    assert post(port, "notify", {"ref": "v1.4"}, scheme="gitlab", delivery="n-3")[0] == 429
    assert post(port, "vetted", {"skip": True}, scheme="v2") == (200, {"status": "ignored", "reason": "script",
                                                                      "route": "vetted"})
    assert post(port, "chatty", {"x": 1}, scheme="v2")[0] == 502
    time.sleep(0.5)
    assert user_texts(log) == []


def test_a_subscription_is_live_without_a_restart(world: World, tmp_path: Path) -> None:
    home, log, port, _record = _start(world, tmp_path, [{"text": "seen"}], GITHUB_ROUTE)
    assert post(port, "fresh", {"msg": "hi"}, scheme="v2")[0] == 404
    (home / "webhook_subscriptions.json").write_text(json.dumps(
        {"fresh": {"secret": "sub-secret", "signature": "generic", "prompt": "New: {msg}", "deliver": "log"},
         "broken": {"signature": "md5", "secret": "x"}}))
    assert post(port, "fresh", {"msg": "hi"}, scheme="v2", secret="sub-secret")[0] == 202
    _wait(lambda: user_texts(log))
    assert user_texts(log) == ["New: hi"]
    text = log_says(home, "Response for fresh")
    assert "Route 'broken' has signature 'md5'" in text


def test_a_route_without_a_secret_keeps_the_platform_down(world: World, tmp_path: Path) -> None:
    port = free_port()
    config = (f"platforms:\n  webhook:\n    extra:\n      port: {port}\n      routes:\n        open:\n"
              '          prompt: "x"\n')
    home, _log = world.gateway([], config=config, env={"WEBHOOK_ENABLED": "true"}, strip=("WEBHOOK_",))
    text = log_says(home, "Webhook stays down")
    assert "Route 'open' HMAC secret is missing, blank, or not a string" in text


def test_an_event_whose_text_looks_like_a_command_is_only_text(world: World, tmp_path: Path) -> None:
    """A signed webhook proves who sent the event, not who wrote its text (a PR title is anyone's): the
    gateway admits it as an event source (`Verdict.EVENTS`), so `/restart` in a payload is a prompt the
    model reads, never the gateway's restart command (`main` parsed it as one: REASONS row)."""
    route = '        alerts:\n          signature: generic\n          prompt: "{detail}"\n          deliver: log\n'
    home, log, port, _record = _start(world, tmp_path, [{"text": "noted"}], route)
    assert post(port, "alerts", {"detail": "/restart"}, scheme="v2")[0] == 202
    _wait(lambda: user_texts(log))
    assert user_texts(log) == ["/restart"]
    text = log_says(home, "Response for alerts")
    assert "Restart requested" not in text
