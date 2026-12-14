"""RoomLink grants, catalogs and execution policies against `main`'s (gateway/hosted_room_peer.py,
gateway/hosted_room_execution_policy.py), byte for byte: a grant is signed by the member's install and outlives an
upgrade of either side, so each side must read the other's tokens and catalogs and refuse the same malformed ones.

Inputs are drawn from a seeded generator (the same every run, varied across fields) and sent to `main` in one batch.
"""

import base64
import hashlib
import json
import random
import stat
from pathlib import Path
from typing import Any

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.gateway.bots import grants

pytestmark = requires_baseline

MAIN = """
import json, os, sys
os.environ.pop("HERMES_DESKTOP", None)
from gateway.hosted_room_execution_policy import RoomExecutionPolicy
from gateway.hosted_room_peer import (GatewayRoomCatalog, HostedRoomPeerError, catalog_mapping, decode_room_grant,
                                      issue_room_grant, room_grant_hard_expiry, room_grant_matches_scope,
                                      room_grant_needs_dispatch_refresh, validate_room_link_url)

def attempt(run):
    try:
        return ["ok", run()]
    except (HostedRoomPeerError, ValueError) as error:
        return ["refused", type(error).__name__]

data = json.load(sys.stdin)
secret = bytes.fromhex(data["secret"])
out = {"policies": [attempt(lambda p=p: RoomExecutionPolicy.from_mapping(p).as_mapping()) for p in data["policies"]],
       "catalogs": [attempt(lambda c=c: catalog_mapping(
           installation_id=c["installation_id"], persistent_process=c["persistent"], endpoint=c["endpoint"],
           target_profile=c["policy"]["target_profile"], execution_policy=c["policy"])) for c in data["catalogs"]],
       "parsed": [attempt(lambda c=c: GatewayRoomCatalog.from_mapping(c).as_mapping()) for c in data["parsed"]],
       "urls": [attempt(lambda u=u: list(validate_room_link_url(u))) for u in data["urls"]],
       "issued": [attempt(lambda g=g: issue_room_grant(secret, **g)) for g in data["grants"]],
       "decoded": [attempt(lambda t=t, p=p, n=n: decode_room_grant(secret, t, permission=p, now=n))
                   for t, p, n in data["decode"]],
       "reads": [[room_grant_hard_expiry(t, now=n), room_grant_needs_dispatch_refresh(t, now=n),
                  room_grant_matches_scope(t, **s)] for t, n, s in data["reads"]]}
print(json.dumps(out))
"""

NAMES = ["default", "scribe", "work.bot", "a:b", "-bad", "", " spaced ", "x" * 128, "x" * 129, "ü"]
TOOLSETS = ["bot_room", "web", "terminal", "file", "bad name", "x" * 129]
MODES = ["manual", "smart", "off", "Manual", "yolo", ""]
ITERATIONS: list[Any] = [1, 90, (1 << 53) - 1, 1 << 53, 0, -1, True, "5"]
URLS: list[Any] = [
    "https://box.example/", "https://box.example/p/scribe", "http://127.0.0.1:8642", "http://localhost:1/",
    "http://api.localhost", "http://[::1]:9", "http://10.0.0.2", "ftp://box", "https://u:p@box", "https://box?x=1",
    "https://box#f", "https://box:99999", "", None, "https://"]
IDS = ["room-1", "member/1", "inst@a", "g:1", "", "-x", "x" * 256, "x" * 257, " padded "]
EPOCHS: list[Any] = [1, 7, 2**62, 0, -3, True]
SECRET = bytes(range(32))


def _policy(profile: str, toolsets: list[str], mode: str, iterations: Any) -> dict[str, Any]:
    """A policy as a gateway would advertise it, digest computed over the fields as drawn."""
    unsigned = {"version": 1, "target_profile": profile, "enabled_toolsets": toolsets, "approval_mode": mode,
                "max_iterations": iterations}
    try:
        digest = hashlib.sha256(json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    except TypeError:
        digest = "0" * 64
    return {**unsigned, "policy_digest": digest}


def _attempt(run: Any) -> list[Any]:
    try:
        return ["ok", run()]
    except grants.GrantError:
        return ["refused", "HostedRoomPeerError"]


def _draw_policy(rng: random.Random) -> dict[str, Any]:
    toolsets = rng.sample(TOOLSETS, rng.randint(0, 3))
    if rng.random() < 0.7:
        toolsets = sorted({*toolsets, "bot_room"})
    return _policy(rng.choice(NAMES), toolsets, rng.choice(MODES), rng.choice(ITERATIONS))


def _draw_good_policy(rng: random.Random) -> dict[str, Any]:
    return grants.ExecutionPolicy.of(rng.choice(["default", "scribe", "work.bot"]),
                                     rng.sample(["web", "terminal", "file"], rng.randint(0, 3)),
                                     rng.choice(["manual", "smart", "off"]), rng.choice([1, 90, 400])).mapping()


def _draw_grant(rng: random.Random) -> dict[str, Any]:
    """Mostly valid grants (so tokens exist to cross-check), each field sometimes out of bounds."""
    good = rng.random() < 0.5

    def pick(valid: list[Any], every: list[Any]) -> Any:
        return rng.choice(valid if good else every)

    return {
        **{k: pick(IDS[:4], IDS) for k in ("grant_id", "room_id", "home_install_id", "authority_gateway_id",
                                           "member_id", "target_install_id", "target_profile")},
        "authority_epoch": pick(EPOCHS[:3], EPOCHS),
        "execution_policy_digest": pick(["a" * 64], ["a" * 64, "A" * 64, "a" * 63, ""]),
        "issued_at": rng.choice([1_700_000_000.0, 1_700_000_000.5]),
        "ttl_seconds": pick([3600, 86400], [3600, 86400, 86401, 0, 0.5]),
        "status_ttl_seconds": pick([None, 30 * 86400], [None, 3600, 30 * 86400, 30 * 86400 + 1, 10]),
        "permissions": pick([["approve", "dispatch", "status", "stop"], ["status"]],
                            [["approve", "dispatch", "status", "stop"], ["status"], ["stop", "status"], [], ["root"]])}


def _ours_issue(g: dict[str, Any]) -> str:
    seat = grants.Seat(**{k: g[k] for k in ("room_id", "home_install_id", "authority_gateway_id", "authority_epoch",
                                            "member_id", "target_install_id", "target_profile")})
    return grants.issue(SECRET, seat, grant_id=g["grant_id"], policy_digest=g["execution_policy_digest"],
                        issued_at=g["issued_at"], ttl=g["ttl_seconds"], status_ttl=g["status_ttl_seconds"],
                        permissions=g["permissions"])


def _tamper(token: str) -> list[str]:
    head, _, tail = token.partition(".")
    claims = json.loads(base64.urlsafe_b64decode(head + "=" * (-len(head) % 4)))
    forged = base64.urlsafe_b64encode(json.dumps({**claims, "room_id": "other"}).encode()).rstrip(b"=").decode()
    return [token, f"{forged}.{tail}", head, token + "x", "", "a.b.c", "!!!.???"]


def test_grants_catalogs_and_policies_as_main() -> None:
    rng = random.Random(20261214)
    policies = [_draw_policy(rng) for _ in range(60)]
    good = [_draw_good_policy(rng) for _ in range(12)]
    catalog_inputs = [(rng.choice(IDS), rng.random() < 0.5, rng.choice(URLS)) for _ in range(12)]
    drawn = [_draw_grant(rng) for _ in range(80)]
    catalogs = [{"installation_id": inst, "persistent": persistent, "endpoint": grants.endpoint(url),
                 "policy": policy} for (inst, persistent, url), policy in zip(catalog_inputs, good, strict=True)]
    ours_catalogs = [_attempt(lambda c=c: grants.Catalog.of(
        str(c["installation_id"]), grants.ExecutionPolicy.parse(c["policy"]), dict(c["endpoint"]),
        persistent_process=bool(c["persistent"])).mapping()) for c in catalogs]
    # Catalogs to parse: the valid ones, and each with one field changed (its digest no longer matches).
    parsed = [c[1] for c in ours_catalogs if c[0] == "ok"]
    parsed += [{**c, "text": not c["text"]} for c in parsed] + [{**c, "extra": 1} for c in parsed[:2]]
    issued = [_attempt(lambda g=g: _ours_issue(g)) for g in drawn]
    tokens = [t[1] for t in issued if t[0] == "ok"]
    decode = [[t, p, n] for token in tokens[:8] for t in _tamper(token)
              for p in ("dispatch", "status")
              for n in (1_699_999_960.0, 1_699_999_980.0, 1_700_000_100.0, 1_700_003_700.0, 1_700_100_000.0)]
    scope = {"room_id": "room-1", "member_id": "member/1", "home_install_id": "inst@a",
             "authority_gateway_id": "inst@a", "authority_epoch": 7}
    reads = [[t, 1_700_000_000.0, scope] for token in tokens[:8] for t in _tamper(token)]
    urls = ["https://box.example/", "https://box.example/p/scribe", "http://127.0.0.1:8642", "http://localhost:1/",
            "http://api.localhost", "http://[::1]:9", "http://10.0.0.2", "ftp://box", "https://u:p@box",
            "https://box?x=1", "https://box#f", "https://box:99999", "", "https://"]
    main = run_baseline(MAIN, {"secret": SECRET.hex(), "policies": policies, "catalogs": catalogs, "parsed": parsed,
                               "urls": urls, "grants": drawn, "decode": decode, "reads": reads})

    assert [_attempt(lambda p=p: grants.ExecutionPolicy.parse(p).mapping()) for p in policies] == [
        ["refused", "HostedRoomPeerError"] if r[0] == "refused" else r for r in main["policies"]]
    assert ours_catalogs == [["refused", "HostedRoomPeerError"] if r[0] == "refused" else r for r in main["catalogs"]]
    assert [_attempt(lambda c=c: grants.Catalog.parse(c).mapping()) for c in parsed] == [
        ["refused", "HostedRoomPeerError"] if r[0] == "refused" else r for r in main["parsed"]]
    assert [_attempt(lambda u=u: list(grants.link_url(u))) for u in urls] == [
        ["refused", "HostedRoomPeerError"] if r[0] == "refused" else r for r in main["urls"]]
    # The same tokens, byte for byte, and the same refusals.
    assert issued == [["refused", "HostedRoomPeerError"] if r[0] == "refused" else r for r in main["issued"]]
    assert [_attempt(lambda t=t, p=p, n=n: grants.decode(SECRET, t, p, n)) for t, p, n in decode] == [
        ["refused", "HostedRoomPeerError"] if r[0] == "refused" else r for r in main["decoded"]]
    assert [[grants.hard_expiry(t, n), grants.needs_refresh(t, n), grants.matches_seat(t, **s)]
            for t, n, s in reads] == main["reads"]
    # Enough of each kind actually happened.
    assert sum(r[0] == "ok" for r in main["issued"]) >= 3 and sum(r[0] == "ok" for r in main["decoded"]) >= 3
    assert sum(r[0] == "ok" for r in main["policies"]) >= 1


MAIN_FILES = """
import json, sys
from pathlib import Path
from gateway.hosted_room_peer import gateway_room_grant_secret, gateway_room_grant_secret_available
from hermes_cli.install_identity import read_or_create_install_id
out = []
for root in json.load(sys.stdin):
    path = Path(root)
    available = gateway_room_grant_secret_available(path)
    out.append([available, read_or_create_install_id(path), gateway_room_grant_secret(path).hex()])
print(json.dumps(out))
"""


def test_an_install_keeps_its_identity_and_signing_key_across_main_and_the_rewrite(tmp_path: Path) -> None:
    """An upgraded install answers for the grants main minted, and a downgraded one for the rewrite's: both read the
    same `install_id` and `.room-link-grant-secret`, and derive the same signing key from it."""
    ours, theirs, odd = tmp_path / "ours", tmp_path / "theirs", tmp_path / "odd"
    assert grants.secret(ours, create=False) is None and not (ours / grants.SECRET_FILE).exists()
    mine = (grants.install_identity(ours), grants.secret(ours, create=True))
    odd.mkdir()
    (odd / "install_id").write_text("not an id\n")
    first = run_baseline(MAIN_FILES, [str(ours), str(theirs)])
    assert first[0][1:] == [mine[0].removeprefix("install:"), mine[1].hex()]
    assert first[0][0] is True
    assert (grants.install_identity(theirs), grants.secret(theirs, create=False)) == (
        f"install:{first[1][1]}", bytes.fromhex(first[1][2]))
    # A malformed id file is minted over, on both sides alike.
    minted = grants.install_identity(odd)
    assert minted is not None and run_baseline(MAIN_FILES, [str(odd)])[0][1] == minted.removeprefix("install:")
    assert stat.S_IMODE((ours / grants.SECRET_FILE).stat().st_mode) == 0o600


MAIN_POLICY = """
import json, sys
from gateway.hosted_room_execution_policy import execution_policy_mapping
print(json.dumps([execution_policy_mapping(target_profile=p, config=c) for p, c in json.load(sys.stdin)]))
"""

MODES_IN_CONFIG: list[Any] = ["manual", "smart", "off", "Smart ", False, True, "auto", "", None, 3]
TURNS_IN_CONFIG: list[Any] = [None, 90, "90", " 12 ", "7.9", 0, -1, "-1", "unlimited", "INF", "∞", "nonsense", True,
                              [1], 1.5, 2**60, "1e3"]


def test_a_served_profile_s_policy_as_main() -> None:
    """The approval mode and turn cap a remote member turn runs under, from the profile's config as main reads it
    (YAML's bare `off` is False; unknown modes are manual; every "unlimited" spelling), sealed by the same digest.
    The toolsets are main's own answer for the API server platform, fed back."""
    rng = random.Random(7)
    cases: list[tuple[str, dict[str, Any]]] = []
    for mode in MODES_IN_CONFIG:
        for turns in TURNS_IN_CONFIG:
            config: dict[str, Any] = {}
            if mode is not None:
                config["approvals"] = {"mode": mode}
            if turns is not None or rng.random() < 0.3:
                config["agent"] = {"max_turns": turns}
            cases.append((rng.choice(["default", "scribe"]), config))
    main = run_baseline(MAIN_POLICY, cases)
    assert [grants.policy_for(p, [t for t in m["enabled_toolsets"] if t != "bot_room"],
                              approvals_mode=c.get("approvals", {}).get("mode"),
                              max_turns=c.get("agent", {}).get("max_turns")).mapping()
            for (p, c), m in zip(cases, main, strict=True)] == main
    assert {m["approval_mode"] for m in main} == {"manual", "smart", "off"}


MAIN_ENDPOINT = """
import json, os, sys
from pathlib import Path
from agent.secret_scope import reset_multiplex_context, set_multiplex_context
from gateway import hosted_room_peer
cases = json.load(sys.stdin)
out = []
for case in cases:
    root = Path(case["root_dir"])
    for name, url in (("", case["root"]), *((f"profiles/{case['profile']}", case["own"]),)):
        home = root / name if name else root
        home.mkdir(parents=True, exist_ok=True)
        text = f"gateway:\\n  room_link_url: {json.dumps(url)}\\n" if url is not None else ""
        (home / "config.yaml").write_text(text)
    os.environ["HERMES_HOME"] = str(root)
    if case["override"] is None:
        os.environ.pop("HERMES_ROOM_LINK_URL", None)
    else:
        os.environ["HERMES_ROOM_LINK_URL"] = case["override"]
    hosted_room_peer._room_link_url_from_config.cache_clear()
    token = set_multiplex_context(case["multiplexed"])
    try:
        out.append(hosted_room_peer.served_room_link_endpoint(case["profile"]))
    finally:
        reset_multiplex_context(token)
print(json.dumps(out))
"""


def test_the_endpoint_a_served_profile_advertises_as_main(tmp_path: Path) -> None:
    """Which RoomLink URL a catalog advertises for the default profile and for a named one: its own setting, the
    override, the multiplexed listener's /p/<profile> mirror, nothing for a single-profile gateway (bb18fc3f10)."""
    urls: list[str | None] = [None, "https://box.example", "http://127.0.0.1:8642/", "http://10.0.0.5", ""]
    cases = [{"root_dir": str(tmp_path / f"h{i}"), "profile": profile, "own": own, "root": root,
              "override": override, "multiplexed": multiplexed}
             for i, (profile, own, root, override, multiplexed) in enumerate(
                 (p, o, r, v, m) for p in ("default", "scribe") for o in urls for r in urls[:3]
                 for v in (None, "https://lan.example/") for m in (False, True))]
    for case in cases:   # the default profile's own setting is the root's
        if case["profile"] == "default":
            case["own"] = case["root"]
    main = run_baseline(MAIN_ENDPOINT, cases)
    assert [grants.served_endpoint(c["profile"], own=c["own"], root=c["root"], override=c["override"],
                                   multiplexed=c["multiplexed"]) for c in cases] == main
    assert {m["available"] for m in main} == {True, False}
