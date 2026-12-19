"""The proxy a platform adapter dials through, against `main`'s `gateway/platforms/base.py` `resolve_proxy_url`.

`main` takes the platform's own variable (`TELEGRAM_PROXY`, `DISCORD_PROXY`, ...), then the adapter's own setting
(Telegram's `proxy_url`), then, only while `gateway.trust_env` is on, the generic `HTTPS_PROXY` / `HTTP_PROXY` /
`ALL_PROXY` (either case), normalized, and none when `NO_PROXY` exempts one of the hosts dialed
(`agent/proxy_bypass.py`). Generated environments (proxy variables in both cases, bare `host:port` and `socks://`
values, `NO_PROXY` with exact hosts, domain suffixes in three spellings, IP literals, CIDR ranges, ports and `*`)
go through both: the rewrite's `gateway/platforms/proxy.resolve` over `PlatformSettings`, `main`'s function with
the case's variables as the process environment and `gateway.trust_env` as the case says.

Before this, every rewrite adapter fell back to `HTTPS_PROXY` whatever `trust_env` said and never read
`NO_PROXY`, so a gateway behind a corporate proxy could not reach a local Bot API server (slash's note).
Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""

import random

from baseline import requires_baseline, run_baseline

from hermes.gateway.config import PlatformSettings
from hermes.gateway.platforms.proxy import resolve

_MAIN = r'''
import json, os, sys
import gateway.platforms.base as base
cases = json.load(sys.stdin)
keys = {k for case in cases for k in case["env"]}
out = []
for case in cases:
    for key in keys:
        os.environ.pop(key, None)
    os.environ.update(case["env"])
    base.gateway_trust_env = lambda trust=case["trust"]: trust   # config.yaml's gateway.trust_env, per case
    base._detect_macos_system_proxy = lambda: None               # not a macOS host
    out.append(base.resolve_proxy_url(case["variable"], target_hosts=case["hosts"] or None,
                                      configured=case["configured"]))
print(json.dumps(out))
'''

PROXIES = ["http://proxy.corp:3128", "proxy.corp:3128", "socks://127.0.0.1:1080", "https://u:p@gw.example:8443",
           "socks5h://10.1.1.1:9050", "  http://padded:8080  "]
NO_PROXY = ["127.0.0.1", "localhost", ".telegram.org", "*.telegram.org", "telegram.org", "api.telegram.org:443",
            "10.0.0.0/8", "::1", "[::1]:8081", "*", "example.com", "127.0.0.1:8081", "192.168.0.0/16", ""]
HOSTS = ["https://api.telegram.org", "http://127.0.0.1:8081", "http://localhost:8081/bot", "10.2.3.4",
         "149.154.167.220", "[::1]:8081", "https://chat.example.com", "files.telegram.org:443"]
GENERIC = ["HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"]


def _cases(count: int) -> list[dict[str, object]]:
    rng = random.Random(7)
    cases: list[dict[str, object]] = []
    for _ in range(count):
        env: dict[str, str] = {}
        variable = rng.choice([None, "TELEGRAM_PROXY", "DISCORD_PROXY"])
        if variable and rng.random() < 0.3:
            env[variable] = rng.choice([*PROXIES, ""])
        for key in rng.sample(GENERIC, rng.randrange(3)):
            env[key] = rng.choice(PROXIES)
        for key in rng.sample(["NO_PROXY", "no_proxy"], rng.randrange(3)):
            env[key] = rng.choice([", ", " "]).join(rng.sample(NO_PROXY, rng.randrange(1, 4)))
        cases.append({"env": env, "variable": variable, "trust": rng.random() < 0.75,
                      "configured": rng.choice([None, None, None, "http://configured:8080", ""]),
                      "hosts": rng.sample(HOSTS, rng.randrange(3))})
    return cases


def _ours(case: dict[str, object]) -> str | None:
    env = case["env"]
    assert isinstance(env, dict)
    settings = PlatformSettings("telegram", secrets=env, trust_env=bool(case["trust"]))
    variable = case["variable"]
    hosts = case["hosts"]
    assert isinstance(hosts, list) and (variable is None or isinstance(variable, str))
    return resolve(settings, variable, configured=case["configured"], hosts=hosts)


@requires_baseline
def test_the_proxy_an_adapter_dials_through_is_mains() -> None:
    cases = _cases(400)
    theirs = run_baseline(_MAIN, cases)
    assert sum(1 for t in theirs if t) > 100 and sum(1 for t in theirs if not t) > 50   # both kinds exercised
    for case, expected in zip(cases, theirs, strict=True):
        assert _ours(case) == expected, case
