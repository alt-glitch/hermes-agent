"""A named profile reads the root's sign-ins: the same prepared root and profile stores, through `main`
and through the rewrite, must resolve the same key, refresh a borrowed grant into the same file with
the same one POST, and list, reset, add, remove and log out with the same words and the same two
`auth.json` files afterwards.

Each side gets `<case>/<side>/root` (the root home, `profiles/work` below it, the profile the commands
run in through `HERMES_HOME`) and `<case>/<side>/user` (`HOME`). Commands run as in
`test_model_auth_vs_main` (its stand-in and its network shim, so no real provider is contacted), and
both stores are compared as data with the same justified masks (`clean`): minted row ids, clock
stamps, null fields.

`main`'s resolution and refresh run through its own functions in its own interpreter
(`resolve_runtime_provider`, which refreshes a due login before answering); the rewrite's through
`resolve(..., auth=AuthStore.at(profile).read())` and `credentials.refresh` with a transport that sends
to the same stand-in. Refresh results are compared on the pair each place holds (the login, every pool
row) in each file, plus the POSTs, since the two programs stamp different bookkeeping on a refreshed row
even without a profile (`last_status: "ok"`, a seeded `base_url`).
"""

import base64
import dataclasses
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from main_tree import CHECKOUT, environment, venv
from test_model_auth_vs_main import (
    CAPTURE,
    NEW,
    StandIn,
    clean,
    network,
    requires_main,
    row,
    same_but_clock,
    scrub,
    statuses,
    write,
)
from test_model_auth_vs_main import SCENARIOS as PLAIN_SCENARIOS

from hermes.model import RouteRequest, resolve
from hermes.model.credentials import AuthStore, TokenRequest, credential_for, refresh, urllib_post

pytestmark = requires_main
NOW = time.time()


def jwt(claims: dict[str, Any]) -> str:
    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


def codex_token(exp: float) -> str:
    return jwt({"exp": int(exp), "email": "me@example.com",
                "https://api.openai.com/auth": {"chatgpt_account_id": "acct", "chatgpt_user_id": "u1"}})


PKCE_EXPIRY = int(NOW * 1000) + 3600_000
LIVE, STALE, FRESH = codex_token(NOW + 86400), codex_token(NOW - 60), codex_token(NOW + 7200)


def codex_store(access: str) -> dict[str, Any]:
    return {
        "version": 1,
        "active_provider": "openai-codex",
        "providers": {"openai-codex": {"tokens": {"access_token": access, "refresh_token": "rt-codex-1"},
                                       "auth_mode": "chatgpt", "last_refresh": "2026-12-01T00:00:00Z"}},
        "credential_pool": {"openai-codex": [{"id": "dc0001", "label": "me@example.com", "auth_type": "oauth",
                                              "priority": 0, "source": "device_code", "access_token": access,
                                              "refresh_token": "rt-codex-1", "request_count": 0}]},
    }


def with_rows(document: dict[str, Any], provider: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {**document, "credential_pool": {**document.get("credential_pool", {}), provider: rows}}


DEEPSEEK = [row("bbb001", "deep", access_token="sk-deepseek-root-0001", base_url="https://api.deepseek.com/v1")]
ROOT_KEYS = with_rows(statuses(), "deepseek", DEEPSEEK)
PROFILE_OWN = {"version": 1, "credential_pool": {"openrouter": [row("cc0001", "mine", access_token="sk-or-mine-0001")]}}
SCENARIO_STORES = {name: files.get("home/auth.json", {}) for name, (files, _) in PLAIN_SCENARIOS.items()}
ANTHROPIC_ROOT = with_rows(ROOT_KEYS, "anthropic", [
    row("aaa001", "console", access_token="sk-ant-api03-root-key-0001", base_url="https://api.anthropic.com")])


# Homes -----------------------------------------------------------------------------------------


def places(case: Path, side: str) -> tuple[Path, Path, Path]:
    root = case / side / "root"
    return root, root / "profiles" / "work", case / side / "user"


def prepare(case: Path, files: dict[str, Any]) -> None:
    """`root/<rel>`, `profile/<rel>` and `user/<rel>` keys, the same on both sides."""
    for side in ("main", "new"):
        root, profile, user = places(case, side)
        for folder in (profile, user):
            folder.mkdir(parents=True, exist_ok=True)
        for rel, data in files.items():
            head, _, tail = rel.partition("/")
            write({"root": root, "profile": profile, "user": user}[head] / tail, data)


def launch(side: str, case: Path, command: list[str], env: dict[str, str]) -> tuple[list[str], dict[str, str], Path]:
    _, profile, user = places(case, side)
    base = dict(CAPTURE, HOME=str(user), **env)
    shim = base.pop("_SHIM", "")
    base["HERMES_HOME"] = str(profile)
    base["HERMES_SHARED_AUTH_DIR"] = str(case / side / "shared")
    if side == "new":
        base["PYTHONPATH"] = shim
        return command, base, case / side
    found = environment()
    base.update({k: found[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    base["PYTHONPATH"] = ":".join(p for p in (shim, base["PYTHONPATH"]) if p)
    assert CHECKOUT is not None
    return command, base, CHECKOUT


def stores(case: Path, side: str) -> dict[str, Any]:
    """Both files, cleaned; an empty `providers` object reads as an absent one in both programs (`main`
    rewrites the root's file with one after a merge that changed nothing the rewrite would write)."""
    root, profile, _ = places(case, side)
    out = {}
    for name, home in (("root", root), ("profile", profile)):
        path = home / "auth.json"
        document = clean(json.loads(path.read_text().replace(str(case / side), "<case>"))) if path.exists() else None
        if isinstance(document, dict) and document.get("providers") == {}:
            del document["providers"]
        out[name] = document
    return out


def compare(case: Path, argv: list[str], *, env: dict[str, str] | None = None, stdin: str = "") -> None:
    with StandIn().running() as server:
        full = {**network(case, server), **(env or {})}
        got = {}
        for side, program in (("main", str(main_hermes())), ("new", str(NEW))):
            command, environ, cwd = launch(side, case, [program, *argv], full)
            done = subprocess.run(command, env=environ, cwd=cwd, input=stdin, capture_output=True, text=True,
                                  timeout=180, check=False)
            got[side] = (done.stdout, done.stderr, done.returncode)
    for index, name in enumerate(("stdout", "stderr")):
        ours, theirs = scrub(got["new"][index], case, "new"), scrub(got["main"][index], case, "main")
        assert ours == theirs or same_but_clock(ours, theirs), f"{argv} {name}"
    assert got["new"][2] == got["main"][2], f"{argv} exit code"
    assert stores(case, "new") == stores(case, "main"), f"{argv} auth.json"


def main_hermes() -> Path:
    return venv() / "bin" / "hermes"


# `hermes auth` in a profile -----------------------------------------------------------------------


SCENARIOS: dict[str, tuple[dict[str, Any], list[list[str]]]] = {
    "the root's keys": ({"root/auth.json": ROOT_KEYS}, [
        ["auth", "list"],
        ["auth", "list", "openrouter"],
        ["auth", "status", "openrouter"],
        ["auth", "reset", "openrouter", "limited"],     # the profile takes its own copy, as main writes it
        ["auth", "list"],
        ["auth", "list", "deepseek"],
    ]),
    "the profile's own rows shadow the root's": ({"root/auth.json": ROOT_KEYS, "profile/auth.json": PROFILE_OWN}, [
        ["auth", "list"],
        ["auth", "list", "openrouter"],
        ["auth", "remove", "openrouter", "1"],          # its last own row: the root's show through again
        ["auth", "list", "openrouter"],
    ]),
    "add and remove beside borrowed keys": ({"root/auth.json": ANTHROPIC_ROOT}, [
        ["auth", "add", "openrouter", "--api-key", "sk-or-added-key-0009", "--label", "added"],
        ["auth", "list", "openrouter"],
        ["auth", "remove", "deepseek", "1"],
        ["auth", "list"],
        ["auth", "add", "anthropic", "--type", "api-key", "--api-key", "sk-ant-api03-profile-key-0002"],
        ["auth", "list", "anthropic"],
    ]),
    "the root's Codex login": ({"root/auth.json": codex_store(LIVE),
                                "root/config.yaml": "model:\n  provider: openai-codex\n  default: gpt-5\n"}, [
        ["auth", "list"],
        ["auth", "status", "openai-codex"],
        ["auth", "list", "openai-codex"],
        ["auth", "reset", "openai-codex"],
        ["logout", "--provider", "openai-codex"],       # the root's login stays (main 214291fce7)
        ["auth", "status", "openai-codex"],
        ["auth", "list"],
    ]),
    "environment keys beside borrowed rows": ({"root/auth.json": ANTHROPIC_ROOT, "profile/.env": (
        "OPENROUTER_API_KEY=sk-or-profile-env-0003\nANTHROPIC_API_KEY=sk-ant-api03-profile-env-0004\n")}, [
        ["auth", "list", "anthropic"],                  # seeded beside the root's single-use rows, never stored
        ["auth", "list", "openrouter"],                 # seeded into the profile's own copy
        ["auth", "list"],
    ]),
    "a borrowed Codex row removed": ({"root/auth.json": codex_store(LIVE)}, [
        ["auth", "remove", "openai-codex", "1"],
        ["auth", "list"],
    ]),
    "the root's Anthropic sign-in": ({"root/auth.json": with_rows({"version": 1}, "anthropic", [
        {"id": "aaa001", "label": "hermes_pkce", "auth_type": "oauth", "priority": 0, "source": "hermes_pkce",
         "access_token": "sk-ant-oat01-root-pkce", "refresh_token": "sk-ant-ort01-root", "expires_at_ms": PKCE_EXPIRY,
         "request_count": 0}]),
        "root/.anthropic_oauth.json": {"accessToken": "sk-ant-oat01-root-pkce", "refreshToken": "sk-ant-ort01-root",
                                       "expiresAt": PKCE_EXPIRY}}, [
        ["auth", "list", "anthropic"],                  # the root's row, never pruned for the profile's missing file
        ["auth", "status", "anthropic"],
        ["auth", "list"],
    ]),
    "the root's Nous login": ({"root/auth.json": SCENARIO_STORES["nous"]}, [
        ["auth", "list"],
        ["logout"],
        ["auth", "list", "nous"],
    ]),
}


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_auth_commands_in_a_profile_match_main(scenario: str, tmp_path: Path) -> None:
    files, commands = SCENARIOS[scenario]
    prepare(tmp_path, files)
    for argv in commands:
        compare(tmp_path, argv)


# Resolution and refresh ---------------------------------------------------------------------------


MAIN_RESOLVE = """
import json, sys
from hermes_cli.runtime_provider import resolve_runtime_provider
out = {}
for provider in sys.argv[1].split(","):
    try:
        found = resolve_runtime_provider(requested=provider)
        out[provider] = found.get("api_key") or ""
    except Exception as error:
        out[provider] = "error"
print(json.dumps(out))
"""


def main_python(case: Path, code: str, args: list[str], env: dict[str, str]) -> Any:
    command, environ, cwd = launch("main", case, [str(venv() / "bin" / "python"), "-c", code, *args], env)
    done = subprocess.run(command, env=environ, cwd=cwd, capture_output=True, text=True, timeout=180, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def new_keys(case: Path, providers: list[str], env: dict[str, str]) -> dict[str, str]:
    _, profile, _ = places(case, "new")
    snapshot = AuthStore.at(profile).read()
    out = {}
    for provider in providers:
        try:
            route = resolve(RouteRequest(provider=provider, model="m"), env, auth=snapshot)
        except Exception:
            out[provider] = "error"
            continue
        out[provider] = route.api_key.reveal()
    return out


RESOLVE: dict[str, tuple[dict[str, Any], dict[str, str], list[str]]] = {
    "borrowed pools and login": ({"root/auth.json": with_rows(ROOT_KEYS, "openai-codex",
                                                              codex_store(LIVE)["credential_pool"]["openai-codex"])
                                  | {"providers": codex_store(LIVE)["providers"]}},
                                 {}, ["openrouter", "deepseek", "openai-codex"]),
    "the profile's rows win": ({"root/auth.json": ROOT_KEYS, "profile/auth.json": PROFILE_OWN}, {},
                               ["openrouter", "deepseek"]),
    "an environment key beside borrowed rows": ({"root/auth.json": ROOT_KEYS},
                                                {"DEEPSEEK_API_KEY": "sk-deepseek-env-0002"}, ["deepseek"]),
}


@pytest.mark.parametrize("case_name", sorted(RESOLVE))
def test_a_profile_resolves_the_root_credentials_as_main(case_name: str, tmp_path: Path) -> None:
    files, env, providers = RESOLVE[case_name]
    prepare(tmp_path, files)
    seen_main = main_python(tmp_path, MAIN_RESOLVE, [",".join(providers)], {**env, "PATH": CAPTURE["PATH"]})
    assert new_keys(tmp_path, providers, env) == seen_main


def pairs(document: Any) -> dict[str, Any]:
    """Every place a pair is held: the logins and the pool rows (by id)."""
    if document is None:
        return {}
    out: dict[str, Any] = {}
    for provider, state in (document.get("providers") or {}).items():
        tokens = state.get("tokens") if isinstance(state.get("tokens"), dict) else state
        out[f"providers.{provider}"] = (tokens.get("access_token"), tokens.get("refresh_token"))
    for provider, rows in (document.get("credential_pool") or {}).items():
        for item in rows:
            out[f"{provider}/{item.get('id')}"] = (item.get("access_token"), item.get("refresh_token"))
    return out


def held_pairs(case: Path, side: str) -> dict[str, Any]:
    root, profile, _ = places(case, side)
    return {name: pairs(json.loads((home / "auth.json").read_text())) if (home / "auth.json").exists() else None
            for name, home in (("root", root), ("profile", profile))}


def codex_reply(method: str, headers: dict[str, str], body: bytes) -> tuple[int, dict[str, str], bytes]:
    return 200, {}, json.dumps({"access_token": FRESH, "refresh_token": "rt-codex-2", "id_token": "x"}).encode()


REFRESH: dict[str, dict[str, Any]] = {
    "the root's login and its mirror row": {"root/auth.json": codex_store(STALE)},
    "the root's added account": {"root/auth.json": with_rows(
        {"version": 1}, "openai-codex",
        [{"id": "aaa001", "label": "added", "auth_type": "oauth", "priority": 0, "source": "manual:device_code",
          "access_token": STALE, "refresh_token": "rt-codex-1", "base_url": "https://chatgpt.com/backend-api/codex"}])},
}


@pytest.mark.parametrize("case_name", sorted(REFRESH))
def test_a_profile_refreshes_a_borrowed_grant_into_the_root_as_main(case_name: str, tmp_path: Path) -> None:
    prepare(tmp_path, REFRESH[case_name])
    server = StandIn()
    server.routes[("auth.openai.com", "/oauth/token")] = codex_reply
    with server.running():
        env = {**network(tmp_path, server), "PATH": CAPTURE["PATH"]}
        seen_main = main_python(tmp_path, MAIN_RESOLVE, ["openai-codex"], env)
        main_posts = [(h, p, b) for (_, h, p, _, b) in server.seen]
        server.seen.clear()

        def post(request: TokenRequest) -> Any:
            moved = server.url + request.url.split("auth.openai.com", 1)[1]
            sent = dataclasses.replace(request, url=moved, headers=(*request.headers, ("X-Original-Host",
                                                                                     "auth.openai.com")))
            return urllib_post(sent)

        _, profile, _ = places(tmp_path, "new")
        store = AuthStore.at(profile)
        found = credential_for(store, "openai-codex", resolve(RouteRequest(provider="openai-codex", model="m"), {},
                                                               auth=store.read()).endpoint, {})
        assert found is not None and found.grant is not None and found.refresh_due
        renewed = refresh(store, found.grant, post)
        new_posts = [(h, p, b) for (_, h, p, _, b) in server.seen]
    assert renewed.access_token == seen_main["openai-codex"] == FRESH
    assert new_posts == main_posts and len(main_posts) == 1
    assert held_pairs(tmp_path, "new") == held_pairs(tmp_path, "main")


if os.environ.get("HERMES_PROFILE_DIFF_DEBUG"):  # print both sides of one command while developing

    def test_debug(tmp_path: Path) -> None:
        name, argv = os.environ["HERMES_PROFILE_DIFF_DEBUG"].split(":", 1)
        prepare(tmp_path, SCENARIOS[name][0])
        with StandIn().running() as server:
            for side, program in (("main", str(main_hermes())), ("new", str(NEW))):
                command, environ, cwd = launch(side, tmp_path, [program, *argv.split()], network(tmp_path, server))
                done = subprocess.run(command, env=environ, cwd=cwd, capture_output=True, text=True, check=False)
                print(side, done.stdout, done.stderr, done.returncode)
        print(json.dumps({s: stores(tmp_path, s) for s in ("main", "new")}, indent=1))


MAIN_BENCH = """
import json
from agent.credential_pool import load_pool
for provider in ("openrouter", "anthropic"):
    pool = load_pool(provider)
    first = pool.select()
    pool.mark_exhausted_and_rotate(status_code=429, credential_id=first.id)
print(json.dumps({}))
"""


def benches(case: Path, side: str) -> dict[str, Any]:
    """Which file holds which rows of each pool, and each row's status."""
    root, profile, _ = places(case, side)
    out: dict[str, Any] = {}
    for name, home in (("root", root), ("profile", profile)):
        path = home / "auth.json"
        pools = json.loads(path.read_text()).get("credential_pool", {}) if path.exists() else {}
        out[name] = {p: [(r["id"], r["source"], r.get("last_status")) for r in rows]
                     for p, rows in pools.items() if rows}
    return out


def test_a_profile_benches_a_borrowed_key_where_main_does(tmp_path: Path) -> None:
    """A rate-limited key the profile borrows: an OpenRouter key's bench lands in the profile's own copy
    of the root's rows, an Anthropic key's (a single-use provider) in the root's row itself."""
    from hermes.core.endpoint import Endpoint
    from hermes.model.credentials import Failure, Pool

    prepare(tmp_path, {"root/auth.json": with_rows(ANTHROPIC_ROOT, "anthropic", [
        row("aaa001", "console", access_token="sk-ant-api03-root-key-0001", base_url="https://api.anthropic.com"),
        row("aaa002", "second", priority=1, access_token="sk-ant-api03-root-key-0002",
            base_url="https://api.anthropic.com")])})
    main_python(tmp_path, MAIN_BENCH, [], {"PATH": CAPTURE["PATH"]})
    _, profile, _ = places(tmp_path, "new")
    store = AuthStore.at(profile)
    for provider, url in (("openrouter", "https://openrouter.ai/api/v1"), ("anthropic", "https://api.anthropic.com")):
        with Pool(store, provider, {}) as pool:
            picked = pool.select(Endpoint.parse(url))
            assert picked is not None
            pool.mark(picked.id, Failure(429))
    assert benches(tmp_path, "new") == benches(tmp_path, "main")
