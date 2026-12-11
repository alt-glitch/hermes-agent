"""`auth.json` crosses between the two programs: a store the rewrite wrote opens in `main` with the
same rows, statuses, keys and Codex login; a store `main` wrote opens in the rewrite the same way.

`main` runs its own `load_pool` (which seeds, reconciles and may rewrite the file), its pool
`select`, `mark_exhausted_and_rotate` and `add_entry`, and its Codex reader `_read_codex_tokens`.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from main_tree import launcher, requires_main, venv

from hermes.core.endpoint import Endpoint
from hermes.model.credentials import (
    AuthStore,
    Failure,
    GrantRef,
    Pool,
    RowStatus,
    TokenReply,
    credential_for,
    refresh,
)

pytestmark = requires_main
OPENROUTER = Endpoint.parse("https://openrouter.ai/api/v1")
ENV = {"OPENROUTER_API_KEY": "sk-or-env-key-0001", "OPENROUTER_API_KEY_2": "sk-or-env-key-0002"}

MAIN_READS = """
import json, sys
from agent.credential_pool import load_pool
from hermes_cli.auth_codex import _read_codex_tokens
pool = load_pool("openrouter")
rows = [{"id": e.id, "source": e.source, "status": e.last_status, "key": e.runtime_api_key,
         "count": e.request_count} for e in pool.entries()]
picked = pool.select()
codex = load_pool("openai-codex")
print(json.dumps({"rows": rows, "picked": picked.id if picked else None,
                  "codex": _read_codex_tokens()["tokens"]["refresh_token"],
                  "codex_rows": [{"source": e.source, "refresh": e.refresh_token, "status": e.last_status}
                                 for e in codex.entries()]}))
"""

MAIN_WRITES = """
import json, sys
from agent.credential_pool import PooledCredential, load_pool
pool = load_pool("openrouter")
first = pool.entries()[0]
pool.mark_exhausted_and_rotate(status_code=402, credential_id=first.id)
pool.add_entry(PooledCredential(provider="openrouter", id="man001", label="manual", auth_type="api_key",
                                priority=0, source="manual", access_token="sk-or-manual-key-01",
                                base_url="https://openrouter.ai/api/v1"))
print(json.dumps({"exhausted": first.id}))
"""


def jwt(exp: float) -> str:
    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{part({'alg': 'none'})}.{part({'exp': int(exp)})}.sig"


def run_main(code: str, home: Path) -> Any:
    env = {**os.environ, "BENCH_HOME": str(home), "HOME": str(home.parent), **ENV}
    env.pop("PYTHONPATH", None)
    done = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", code], env=env,
                          capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def home_with_env(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".env").write_text("".join(f"{k}={v}\n" for k, v in ENV.items()))
    return home


def test_main_opens_what_we_write(tmp_path: Path) -> None:
    home = home_with_env(tmp_path)
    store = AuthStore.at(home)
    (home / "auth.json").write_text(json.dumps({"version": 1, "providers": {"openai-codex": {
        "tokens": {"access_token": jwt(time.time() - 60), "refresh_token": "rt-0"}, "auth_mode": "chatgpt"}},
        "credential_pool": {"openai-codex": [{"id": "dc0001", "label": "me", "auth_type": "oauth", "priority": 0,
                                              "source": "device_code", "access_token": jwt(time.time() - 60),
                                              "refresh_token": "rt-0"}]}}))
    pool = Pool(store, "openrouter", ENV, flush_every=1)
    pool.seed(("OPENROUTER_API_KEY",), "https://openrouter.ai/api/v1")
    first, second = pool.rows[0].id, pool.rows[1].id
    pool.select()
    pool.mark(first, Failure(402))
    pool.mark(second, Failure(429))
    pool.reset(second)
    reply = json.dumps({"access_token": jwt(time.time() + 3600), "refresh_token": "rt-1"}).encode()
    refresh(store, GrantRef("openai-codex"), lambda _request: TokenReply(200, reply))

    seen = run_main(MAIN_READS, home)

    by_id = {row["id"]: row for row in seen["rows"]}
    assert by_id[first]["status"] == "exhausted" and by_id[first]["count"] == 1
    assert by_id[second]["status"] is None and by_id[second]["key"] == ENV["OPENROUTER_API_KEY_2"]
    assert seen["picked"] == second
    assert seen["codex"] == "rt-1"
    assert seen["codex_rows"] == [{"source": "device_code", "refresh": "rt-1", "status": None}]
    after = AuthStore.at(home).read()  # and what main rewrote still reads the same here
    assert {r.id: r.status for r in after.rows("openrouter")}[first] is RowStatus.EXHAUSTED


def test_we_open_what_main_writes(tmp_path: Path) -> None:
    home = home_with_env(tmp_path)
    seen = run_main(MAIN_WRITES, home)
    snapshot = AuthStore.at(home).read()
    rows = {r.id: r for r in snapshot.rows("openrouter")}
    assert rows[seen["exhausted"]].status is RowStatus.EXHAUSTED
    assert rows["man001"].secret.reveal() == "sk-or-manual-key-01"
    assert {r.source for r in rows.values()} == {"env:OPENROUTER_API_KEY", "env:OPENROUTER_API_KEY_2", "manual"}
    found = credential_for(snapshot, "openrouter", OPENROUTER, ENV)
    assert found is not None and found.row_id != seen["exhausted"]
    pool = Pool(AuthStore.at(home), "openrouter", ENV)
    pool.reset(seen["exhausted"])  # a change we make to main's file keeps every field main wrote
    raw = json.loads((home / "auth.json").read_text())["credential_pool"]["openrouter"]
    assert all("secret_fingerprint" in row for row in raw if row["source"].startswith("env:"))
