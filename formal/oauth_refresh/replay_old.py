"""Replay the oauth_refresh counterexamples on the real baseline code (770108ef16).

  V=<baseline venv>/bin
  BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/oauth_refresh/home-$RANDOM \
    /home/dev/workspaces/_refs/b.sh $V/python formal/oauth_refresh/replay_old.py

Every "process" in a TLC trace is a real child process (this file run as `worker`) on one
HERMES_HOME, stepped by this driver in the trace's order. Workers call the real functions:
resolve_codex_runtime_credentials, load_pool, CredentialPool.select, mark_exhausted_and_rotate,
reset_status. Patched, and only in the workers:
  * the Codex token endpoint (hermes_cli.auth_codex._codex_http_client gets an httpx.MockTransport):
    a fake OAuth server whose state lives in a JSON file, so it outlives a process; it accepts each
    refresh token once and answers a reused one with 401 refresh_token_reused (OpenAI's shape);
  * the crash points: os._exit(137) right after refresh_codex_oauth_pure returns (POST answered,
    nothing committed), or on entry to CredentialPool._sync_device_code_entry_to_auth_store (pool row
    saved, singleton not yet). The kernel releases the auth-store flock, as for a kill or OOM;
  * HOME and CODEX_HOME point into the scratch run dir, so no real ~/.hermes or ~/.codex is read.
The driver itself imports nothing from the baseline; it reads auth.json and the server file.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PROVIDER = "openai-codex"


# ───────────────────────────── worker side (real baseline code) ─────────────────────────────

def _jwt(exp: float, gen: int) -> str:
    def b64(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    claims = {"exp": int(exp), "sub": "user-1", "gen": gen,
              "https://api.openai.com/auth": {"chatgpt_account_id": "acct-1", "chatgpt_user_id": "user-1"}}
    return f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(claims)}.sig"


def _server_call(token: str) -> tuple[int, dict]:
    """The fake token endpoint: one refresh token, one use. State in REPLAY_SERVER (flocked)."""
    import fcntl
    path = Path(os.environ["REPLAY_SERVER"])
    with open(str(path) + ".lock", "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        state = json.loads(path.read_text())
        state["posts"][token] = state["posts"].get(token, 0) + 1
        if token == state["live"]:
            gen = state["gen"] + 1
            state.update(gen=gen, live=f"rt-{gen}")
            path.write_text(json.dumps(state))
            return 200, {"access_token": _jwt(time.time() + 86400, gen), "refresh_token": f"rt-{gen}",
                         "id_token": "x", "token_type": "Bearer", "expires_in": 86400}
        path.write_text(json.dumps(state))
        return 401, {"error": {"code": "refresh_token_reused", "type": "invalid_request_error",
                               "message": "Your refresh token has already been used to generate a new access token."}}


def _install_fake_endpoint() -> None:
    import urllib.parse
    import httpx
    from hermes_cli import auth_codex

    def handler(request: httpx.Request) -> httpx.Response:
        form = urllib.parse.parse_qs(request.content.decode())
        status, body = _server_call(form.get("refresh_token", [""])[0])
        return httpx.Response(status, json=body)

    auth_codex._codex_http_client = lambda **kw: httpx.Client(transport=httpx.MockTransport(handler), **kw)


def _say(**fields) -> None:
    print(json.dumps(fields), flush=True)


def _install_crash(point: str | None) -> None:
    if point == "after-post":
        from hermes_cli import auth as auth_mod
        real = auth_mod.refresh_codex_oauth_pure

        def post_then_die(*args, **kwargs):
            out = real(*args, **kwargs)
            _say(event="crash", where="refresh_codex_oauth_pure returned; before any commit",
                 spent=args[1] if len(args) > 1 else kwargs.get("refresh_token"), got=out["refresh_token"])
            os._exit(137)
        auth_mod.refresh_codex_oauth_pure = post_then_die
    elif point == "after-row-save":
        from agent.credential_pool import CredentialPool

        def die(self, entry, **kwargs):
            _say(event="crash", where="_commit_rotation: row persisted; entering _sync_device_code_entry_to_auth_store",
                 row_refresh_token=entry.refresh_token)
            os._exit(137)
        CredentialPool._sync_device_code_entry_to_auth_store = die


def worker() -> None:
    sys.dont_write_bytecode = True
    import logging
    logging.disable(logging.CRITICAL)
    _install_fake_endpoint()
    from hermes_cli.auth import AuthError, _save_codex_tokens, resolve_codex_runtime_credentials
    from agent.credential_pool import load_pool
    pool = None
    for line in sys.stdin:
        cmd = json.loads(line)
        op = cmd["op"]
        _install_crash(cmd.get("crash"))
        try:
            if op == "setup-codex":
                _save_codex_tokens({"access_token": _jwt(time.time() - 3600, 0), "refresh_token": "rt-0"},
                                   last_refresh="2026-12-01T00:00:00Z")
                _say(ok=True)
            elif op == "chat-refresh":
                creds = resolve_codex_runtime_credentials()
                _say(ok=True, source=creds.get("source"))
            elif op == "pool-refresh":
                entry = load_pool(PROVIDER).select()
                _say(ok=entry is not None, refresh_token=getattr(entry, "refresh_token", None))
            elif op == "load":
                pool = load_pool(cmd["provider"])
                _say(ok=True)
            elif op == "select":
                entry = pool.select()
                _say(ok=entry is not None, refresh_token=getattr(entry, "refresh_token", None))
            elif op == "mark":
                pool.mark_exhausted_and_rotate(status_code=402, credential_id=cmd["id"])
                _say(ok=True)
            elif op == "reset":
                cleared = pool.reset_status(cmd["id"])
                _say(ok=cleared is not None, returned_status=getattr(cleared, "last_status", None))
            elif op == "quit":
                return
        except AuthError as exc:
            _say(ok=False, error=f"AuthError {exc.code}: {exc}")


# ───────────────────────────── driver side (no baseline imports) ─────────────────────────────

class Proc:
    def __init__(self, name: str, env: dict):
        self.name = name
        self.p = subprocess.Popen([sys.executable, __file__, "worker"], env=env, text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def run(self, **cmd) -> list[dict]:
        self.p.stdin.write(json.dumps(cmd) + "\n")
        self.p.stdin.flush()
        out = []
        while True:
            line = self.p.stdout.readline()
            if not line:  # the process died
                self.p.wait()
                out.append({"event": "exit", "code": self.p.returncode})
                return out
            out.append(json.loads(line))
            if "ok" in out[-1]:
                return out

    def quit(self) -> None:
        if self.p.poll() is None:
            self.p.stdin.write(json.dumps({"op": "quit"}) + "\n")
            self.p.stdin.flush()
            self.p.wait()


class Run:
    """One fresh HERMES_HOME, fake HOME and fake token endpoint."""

    def __init__(self, base: Path, name: str):
        self.home = base / name
        self.aux = base / f"{name}-aux"
        for d in (self.home, self.aux / "home" / ".codex"):
            d.mkdir(parents=True, exist_ok=True)
        self.server = self.aux / "server.json"
        self.server.write_text(json.dumps({"live": "rt-0", "gen": 0, "posts": {}}))
        self.env = {**os.environ, "HERMES_HOME": str(self.home), "HOME": str(self.aux / "home"),
                    "CODEX_HOME": str(self.aux / "home" / ".codex"), "REPLAY_SERVER": str(self.server),
                    "PYTHONDONTWRITEBYTECODE": "1"}

    def proc(self, name: str) -> Proc:
        return Proc(name, self.env)

    def auth(self) -> dict:
        path = self.home / "auth.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def server_state(self) -> dict:
        return json.loads(self.server.read_text())

    def copies(self) -> tuple[str | None, list[str | None], bool]:
        store = self.auth()
        state = (store.get("providers") or {}).get(PROVIDER) or {}
        single = (state.get("tokens") or {}).get("refresh_token")
        rows = [r.get("refresh_token") for r in (store.get("credential_pool") or {}).get(PROVIDER) or []]
        relogin = bool((state.get("last_auth_error") or {}).get("relogin_required")) or (
            bool(state) and not single)
        return single, rows, relogin

    def describe(self) -> str:
        single, rows, relogin = self.copies()
        srv = self.server_state()
        return (f"auth.json singleton refresh_token={single}, pool rows={rows}, sign-in-again marker={relogin}; "
                f"server accepts {srv['live']}, POSTs per token {srv['posts']}")


def show(step: str, out: list[dict]) -> None:
    print(f"  {step}")
    for o in out:
        if o.get("event") == "crash":
            print(f"     process dies: {o['where']}" + (f" (spent {o['spent']}, server returned {o['got']})" if "spent" in o else
                                                          f" (row holds {o.get('row_refresh_token')})"))
        elif o.get("event") == "exit":
            print(f"     exit status {o['code']}; the kernel releases the auth.json flock")
        elif "error" in o:
            print(f"     -> {o['error'][:150]}")
        elif "ok" in o and len(o) > 1:
            rest = {k: v for k, v in o.items() if k != "ok"}
            print(f"     -> ok={o['ok']} {rest if rest else ''}")


def spent_served(run: Run) -> bool:
    single, rows, relogin = run.copies()
    live = run.server_state()["live"]
    return not relogin and any(t not in (None, live) for t in [single, *rows])


def double_posted(run: Run) -> list[str]:
    return [t for t, n in run.server_state()["posts"].items() if n >= 2]


def replay_crash_after_post(base: Path) -> dict[str, bool]:
    print("OAuthRefreshOld (AtMostOnePost) and OAuthRefreshOld_Spent (NoSpentPairServed): chat path, crash after POST")
    run = Run(base, "oauth-crash-after-post")
    setup = run.proc("setup")
    setup.run(op="setup-codex")
    setup.quit()
    print(f"  0. {run.describe()}")
    a = run.proc("A")
    show("1-3. A: resolve_codex_runtime_credentials() takes the flock, re-reads the expired singleton, "
         "POSTs rt-0; the server rotates; A dies before _save_codex_tokens", a.run(op="chat-refresh", crash="after-post"))
    print(f"     {run.describe()}")
    spent = spent_served(run)
    b = run.proc("B")
    show("4-5. B: resolve_codex_runtime_credentials() takes the flock, re-reads the singleton, POSTs it",
         b.run(op="chat-refresh"))
    b.quit()
    print(f"     {run.describe()}")
    return {"NoSpentPairServed": spent, "AtMostOnePost": "rt-0" in double_posted(run)}


def replay_crash_between_commits(base: Path) -> dict[str, bool]:
    print("OAuthRefreshOld_Copies (CommittedRotationKept): pool path, crash between the row save and the singleton sync")
    run = Run(base, "oauth-crash-between-commits")
    setup = run.proc("setup")
    setup.run(op="setup-codex")
    setup.quit()
    print(f"  0. {run.describe()}")
    a = run.proc("A")
    show("1-4. A: load_pool(openai-codex).select(): _refresh_entry takes the flock, re-reads the row, POSTs rt-0; "
         "_commit_rotation saves the row; A dies before the singleton sync", a.run(op="pool-refresh", crash="after-row-save"))
    print(f"     {run.describe()}")
    single, rows, _ = run.copies()
    live = run.server_state()["live"]
    kept_violated = live in rows and single != live
    print("  afterwards (the next process):")
    b = run.proc("B")
    show("5. B: resolve_codex_runtime_credentials() POSTs the singleton's rt-0 again, is refused, "
         "falls back to the pool row", b.run(op="chat-refresh"))
    b.quit()
    print(f"     {run.describe()}")
    c = run.proc("C")
    show("6. C: load_pool(openai-codex): _seed_tokens_singleton copies the singleton over the row",
         c.run(op="load", provider=PROVIDER))
    print(f"     {run.describe()}")
    show("7. C: select() refreshes the row: POSTs rt-0, refused, _recover_failed_refresh quarantines the login",
         c.run(op="select"))
    c.quit()
    print(f"     {run.describe()}")
    return {"CommittedRotationKept": kept_violated}


def replay_pool_status(base: Path) -> dict[str, bool]:
    print("PoolStatusOld (LastActionWins): two processes with loaded pools")
    run = Run(base, "pool-status")
    seed = run.home / "auth.json"
    seed.write_text(json.dumps({"version": 1, "providers": {}, "credential_pool": {"openrouter": [
        {"id": "e1", "label": "e1", "auth_type": "api_key", "priority": 0, "source": "manual",
         "access_token": "sk-or-v1-e1" + "x" * 40}]}}))

    def row() -> str:
        r = next(x for x in run.auth()["credential_pool"]["openrouter"] if x["id"] == "e1")
        return f"auth.json e1 last_status={r.get('last_status')} status_cleared_at={r.get('status_cleared_at')}"

    a, b = run.proc("A"), run.proc("B")
    a.run(op="load", provider="openrouter")
    b.run(op="load", provider="openrouter")
    print(f"  0. A and B: load_pool(openrouter); {row()}")
    show("1. A: mark_exhausted_and_rotate(status_code=402, credential_id='e1')", a.run(op="mark", id="e1"))
    print(f"     {row()}")
    out = b.run(op="reset", id="e1")
    show("2. B: reset_status('e1') (what `hermes auth reset` calls)", out)
    after = next(x for x in run.auth()["credential_pool"]["openrouter"] if x["id"] == "e1")
    print(f"     {row()}")
    a.quit()
    b.quit()
    return {"LastActionWins": out[-1].get("ok") is True and after.get("last_status") == "exhausted"}


def driver() -> int:
    base = Path(os.environ["HERMES_HOME"])
    base.mkdir(parents=True, exist_ok=True)
    verdicts: dict[str, bool] = {}
    for scenario in (replay_crash_after_post, replay_crash_between_commits, replay_pool_status):
        verdicts.update(scenario(base))
        print()
    names = ("AtMostOnePost", "NoSpentPairServed", "CommittedRotationKept", "LastActionWins")
    for name in names:
        print(f"  {'reproduced' if verdicts.get(name) else 'not reproduced'}: {name}")
    missed = [n for n in names if not verdicts.get(n)]
    if missed:
        print(f"NOT REPRODUCED: {' '.join(missed)}")
        return 1
    print(f"REPRODUCED: {' '.join(names)}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        worker()
    else:
        sys.exit(driver())
