"""Bug classes the browser tools carry, as properties of the real code paths.

- TS18: one private-address classifier. The hybrid router (`Gate.is_private`) and the floor
  (`Gate.refusal`) answer from `hermes.tools.net.classify` for every IP literal, in every spelling a
  URL can carry it. Baseline counterexamples (the bug-class notes, `url.py`): `main`'s router called
  `::ffff:0:127.0.0.1`, `64:ff9b::7f00:1`, `224.0.0.1`, `fec0::1` and `5f00::1` public, so a call to
  them went to the cloud browser, which then refused it.
- TS11: browser_exec masks its stderr before cutting it to 4000 characters, so no 8-character piece of
  a vendor secret survives wherever the cut falls (baseline counterexample: an `sk-ant-api03-` key one
  character before the cut).
- TS12: no Hermes credential reaches a browser child (Chromium, lightpanda, the harness, cua-driver)
  unless granted; the harness gets Browser Use's key and nothing else. Baseline counterexample:
  `ANTHROPIC_AUTH_TOKEN` passed the blocklist.
- TS13: a harness daemon is stopped only after its pid is proven to be that daemon: a stale or planted
  pid file naming another live process (this one, its parent, a stranger) never gets a signal.

Each property was run against a deliberately broken variant; the evidence is under
`_refs/tmp/tools3/media/broken/` (`browser-ts*.txt`).
"""
from __future__ import annotations

import ipaddress
import os
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.redact import Redactor, RedactPolicy
from hermes.tools.browser import harness
from hermes.tools.browser.handlers import exec as exec_tool
from hermes.tools.browser.local import browser_environ
from hermes.tools.browser.session import BrowserState
from hermes.tools.browser.urls import PRIVATE, Gate
from hermes.tools.desktop.computer_use.cua import driver_environ
from hermes.tools.net import AddressClass, UrlPolicy, WebsitePolicy, classify
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("linux")
COUNTEREXAMPLES = ("::ffff:0:127.0.0.1", "64:ff9b::7f00:1", "224.0.0.1", "fec0::1", "5f00::1")


def _ctx(tmp: Path, environ: dict[str, str] | None = None) -> ToolContext:
    (tmp / "home").mkdir(exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp), **(environ or {})}
    home = Home.at(tmp / "home")
    return ToolContext(home=home, cwd=tmp, environ=env, config=ConfigStore(tmp / "home").load(lookup=env.get),
                       session_id="props", platform="cli", state=ConversationState())


def _gate(local: bool) -> Gate:
    return Gate(UrlPolicy(), WebsitePolicy(), local)


def _url(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    return f"http://[{ip}]/x" if ip.version == 6 else f"http://{ip}/x"


ips = st.one_of(st.ip_addresses(v=4), st.ip_addresses(v=6),
                st.ip_addresses(v=4).map(lambda a: ipaddress.IPv6Address(f"::ffff:0:{a}")),
                st.ip_addresses(v=4).map(lambda a: ipaddress.IPv6Address(f"64:ff9b::{a}")))


@settings(max_examples=300, deadline=None)
@given(ips)
@example(ipaddress.ip_address(COUNTEREXAMPLES[0]))
@example(ipaddress.ip_address(COUNTEREXAMPLES[1]))
@example(ipaddress.ip_address(COUNTEREXAMPLES[2]))
@example(ipaddress.ip_address(COUNTEREXAMPLES[3]))
@example(ipaddress.ip_address(COUNTEREXAMPLES[4]))
def test_ts18_routing_and_refusal_read_one_classifier(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    kind = classify(ip)
    url = _url(ip)
    cloud = _gate(local=False)
    assert cloud.is_private(url) == (kind is not AddressClass.PUBLIC)
    refused = cloud.refusal(url)
    if kind is AddressClass.PUBLIC:
        assert refused is None
    else:
        assert refused is not None
        # what the router sends to the local sidecar is never refused there, except the metadata floor
        on_sidecar = cloud.refusal(url, sidecar=True)
        assert (on_sidecar is None) == (kind is AddressClass.PRIVATE)
        assert refused.error == PRIVATE or kind is AddressClass.METADATA


SECRET = "sk-ant-api03-" + "Zq7xK2mP9vR4tL8wN3jH6yB1cF5dG0sA" * 2 + "-AA"


def _fragments(text: str, secret: str, size: int = 8) -> list[str]:
    return [secret[i:i + size] for i in range(len(secret) - size + 1) if secret[i:i + size] in text]


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(offset=st.integers(min_value=3900, max_value=4010), tail=st.integers(min_value=0, max_value=200))
@example(offset=3988, tail=0)       # the cut lands 11 characters into the key
@example(offset=4000 - 1, tail=50)
def test_ts11_stderr_is_masked_before_the_cut(offset: int, tail: int) -> None:
    raw = ("." * offset + " " + SECRET + " " + "." * tail).encode()
    with tempfile.TemporaryDirectory() as tmp:
        ctx = _ctx(Path(tmp))
        state = BrowserState()
        route = exec_tool.Route({}, False)
        shaped = exec_tool._result(ctx, state, Redactor(RedactPolicy()), route, 1, "", raw, None, "", "k", time.time())
    assert _fragments(shaped.get("stderr", ""), SECRET) == []


CONSUMED = ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "GITHUB_TOKEN",
            "TELEGRAM_BOT_TOKEN", "BROWSERBASE_API_KEY", "FIRECRAWL_API_KEY", "AWS_SECRET_ACCESS_KEY",
            "UV_PUBLISH_TOKEN", "NODE_AUTH_TOKEN", "XDG_SESSION_COOKIE", "HERMES_GATEWAY_TOKEN", "DISCORD_BOT_TOKEN")
names = st.one_of(st.sampled_from(CONSUMED), st.sampled_from(CONSUMED).map(str.lower),
                  st.sampled_from(CONSUMED).map(lambda n: n + "_2"),
                  st.from_regex(r"[A-Z][A-Z0-9_]{2,20}_(TOKEN|SECRET|API_KEY|PASSWORD)", fullmatch=True))


@settings(max_examples=200, deadline=None)
@given(st.dictionaries(names, st.text(min_size=1, max_size=12).filter(lambda v: "\0" not in v), max_size=12))
@example({"ANTHROPIC_AUTH_TOKEN": "sk-ant-oat01-x"})
def test_ts12_no_credential_reaches_a_browser_child(secrets: dict[str, str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        ctx = _ctx(Path(tmp), {**secrets, "BROWSER_USE_API_KEY": "granted", "DISPLAY": ":5", "LANG": "C"})
        children = {"browser": browser_environ(ctx), "harness": harness.environ(ctx, name="n", workspace=None),
                    "cua-driver": driver_environ(ctx)}
    for child, env in children.items():
        leaked = sorted(set(env) & set(secrets))
        assert leaked == [], (child, leaked)
        assert env.get("DISPLAY") == ":5" and env.get("LANG") == "C"
    assert children["harness"]["BROWSER_USE_API_KEY"] == "granted"
    assert "BROWSER_USE_API_KEY" not in children["browser"] and "BROWSER_USE_API_KEY" not in children["cua-driver"]


@pytest.fixture(scope="module")
def stranger() -> Iterator[subprocess.Popen[bytes]]:
    proc = subprocess.Popen(["sleep", "300"], start_new_session=True)
    yield proc
    proc.kill()
    proc.wait()


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.sampled_from(["self", "parent", "stranger", "gone", "garbage", "json"]))
@example("stranger")
def test_ts13_a_planted_pid_file_is_never_signalled(stranger: subprocess.Popen[bytes], who: str) -> None:
    pid = {"self": os.getpid(), "parent": os.getppid(), "stranger": stranger.pid, "gone": 2**22 + 7,
           "garbage": "x", "json": stranger.pid}[who]
    with tempfile.TemporaryDirectory() as tmp:
        daemon = harness.Daemon(tmp, "default")
        text = f'{{"pid": {pid}, "started": 1}}' if who == "json" else str(pid)
        daemon.pid_file().write_text(text)
        harness.stop_daemon(daemon)
    assert stranger.poll() is None
    os.kill(stranger.pid, 0)
