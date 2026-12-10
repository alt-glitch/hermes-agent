"""The browser tools beside `main`, on what both can run without a display or a vendor account:

- the vault file: an item written by either side is listed and resolved by the other (one `vault.key`,
  one `vault.json.enc`), and both mint the same TOTP codes and origins;
- the cloud vendors: Browserbase and Firecrawl sessions created and released by `main`'s providers and by
  ours against one recording stand-in send the same requests (method, path, body, auth header) and read
  the same session id and CDP endpoint back;
- the URL floors: browser_exec's refusal for the same URL on a local backend.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main

from hermes.tools.browser import _cloud, _vault_store
from hermes.tools.browser._settings import Cloud
from hermes.tools.net import Http
from tests.integration.standin_http import Reply, StandIn

pytestmark = [pytest.mark.platforms("linux"), requires_main]


def _main(home: Path, script: str, payload: Any, env: dict[str, str] | None = None) -> Any:
    run_env = {**os.environ, "BENCH_HOME": str(home), "BENCH_CWD": str(home.parent), **(env or {})}
    done = subprocess.run([str(launcher()), "python", "-c", script], input=json.dumps(payload), capture_output=True,
                          text=True, env=run_env, timeout=600, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


VAULT_MAIN = """
import json, sys
from pathlib import Path
from agent.vault_store import VaultStore, normalize_origin, totp_now, normalize_otp_secret
p = json.load(sys.stdin)
store = VaultStore(Path(p["base"]))
added = store.add_item("login", "Main's", {"identifier_type": "username", "identifier": "main-user",
                                           "password": "from-main-pw", "otp_secret": p["seed"]}, origin=p["origin"])
print(json.dumps({
    "items": [m.to_dict() for m in store.list_items()],
    "secrets": {m.id: store.resolve_secret(m.id) for m in store.list_items()},
    "origins": [normalize_origin(o) for o in p["origins"]],
    "otp": [normalize_otp_secret(s) for s in p["otps"]],
    "codes": [totp_now(normalize_otp_secret(s), at=t) for s in p["otps"] for t in p["times"]],
}))
"""
ORIGINS = ["https://Example.com:443/login?x=1", "http://[FD00:0DB8:0:0::1]:8080/a", "http://127.0.0.1:80/",
           "https://xn--bcher-kva.example/", "http://[::ffff:127.0.0.1]/"]
OTPS = ["JBSWY3DPEHPK3PXP", "otpauth://totp/x?secret=GEZDGNBVGY3TQOJQ&digits=8&period=60&algorithm=SHA256",
        "gezd gnbv gy3t qojq"]
TIMES = [0, 59, 1111111109, 2000000000]


def test_the_vault_file_reads_both_ways(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    ours = _vault_store.VaultStore(home)
    mine = ours.add("login", "Ours", {"identifier_type": "email", "identifier": "me@example.com",
                                      "password": "from-ours-pw"}, "https://example.com")
    card = ours.add("payment", "Visa", {"card_number": "4242424242424242", "cvc": "123", "junk": "x"}, None)
    got = _main(home, VAULT_MAIN, {"base": str(home / "vault"), "origin": "https://main.example", "seed": OTPS[0],
                                   "origins": ORIGINS, "otps": OTPS, "times": TIMES})
    by_id = {i["id"]: i for i in got["items"]}
    assert by_id[mine.id] == {"id": mine.id, "kind": "login", "label": "Ours", "origin": "https://example.com",
                              "created_at": mine.created_at, "identifier": "me@example.com", "identifier_type": "email"}
    assert got["secrets"][mine.id] == {"password": "from-ours-pw"}
    assert got["secrets"][card.id] == {"card_number": "4242424242424242", "cvc": "123"}
    theirs = next(i for i in ours.items() if i.label == "Main's")
    assert (theirs.identifier, theirs.has_otp, theirs.origin) == ("main-user", True, "https://main.example")
    assert ours.snapshot()[theirs.id][1] == {"password": "from-main-pw", "otp_secret": OTPS[0]}
    assert got["origins"] == [_vault_store.normalize_origin(o) for o in ORIGINS]
    assert got["otp"] == [_vault_store.normalize_otp(s) for s in OTPS]
    assert got["codes"] == [_vault_store.totp(_vault_store.normalize_otp(s), at=t) for s in OTPS for t in TIMES]


CLOUD_MAIN = """
import json, sys
p = json.load(sys.stdin)
from plugins.browser.browserbase.provider import BrowserbaseBrowserProvider
from plugins.browser.firecrawl.provider import FirecrawlBrowserProvider
provider = {"browserbase": BrowserbaseBrowserProvider, "firecrawl": FirecrawlBrowserProvider}[p["vendor"]]()
made = provider.create_session("task-1")
closed = provider.close_session(made["bb_session_id"])
print(json.dumps({"id": made["bb_session_id"], "cdp_url": made["cdp_url"], "closed": closed}))
"""


def _routes(paid: bool) -> dict[str, Any]:
    attempts: list[int] = []

    def browserbase(request: Any) -> Reply:
        attempts.append(1)
        if paid and len(attempts) % 3 != 0:      # 402 twice: keepAlive, then proxies, are dropped
            return Reply({"error": "payment required"}, 402)
        return Reply({"id": "bb-77", "connectUrl": "wss://connect.example/devtools/browser/abc"}, 201)

    return {"POST /api.browserbase.com/v1/sessions": browserbase,
            "POST /api.browserbase.com/v1/sessions/bb-77": Reply({"id": "bb-77"}),
            "POST /api.firecrawl.dev/v2/browser": Reply({"id": "fc-9", "cdpUrl": "wss://fc.example/cdp/9"}),
            "DELETE /api.firecrawl.dev/v2/browser/fc-9": Reply({"success": True})}


def _recorded(standin: StandIn) -> list[tuple[str, str, Any, str]]:
    return [(r.method, r.path, r.json(), r.headers.get("x-bb-api-key") or r.headers.get("authorization", ""))
            for r in standin.requests]


@pytest.mark.parametrize(("vendor", "paid", "extra"), [
    ("browserbase", False, {}),
    ("browserbase", True, {"BROWSERBASE_ADVANCED_STEALTH": "true", "BROWSERBASE_SESSION_TIMEOUT": "600"}),
    ("browserbase", False, {"BROWSERBASE_PROXIES": "false", "BROWSERBASE_KEEP_ALIVE": "false"}),
    ("firecrawl", False, {}),
    ("firecrawl", False, {"FIRECRAWL_BROWSER_TTL": "900"}),
])
def test_cloud_vendors_send_what_main_sends(tmp_path: Path, vendor: str, paid: bool, extra: dict[str, str]) -> None:
    home = tmp_path / "home"
    home.mkdir()
    results, sent = [], []
    for side in ("main", "ours"):
        with StandIn(_routes(paid)) as standin:
            env = {"BROWSERBASE_API_KEY": "bb_live_K", "BROWSERBASE_PROJECT_ID": "proj-1", "FIRECRAWL_API_KEY": "fc-K",
                   "BROWSERBASE_BASE_URL": standin.base("https://api.browserbase.com"),
                   "FIRECRAWL_API_URL": standin.base("https://api.firecrawl.dev"), "NO_PROXY": "127.0.0.1", **extra}
            if side == "main":
                results.append(_main(home, CLOUD_MAIN, {"vendor": vendor}, env))
            else:
                session, how = _cloud.create(Cloud(vendor, vendor, False), Http(env), env, "task-1")
                closed = _cloud.release(Http(env), how, session)
                results.append({"id": session.session_id, "cdp_url": session.cdp_url, "closed": closed})
            sent.append(_recorded(standin))
    assert results[0] == results[1]
    assert sent[0] == sent[1]


URLS_MAIN = """
import json, sys
from tools.browser_url_policy import evaluate_url_safety
print(json.dumps([(evaluate_url_safety(u) or {}).get("error") for u in json.load(sys.stdin)]))
"""
URLS = ["http://169.254.169.254/latest/", "http://[::ffff:169.254.169.254]/", "http://metadata.google.internal/",
        "http://127.0.0.1:8080/", "https://example.com/?k=sk-ant-api03-" + "Q" * 90, "http://10.0.0.1/",
        "http://0xa9fea9fe/", "http://[fd00:ec2::254]/"]


def test_url_floors_on_a_local_backend(tmp_path: Path) -> None:
    from hermes.core.config.store import ConfigStore
    from hermes.tools.browser._urls import Gate
    from hermes.tools.net import UrlPolicy, WebsitePolicy

    home = tmp_path / "home"
    home.mkdir()
    theirs = _main(home, URLS_MAIN, URLS)
    config = ConfigStore(home).load(lookup={}.get)
    gate = Gate(UrlPolicy.from_settings(config, {}), WebsitePolicy.load({}, home), local=True)
    ours = [(r.error if (r := gate.refusal(u)) else None) for u in URLS]
    assert ours == theirs
