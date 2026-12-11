"""OAUTH-SINGLE-USE-REFRESH across profiles: a grant two named profiles borrow from the root's
`auth.json` reaches the token endpoint at most once per refresh token, however processes of different
profiles (and the root's own) race to refresh it, and the rotated pair lands in the root's store, never
in a profile's (formal/oauth_refresh: AtMostOnePost, with the profile's lock taken before the root's,
`main`'s order; `main` #48415, #100339).

Real worker processes run in `<root>/profiles/a`, `<root>/profiles/b` or the root itself, and refresh
one grant the root holds, against the single-use stand-in token endpoint of
`test_model_credentials_refresh` (a reused refresh token gets a 401, and is counted). Hypothesis
generates the grant's shape (every place a grant lives), the workers (2 to 4) with their profile,
whether each forces a refresh and where each is SIGKILLed, whether they run at once, a transient fault
on the first request, and whether each profile has a store of its own (unrelated rows). Afterwards one
more refresh runs from profile `a`, then:

- no refresh token was POSTed twice;
- neither profile's store holds a refresh token (the grant was never copied out of the root);
- if any worker was killed holding an intent, the root's grant says sign in again; otherwise it holds
  the pair the endpoint accepts now.

The `@example` is the race `main` fixed in #100339: two profiles borrow the root's Codex login, the
first rotates it; had it saved the new pair in its own store, the second would POST the spent token.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.property.test_model_credentials_refresh import HTTP_POST, SHAPES, TokenServer, http_post, seed_home

from hermes.model.credentials import (
    AuthStore,
    GrantRef,
    GrantState,
    Places,
    RefreshUnavailable,
    SignInRequired,
    grant,
    refresh,
)

WORKER = HTTP_POST + """
import json, os, signal, sys
from pathlib import Path
from hermes.model.credentials import AuthStore, GrantRef, Places, RefreshUnavailable, SignInRequired, refresh
home, user, url = sys.argv[1], sys.argv[2], sys.argv[3]
plan, ref = json.loads(sys.argv[4]), GrantRef(*json.loads(sys.argv[5]))
send = http_post(url)
def post(request):
    if request.method == "GET":
        return send(request)
    if plan["die"] == "before_post":
        os.kill(os.getpid(), signal.SIGKILL)
    reply = send(request)
    if plan["die"] == "after_post":
        os.kill(os.getpid(), signal.SIGKILL)
    return reply
try:
    refresh(AuthStore.at(home), ref, post, force=plan["force"], places=Places(Path(home), Path(user), {}))
    print("ok")
except SignInRequired:
    print("sign_in_again")
except RefreshUnavailable:
    print("unavailable")
"""
OWN = {"version": 1, "credential_pool": {"openrouter": [
    {"id": "own001", "label": "mine", "auth_type": "api_key", "priority": 0, "source": "manual",
     "access_token": "sk-or-profile-own-0001"}]}}


def refresh_tokens(value: object) -> list[str]:
    """Every `refresh_token` value anywhere in a store."""
    if isinstance(value, dict):
        own = [v for k, v in value.items() if k == "refresh_token" and isinstance(v, str) and v]
        return own + [t for v in value.values() for t in refresh_tokens(v)]
    if isinstance(value, list):
        return [t for v in value for t in refresh_tokens(v)]
    return []


plans = st.lists(st.fixed_dictionaries({"die": st.sampled_from([None, None, "before_post", "after_post"]),
                                        "force": st.booleans(), "home": st.sampled_from(["a", "b", "a", "b", "root"])}),
                 min_size=2, max_size=4)


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(shape=st.sampled_from(sorted(SHAPES)), workers=plans, together=st.booleans(),
       fault=st.sampled_from([None, None, 429]), own=st.sampled_from([(), ("a",), ("a", "b")]))
@example(shape="codex", workers=[{"die": None, "force": False, "home": "a"}, {"die": None, "force": True, "home": "b"}],
         together=False, fault=None, own=())
def test_a_borrowed_grant_is_spent_at_most_once_across_profiles(
        shape: str, workers: list[dict[str, object]], together: bool, fault: int | None, own: tuple[str, ...]) -> None:
    with tempfile.TemporaryDirectory() as scratch, TokenServer().running() as server:
        root = Path(scratch) / "root"
        ref = seed_home(root, shape)          # the account home is `<scratch>/user`
        user = Path(scratch) / "user"
        homes = {"root": root, "a": root / "profiles" / "a", "b": root / "profiles" / "b"}
        for name in ("a", "b"):
            homes[name].mkdir(parents=True)
            if name in own:
                (homes[name] / "auth.json").write_text(json.dumps(OWN))
        server.faults = [fault] if fault else []
        argv = [[sys.executable, "-c", WORKER, str(homes[str(plan["home"])]), str(user), server.url,
                 json.dumps(plan), json.dumps([ref.provider, ref.row_id])] for plan in workers]
        if together:
            running = [subprocess.Popen(a, stdout=subprocess.DEVNULL) for a in argv]
            codes = [p.wait(60) for p in running]
        else:
            codes = [subprocess.run(a, stdout=subprocess.DEVNULL, timeout=60, check=False).returncode for a in argv]
        with suppress(SignInRequired, RefreshUnavailable):
            refresh(AuthStore.at(homes["a"]), ref, http_post(server.url), places=Places(homes["a"], user, {}))
        final = grant(AuthStore.at(root).read(), ref, Places(root, user, {}))
        forked = {name: refresh_tokens(json.loads((homes[name] / "auth.json").read_text()))
                  for name in ("a", "b") if (homes[name] / "auth.json").exists()}

    assert max(server.posts.values(), default=0) <= 1, f"a refresh token was POSTed twice: {server.posts}"
    assert not any(forked.values()), f"a profile's store took a copy of the root's grant: {forked}"
    assert final is not None
    if any(code == -9 for code in codes):
        assert final.state(time.time(), 120) is GrantState.SIGN_IN_AGAIN
    else:
        assert final.refresh_token == server.live
        assert final.state(time.time(), 120) is GrantState.LIVE


def test_a_profile_reads_the_refreshed_grant_from_the_root(tmp_path: Path) -> None:
    """After a refresh in one profile, the other profile's view holds the new pair, and its own store
    stays empty: the rotation is visible to every borrower at once."""
    root = tmp_path / "root"
    ref = seed_home(root, "codex")
    for name in ("a", "b"):
        (root / "profiles" / name).mkdir(parents=True)
    with TokenServer().running() as server:
        fresh = refresh(AuthStore.at(root / "profiles" / "a"), ref, http_post(server.url))
    seen = grant(AuthStore.at(root / "profiles" / "b").read(), GrantRef("openai-codex"))
    assert seen is not None and seen.refresh_token == fresh.refresh_token == "rt-1"
    assert not (root / "profiles" / "a" / "auth.json").exists()
    assert not (root / "profiles" / "b" / "auth.json").exists()
