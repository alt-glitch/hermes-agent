"""The egress firewall's pure decisions, generated inputs through both trees: `docker_extra_args` scanning under
docker's pflag rules, `docker_forward_env` and `docker_env` collisions, the docker_env merge with NODE_OPTIONS,
the container's reuse fingerprint, token merging and the generated iron-proxy config.

The generators follow `main`'s fixes: 10c30c8264 (shorthand chains `-iteNAME=v`, `-eNAME`, `--env=`), 578c7aeae4
(every name the proxy writes is critical, AWS_SECRET_ACCESS_KEY included), b534f4b8c8 (names in any case),
ae1bfa1806 (an alias collapses into its canonical mapping) and the NODE_OPTIONS append that must not clobber.
"""

import json
import random
import re
from pathlib import Path

from baseline import requires_baseline, run_baseline

from hermes.tools.exec.egress import providers, sandbox, state
from hermes.tools.exec.egress.daemon import Status
from hermes.tools.exec.egress.providers import TokenMapping

pytestmark = requires_baseline

NAMES = ["OPENAI_API_KEY", "AWS_SECRET_ACCESS_KEY", "GOOGLE_API_KEY", "HTTPS_PROXY", "no_proxy", "NODE_OPTIONS",
         "SSL_CERT_FILE", "MY_TOOL_HOME", "PATH", "HERMES_PROXY_TOKEN_OPENAI_API_KEY"]


def _case(rng: random.Random, name: str) -> str:
    return "".join(c.upper() if rng.random() < 0.5 else c.lower() for c in name) if rng.random() < 0.3 else name


def _extra_args(rng: random.Random) -> list[str]:
    out: list[str] = []
    for _ in range(rng.randint(0, 7)):
        name = _case(rng, rng.choice(NAMES))
        out += rng.choice([
            ["-e", f"{name}=v"], [f"-e{name}=v"], [f"-e={name}=v"], ["--env", name], [f"--env={name}=x"],
            [f"-{''.join(rng.sample('ditPq', rng.randint(1, 3)))}e{name}=v"], ["-it"], ["--env-file", "/x.env"],
            ["--env-file=/y"], ["--network", "host"], ["--net=bridge"], ["--"], ["image:tag"], ["-v", "/a:/b"],
            ["-e"], [f"-x{name}"], ["--rm"], [name],
        ])
    return out


def _mappings(rng: random.Random) -> list[TokenMapping]:
    found = providers.discover(rng.sample(["OPENAI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY",
                                           "AWS_SECRET_ACCESS_KEY", "XAI_API_KEY", "AZURE_OPENAI_API_KEY"],
                                          rng.randint(0, 4)))
    if rng.random() < 0.3:  # a mapping under any name, as mappings.json may hold
        found.append(TokenMapping("tok-aws", "AWS_SECRET_ACCESS_KEY", ("sts.amazonaws.com",)))
    return found


def _plan(mappings: list[TokenMapping], enforce: bool, files: state.ProxyState) -> sandbox.Plan:
    status = Status(files, has_config=True, has_ca=True, pid=1, listening=True, tunnel_port=9090)
    return sandbox.plan(enabled=True, enforce=enforce, status=status, mappings=mappings) if mappings else \
        sandbox.Plan(enforce=enforce)


def _refusal(check: object, *args: object) -> str | None:
    assert callable(check)
    try:
        check(*args)
    except sandbox.Refused as refused:
        return str(refused)
    return None


_MAIN_GUARDS = """
import json, sys
from hermes_constants import get_hermes_home
from terminal_backends import docker_egress as de
out = []
(get_hermes_home() / "proxy").mkdir(parents=True, exist_ok=True)
for case in json.load(sys.stdin):
    # main's docker_env check reads the provider names from the live mappings.json: write each case's.
    (get_hermes_home() / "proxy" / "mappings.json").write_text(case["mappings_json"])
    env = case["env"]
    critical = de._critical_egress_env_names(env)
    row = {"extra": de._extra_args_egress_collisions(case["extra"], critical),
           "label": de._egress_reuse_fingerprint(case["volumes"], env, case["hosts"]),
           "merged": de.merge_egress_env(case["user"], env, case["enforce"])}
    for name, call in (("forward", lambda: de.check_forward_env_collisions(case["forward"], critical, True)),
                       ("docker_env", lambda: de.check_docker_env_collisions(case["user"], env, True))):
        try:
            call(); row[name] = None
        except RuntimeError as exc:
            row[name] = str(exc)
    out.append(row)
print(json.dumps(out))
"""


def test_guards_merge_and_fingerprint_match_main(tmp_path: Path) -> None:
    files = state.ProxyState(tmp_path / "proxy")
    files.ensure_dir()
    files.ca_cert.write_text("CA")
    rng = random.Random(20261213)
    cases, ours = [], []
    for _ in range(400):
        mappings = _mappings(rng)
        enforce = rng.random() < 0.8
        plan = _plan(mappings, enforce, files)
        user = {_case(rng, n): rng.choice(["v", "http://x:1", "--use-bundled-ca --max-old-space-size=4096", ""])
                for n in rng.sample(NAMES, rng.randint(0, 4))}
        if rng.random() < 0.3:
            user["NODE_OPTIONS"] = rng.choice(["--use-bundled-ca", "--use-openssl-ca", "--inspect", ""])
        if mappings and rng.random() < 0.3:  # docker_env setting a provider to its own token is allowed
            user[mappings[0].real_env_name] = mappings[0].proxy_token
        forward = [_case(rng, n) for n in rng.sample(NAMES, rng.randint(0, 3))]
        extra = _extra_args(rng)
        env = {**plan.env, **({"_HERMES_EGRESS_NODE_OPTIONS_APPEND": plan.node_options} if plan.node_options else {})}
        cases.append({"env": env, "volumes": list(plan.volumes), "hosts": list(plan.hosts), "user": user,
                      "enforce": enforce, "forward": forward, "extra": extra,
                      "mappings_json": json.dumps({"version": 1, "tokens": [
                          {"proxy_token": m.proxy_token, "env_name": m.real_env_name, "upstream_hosts": []}
                          for m in mappings]})})
        strict = sandbox.Plan(plan.volumes, plan.env, plan.hosts, plan.node_options, enforce=True)
        row: dict[str, object] = {"extra": sandbox.extra_args_collisions(extra, sandbox.critical_names(plan)),
                                  "label": plan.label, "merged": sandbox.merge_env(user, plan)}
        row["forward"] = _refusal(sandbox.check_forward_env, strict, forward)
        row["docker_env"] = _refusal(sandbox.check_docker_env, strict, user, [m.real_env_name for m in mappings])
        ours.append(row)
    expected = run_baseline(_MAIN_GUARDS, cases)
    for i, (got, want) in enumerate(zip(ours, expected, strict=True)):
        assert got == want, (i, cases[i], got, want)


_MAIN_TOKENS = """
import json, sys
from agent.proxy_sources import iron_proxy as ip
out = []
for case in json.load(sys.stdin):
    found = ip.discover_provider_mappings(available_env_names=case["names"])
    existing = [ip.TokenMapping(**m) for m in case["existing"]]
    merged = ip.merge_mappings(existing=existing, discovered=found, rotate=case["rotate"])
    config = ip.build_proxy_config(mappings=merged, ca_cert="/p/ca.crt", ca_key="/p/ca.key",
                                   tunnel_port=case["port"], http_listen=[case["listen"]],
                                   allowed_hosts=case["allowed"], upstream_deny_cidrs=case["deny"])
    out.append({"names": [(m.real_env_name, list(m.upstream_hosts), list(m.match_headers), list(m.alias_env_names))
                          for m in merged],
                "kept": [m.proxy_token for m in merged if any(m.proxy_token == e.proxy_token for e in existing)],
                "config": json.loads(json.dumps(config, default=str)),
                "uncovered": ip.discover_uncovered_providers(available_env_names=case["names"])})
print(json.dumps(out))
"""


def test_discovery_merge_and_config_match_main() -> None:
    rng = random.Random(7)
    pool = ["OPENAI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "AZURE_OPENAI_API_KEY",
            "AWS_ACCESS_KEY_ID", "GOOGLE_APPLICATION_CREDENTIALS", "NOUS_API_KEY", "OPENROUTER_API_KEY", "UNRELATED"]
    cases, ours = [], []
    for _ in range(200):
        names = rng.sample(pool, rng.randint(0, 6))
        existing = [TokenMapping(f"old-{n.lower()}", n, ("old.host",)) for n in rng.sample(pool, rng.randint(0, 3))]
        rotate = rng.random() < 0.3
        port = rng.choice([9090, 18080, 40000])
        listen = rng.choice([f"127.0.0.1:{port}", f"172.17.0.1:{port}"])
        allowed = rng.choice([list(providers.DEFAULT_ALLOWED_HOSTS), ["only.example"]])
        deny = rng.choice([None, [], ["10.0.0.0/8"]])
        cases.append({"names": names, "existing": [{"proxy_token": m.proxy_token, "real_env_name": m.real_env_name,
                                                    "upstream_hosts": list(m.upstream_hosts)} for m in existing],
                      "rotate": rotate, "port": port, "listen": listen, "allowed": allowed, "deny": deny})
        merged = providers.merge(existing, providers.discover(names), rotate=rotate)
        config = state.build_config(merged, ca_cert=Path("/p/ca.crt"), ca_key=Path("/p/ca.key"), listen=listen,
                                    tunnel_port=port, allowed_hosts=allowed, deny_cidrs=deny)
        ours.append({"names": [[m.real_env_name, list(m.upstream_hosts), list(m.match_headers),
                                list(m.alias_env_names)] for m in merged],
                     "kept": [m.proxy_token for m in merged if any(m.proxy_token == e.proxy_token for e in existing)],
                     "config": json.loads(json.dumps(config, default=str)),
                     "uncovered": providers.uncovered(names)})
    expected = run_baseline(_MAIN_TOKENS, cases)
    assert [{**r, "config": _without_tokens(r["config"])} for r in ours] == \
        [{**r, "config": _without_tokens(r["config"])} for r in expected]


def _without_tokens(config: dict[str, object]) -> dict[str, object]:
    """Freshly minted tokens differ between two runs; the rest of each secret rule must not."""
    text = json.dumps(config)
    return json.loads(re.sub(r'"proxy_value": "(?!old-)[^"]+"', '"proxy_value": "MINTED"', text))
