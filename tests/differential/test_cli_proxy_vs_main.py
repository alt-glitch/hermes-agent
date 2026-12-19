"""`hermes proxy`, `proxy providers`, `proxy status` and `proxy start`'s refusals, run by both programs on
the same generated homes, against the stand-in provider endpoints of `test_model_auth_vs_main` (the
`sitecustomize.py` shim moves only the destination of each request).

`proxy status` resolves each login as a forwarded request would: a Nous login whose token is due is
refreshed (one POST to the Portal, the rotated pair stored), a refused refresh is reported as
"credentials need attention", and the xAI pool is loaded the way `main`'s `load_pool` loads it.
Compared: stdout, stderr, exit code, the resulting `auth.json` (modulo clock fields and new row ids)
and every request each program sent (`test_model_auth_logins_vs_main.both`). The printed bearer
deadline is a wall-clock stamp; it is compared as its shape.
"""

import re
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from main_tree import requires_main
from test_model_auth_logins_vs_main import GRANTED, both, nous_stand_in, ok, run_plain, xai_stand_in
from test_model_auth_vs_main import StandIn, jwt, prepare

pytestmark = requires_main
# Not judged in these stores: two more clock readings (`last_auth_error.at`, a bench's `transient_at`), the
# store's per-row write counter (`row_version`, which `main` neither writes nor reads) and the use counter
# (`main` writes it, 0 included, into every row of a pool it saves; this store only into the rows it uses), as
# `test_model_recovery_vs_main.NOT_JUDGED`.
IGNORED = frozenset({"at", "transient_at", "row_version", "request_count"})
_DEADLINE = re.compile(r"\(bearer expires [^)]+\)")
INVOKE = "inference:invoke cloud_agents:manage"


def stamped(side: str, case: Path, argv: list[str], env: dict[str, str], stdin: str) -> tuple[str, str, int]:
    out, err, code = run_plain(side, case, argv, env, stdin)
    return _DEADLINE.sub("(bearer expires <time>)", out), err, code


def nous_login(token: str, **extra: object) -> dict[str, object]:
    return {
        "access_token": token,
        "refresh_token": "nous-rt-0",
        "client_id": "hermes-cli",
        "portal_base_url": "https://portal.nousresearch.com",
        "scope": INVOKE,
        "inference_base_url": "https://inference-api.nousresearch.com/v1",
        "token_type": "Bearer",
        "obtained_at": "2026-12-10T00:00:00+00:00",
        "expires_at": "2026-12-10T01:00:00+00:00",
        **extra,
    }


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat()


def store(**providers: object) -> dict[str, object]:
    return {"home/auth.json": {"version": 1, "providers": providers}}


FORMS = (["proxy"], ["proxy", "providers"], ["proxy", "status"], ["proxy", "list"], ["proxy", "start"],
         ["proxy", "start", "--provider", "bogus"], ["proxy", "start", "--provider", "XAI"])


@pytest.mark.parametrize("argv", FORMS, ids=[" ".join(f) for f in FORMS])
def test_without_a_login(tmp_path: Path, argv: list[str]) -> None:
    prepare(tmp_path, {})
    both(tmp_path, argv, StandIn())


def live_login() -> dict[str, object]:
    now = time.time()
    live = jwt({"exp": int(now + 7200), "iat": int(now), "scope": INVOKE})
    return nous_login(live, expires_at=iso(now + 7200), agent_key=live, agent_key_expires_at=iso(now + 7200))


def test_nous_live_login(tmp_path: Path) -> None:
    prepare(tmp_path, store(nous=live_login()))
    both(tmp_path, ["proxy", "status"], nous_stand_in([GRANTED]), live=stamped, ignored=IGNORED)


def test_nous_due_login_is_refreshed(tmp_path: Path) -> None:
    now = time.time()
    stale = jwt({"exp": int(now - 10), "iat": int(now - 3600), "scope": INVOKE})
    prepare(tmp_path, store(nous=nous_login(stale)))
    sent = both(tmp_path, ["proxy", "status"], nous_stand_in([GRANTED]), live=stamped, ignored=IGNORED)
    assert [r[2] for r in sent[1]] == ["/api/oauth/token"]


@pytest.mark.parametrize("description", ["Refresh token expired", "Refresh token reused"])
def test_nous_refused_refresh(tmp_path: Path, description: str) -> None:
    """The login is cleared and the reason recorded in the store's own transaction (`main` 49ef0e9772).
    The login already carries its normalized `tls` block (see the next test for one that does not)."""
    now = time.time()
    stale = jwt({"exp": int(now - 10), "iat": int(now - 3600), "scope": INVOKE})
    prepare(tmp_path, store(nous=nous_login(stale, tls={"insecure": False, "ca_bundle": None})))
    refused = ok({"error": "invalid_grant", "error_description": description}, 400)
    both(tmp_path, ["proxy", "status"], nous_stand_in([refused]), live=stamped, ignored=IGNORED)


@pytest.mark.xfail(strict=True, reason="A refused Nous refresh outside a turn normalizes the login's tls block here "
                   "(model.credentials.login.nous.settle_login on every refusal); main's runtime resolve leaves the "
                   "login as it was. Model layer: reported to the lead in plans/cli-v1.md.")
def test_nous_refused_refresh_without_a_tls_block(tmp_path: Path) -> None:
    now = time.time()
    stale = jwt({"exp": int(now - 10), "iat": int(now - 3600), "scope": INVOKE})
    prepare(tmp_path, store(nous=nous_login(stale)))
    refused = ok({"error": "invalid_grant", "error_description": "Refresh token expired"}, 400)
    both(tmp_path, ["proxy", "status"], nous_stand_in([refused]), live=stamped, ignored=IGNORED)


def test_nous_portal_down(tmp_path: Path) -> None:
    now = time.time()
    stale = jwt({"exp": int(now - 10), "iat": int(now - 3600), "scope": INVOKE})
    prepare(tmp_path, store(nous=nous_login(stale)))
    both(tmp_path, ["proxy", "status"], StandIn(), live=stamped, ignored=IGNORED)


def test_nous_access_token_only(tmp_path: Path) -> None:
    """No refresh token and no agent key: not a login the proxy can use."""
    now = time.time()
    live = jwt({"exp": int(now + 7200), "iat": int(now), "scope": INVOKE})
    prepare(tmp_path, store(nous=nous_login(live, refresh_token=None)))
    both(tmp_path, ["proxy", "status"], StandIn(), live=stamped, ignored=IGNORED)
    both(tmp_path, ["proxy", "start"], StandIn(), ignored=IGNORED)


def test_profile_borrows_the_root_login(tmp_path: Path) -> None:
    """A named profile without its own Nous login uses the root's (`main` 4acad5db4f)."""
    prepare(tmp_path, {**store(nous=live_login()),
                       "home/profiles/work/config.yaml": "model:\n  provider: nous\n"})
    both(tmp_path, ["-p", "work", "proxy", "status"], nous_stand_in([GRANTED]), live=stamped, ignored=IGNORED)
    for side in ("main", "new"):   # the rotated pair lands in the root's store, not the profile's
        assert not (tmp_path / side / "home" / "profiles" / "work" / "auth.json").exists()


def test_xai_login(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, ["auth", "add", "xai-oauth", "--no-browser"], xai_stand_in(), ignored=IGNORED)
    both(tmp_path, ["proxy", "status"], StandIn(), live=stamped, ignored=IGNORED)


def test_xai_rows_all_benched(tmp_path: Path) -> None:
    now = time.time()   # read per test: a run hours long must not let the seeded cooldown lapse
    token = jwt({"exp": int(now + 21600), "email": "grok@example.com"})
    row = {"id": "aaa001", "label": "grok", "auth_type": "oauth", "priority": 0, "source": "manual:xai_pkce",
           "access_token": token, "refresh_token": "x-rt-1", "base_url": "https://cli-chat-proxy.grok.com/v1",
           "last_status": "exhausted", "last_status_at": now, "last_error_code": 429,
           "last_error_reset_at": now + 3600}
    prepare(tmp_path, {"home/auth.json": {"version": 1, "providers": {}, "credential_pool": {"xai-oauth": [row]}}})
    both(tmp_path, ["proxy", "status"], StandIn(), live=stamped, ignored=IGNORED)
    both(tmp_path, ["proxy", "start", "--provider", "xai"], StandIn(), ignored=IGNORED)



def test_xai_rows_whose_cooldowns_lapsed(tmp_path: Path) -> None:
    """Benches whose reset time has passed: `main`'s status picks a row and clears every lapsed bench in the
    store, the one it did not pick too (they read `ok` again); a bench still running stays."""
    now = time.time()
    token = jwt({"exp": int(now + 21600), "email": "grok@example.com"})
    row = {"id": "aaa001", "label": "grok", "auth_type": "oauth", "priority": 0, "source": "manual:xai_pkce",
           "access_token": token, "refresh_token": "x-rt-1", "base_url": "https://cli-chat-proxy.grok.com/v1",
           "last_status": "exhausted", "last_status_at": now - 7200, "last_error_code": 429,
           "last_error_reset_at": now - 60}
    rows = [row, {**row, "id": "aaa002", "label": "second", "priority": 1, "refresh_token": "x-rt-2"},
            {**row, "id": "aaa003", "label": "third", "priority": 2, "refresh_token": "x-rt-3",
             "last_error_reset_at": now + 3600}]
    prepare(tmp_path, {"home/auth.json": {"version": 1, "providers": {}, "credential_pool": {"xai-oauth": rows}}})
    both(tmp_path, ["proxy", "status"], StandIn(), live=stamped, ignored=IGNORED)
