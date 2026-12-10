"""`hermes auth list|reset|remove` against an auth.json an older Hermes wrote, as real processes.

The store format is v1 and stays readable by old processes, which may write at any time: a file the
original code wrote (a stale pre-v1 ``systems.nous_portal`` block included) loads, each command's change
lands in the file, keys the commands do not own survive, and a reset made while another process holds a
stale view of the pool is not undone by that process's next write (POOL-STATE-MERGE).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FUTURE = time.time() + 6 * 3600
EXPIRES = "2027-12-01T00:00:00Z"


def _row(rid: str, n: int, **extra) -> dict:
    return {"id": rid, "label": f"key-{n}", "auth_type": "api_key", "priority": n, "source": "manual",
            "access_token": f"sk-or-v1-{rid}{'0' * 48}", "base_url": "https://openrouter.ai/api/v1",
            "request_count": 7 * n, **extra}


NOUS_PORTAL = {
    "portal_base_url": "https://portal.nousresearch.com", "inference_base_url": "https://inference-api.nousresearch.com/v1",
    "client_id": "hermes-cli", "scope": "inference:mint_agent_key", "token_type": "Bearer",
    "access_token": "nous-at-legacy", "refresh_token": "nous-rt-legacy", "obtained_at": "2026-01-02T03:04:05Z",
    "expires_at": EXPIRES, "agent_key": "sk-nous-legacy-agent-key", "agent_key_expires_at": EXPIRES,
}

OLD_STORE = {
    "version": 1,
    "providers": {},
    "active_provider": "openrouter",
    "systems": {"nous_portal": NOUS_PORTAL},  # left behind by a pre-v1 Hermes; old readers may still look
    "credential_pool": {"openrouter": [
        _row("a1", 0, last_status="exhausted", last_status_at=time.time() - 60, last_error_code=429,
             last_error_reason="rate_limited", last_error_message="Rate limit exceeded", last_error_reset_at=FUTURE),
        _row("b2", 1),
        _row("c3", 2),
    ]},
    "suppressed_sources": {"openrouter": ["env:OPENROUTER_API_KEY"]},
    "updated_at": "2026-03-04T05:06:07.123456+00:00",
}


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    return {**env, "HERMES_HOME": str(home), "HOME": str(home.parent), "PYTHONPATH": str(REPO), "NO_COLOR": "1"}


def hermes(home: Path, *args: str) -> str:
    proc = subprocess.run([sys.executable, "-m", "hermes_cli.main", *args], cwd=REPO, env=_env(home),
                          capture_output=True, text=True, timeout=180, check=False)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return proc.stdout


def _store(home: Path) -> dict:
    return json.loads((home / "auth.json").read_text())


def _rows(home: Path) -> dict[str, dict]:
    return {r["id"]: r for r in _store(home)["credential_pool"]["openrouter"]}


def _home(tmp_path: Path, store: dict) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    (home / "auth.json").write_text(json.dumps(store, indent=2))
    return home


def test_list_reset_remove_on_a_file_an_old_hermes_wrote(tmp_path):
    home = _home(tmp_path, OLD_STORE)

    listing = hermes(home, "auth", "list", "openrouter")
    assert "openrouter (3 credentials)" in listing
    benched = next(line for line in listing.splitlines() if "id=a1" in line)
    assert "rate-limited" in benched and "429" in benched

    hermes(home, "auth", "reset", "openrouter")
    rows = _rows(home)
    assert rows["a1"].get("last_status") in (None, "ok") and rows["a1"].get("last_error_code") is None
    assert rows["b2"]["request_count"] == 7  # untouched fields survive

    out = hermes(home, "auth", "remove", "openrouter", "3")
    assert "Removed openrouter credential #3 (key-2)" in out
    store = _store(home)
    assert set(_rows(home)) == {"a1", "b2"}
    assert store["version"] == 1 and store["systems"] == {"nous_portal": NOUS_PORTAL}
    assert store["suppressed_sources"]["openrouter"] == ["env:OPENROUTER_API_KEY"]
    assert store["active_provider"] == "openrouter"
    assert (home / "auth.json").stat().st_mode & 0o777 == 0o600


def test_a_pre_v1_file_loads_its_nous_portal_login(tmp_path):
    home = _home(tmp_path, {"systems": {"nous_portal": NOUS_PORTAL}})
    listing = hermes(home, "auth", "list", "nous")
    assert "nous (1 credential" in listing


STALE_HOLDER = r"""
import sys, time
from pathlib import Path
from agent.credential_pool import load_pool
pool = load_pool("openrouter")            # its view is stale from here on
ready, go, action = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
ready.touch()
while not go.exists():
    time.sleep(0.01)
if action == "bench-b2":
    pool.mark_exhausted_and_rotate(status_code=402, credential_id="b2")
else:
    pool.reset_status("a1")
print(pool.select().id)
"""

BENCH_A1 = r"""
from agent.credential_pool import load_pool
load_pool("openrouter").mark_exhausted_and_rotate(status_code=402, credential_id="a1")
"""


def _hold(tmp_path: Path, home: Path, action: str) -> tuple[subprocess.Popen, Path]:
    """Start a process that loads the pool, then waits for ``go`` before acting on its stale view."""
    script, ready, go = tmp_path / "holder.py", tmp_path / "ready", tmp_path / "go"
    script.write_text(STALE_HOLDER)
    holder = subprocess.Popen([sys.executable, str(script), str(ready), str(go), action], cwd=REPO, env=_env(home),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.time() + 120
    while not ready.exists():
        assert holder.poll() is None and time.time() < deadline, holder.stderr.read() if holder.stderr else ""
        time.sleep(0.05)
    return holder, go


def _finish(holder: subprocess.Popen, go: Path) -> str:
    go.touch()
    out, err = holder.communicate(timeout=120)
    assert holder.returncode == 0, err[-2000:]
    return out.strip()


def test_a_reset_survives_a_process_holding_a_stale_pool(tmp_path):
    home = _home(tmp_path, OLD_STORE)
    holder, go = _hold(tmp_path, home, "bench-b2")
    hermes(home, "auth", "reset", "openrouter", "1")
    served = _finish(holder, go)

    rows = _rows(home)
    assert rows["a1"].get("last_status") in (None, "ok"), rows["a1"]
    assert rows["b2"]["last_status"] == "exhausted" and rows["b2"]["last_error_code"] == 402
    assert served == "a1"  # the holder itself serves the reset row, not the one it just benched


def test_a_reset_from_a_stale_process_beats_an_earlier_bench(tmp_path):
    """The original code's counterexample, across processes: the holder loaded a1 healthy, another
    process benched it, then the holder reset it. The reset returned success but the file kept the bench."""
    store = json.loads(json.dumps(OLD_STORE))
    store["credential_pool"]["openrouter"][0] = _row("a1", 0)
    home = _home(tmp_path, store)
    holder, go = _hold(tmp_path, home, "reset-a1")
    bencher = tmp_path / "bench.py"
    bencher.write_text(BENCH_A1)
    subprocess.run([sys.executable, str(bencher)], cwd=REPO, env=_env(home), check=True, timeout=120)
    assert _rows(home)["a1"]["last_status"] == "exhausted"
    served = _finish(holder, go)

    assert _rows(home)["a1"].get("last_status") in (None, "ok"), _rows(home)["a1"]
    assert served == "a1"
    benched = next(line for line in hermes(home, "auth", "list", "openrouter").splitlines() if "id=a1" in line)
    assert "exhausted" not in benched and "402" not in benched, benched
