"""`hermes gateway run` on a copy of a real home, offline: the gateway starts with the home's own platforms
(each fails to connect: no network), the loopback platform is added and the model pointed at the fake
provider, one message through loopback must be answered, `gateway status` asked while it runs, then SIGTERM.
Prints and writes (OUTDIR/report.json) start and answer times, exits, stop time and what changed in the home.

    python3 scripts/compat/gateway_home.py --hermes 'WRAPPER HERMES' FIXTURE OUTDIR

The copy is made under OUTDIR (the fixture is never touched); everything runs in a network namespace
with only loopback up.
"""
from __future__ import annotations

import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from homes import changes, loopback_only, snapshot

FAKE = Path(__file__).resolve().parents[2] / "tests" / "e2e" / "fake_provider.py"
HERMES = shlex.split(os.environ.get("COMPAT_HERMES", ""))


def inside(home: Path, out: Path) -> int:
    home, out = home.resolve(), out.resolve()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("HERMES_") and not k.endswith(("_API_KEY", "_TOKEN"))}
    env |= {"HERMES_HOME": str(home), "BENCH_HOME": str(home), "BENCH_CWD": str(out), "TZ": "UTC", "NO_COLOR": "1",
            "HERMES_GATEWAY_LOCK_DIR": str(out / "locks"), "XDG_STATE_HOME": str(out / "xdg")}
    script = out / "script.json"
    # Every request answers the same: a real home's cron jobs that are due fire as the gateway starts and
    # take their turns from the same script.
    script.write_text(json.dumps([{"text": "Hello from the fake provider."}] * 50))
    fake = subprocess.Popen([sys.executable, str(FAKE), "--script", str(script), "--log", str(out / "requests.jsonl")],
                            stdout=subprocess.PIPE, text=True)
    port = json.loads(fake.stdout.readline())["port"]
    report: dict[str, object] = {}
    try:
        sets = [("model.provider", "custom"), ("model.base_url", f"http://127.0.0.1:{port}/v1"),
                ("model.default", "fake-model"), ("model.api_key", "fake-key"), ("loopback.port", "0"),
                ("loopback.home_channel", "home")]
        for key, value in sets:
            done = subprocess.run([*HERMES, "config", "set", key, value], env=env, capture_output=True, text=True,
                                  timeout=120, stdin=subprocess.DEVNULL)
            if done.returncode:
                report.setdefault("config_set_failed", []).append([key, done.stderr.strip()[:200]])
        with (home / ".env").open("a") as f:
            f.write("\nLOOPBACK_ALLOW_ALL_USERS=true\n")
        before = snapshot(home)
        record = home / "gateway" / "loopback.json"
        record.unlink(missing_ok=True)
        t0 = time.monotonic()
        gw = subprocess.Popen([*HERMES, "gateway", "run"], env=env, stdin=subprocess.DEVNULL,
                              stdout=(out / "stdout.txt").open("w"), stderr=(out / "stderr.txt").open("w"))
        while not record.exists() and gw.poll() is None and time.monotonic() - t0 < 120:
            time.sleep(0.1)
        report["started_seconds"] = round(time.monotonic() - t0, 1)
        if not record.exists():
            report["started"] = False
            report["exit_early"] = gw.poll()
        else:
            report["started"] = True
            time.sleep(0.5)
            sock = socket.create_connection(("127.0.0.1", json.loads(record.read_text())["port"]))
            sock.settimeout(90)
            sock.sendall((json.dumps({"chat": "c1", "user": "u1", "id": "m1", "text": "Say hello.",
                                      "chat_type": "dm"}) + "\n").encode())
            buf, sends, t1 = b"", [], time.monotonic()
            while time.monotonic() - t1 < 90 and not any("fake provider" in s for s in sends):
                try:
                    chunk = sock.recv(65536)
                except TimeoutError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    op = json.loads(line)
                    if op.get("op") in ("send", "edit"):
                        sends.append(op.get("text") or "")
            report["answered"] = any("fake provider" in s for s in sends)
            report["answer_seconds"] = round(time.monotonic() - t1, 1)
            report["writes"] = len(sends)
            st = subprocess.run([*HERMES, "gateway", "status"], env=env, capture_output=True, text=True, timeout=120,
                                stdin=subprocess.DEVNULL)
            (out / "status_running.txt").write_text(f"exit {st.returncode}\n{st.stdout}\n{st.stderr}")
            report["status_exit"] = st.returncode
            sock.close()
            gw.send_signal(signal.SIGTERM)
        t2 = time.monotonic()
        try:
            report["exit"] = gw.wait(60)
        except subprocess.TimeoutExpired:
            gw.kill()
            report["exit"] = "timeout"
        report["stop_seconds"] = round(time.monotonic() - t2, 2)
        report["changes"] = changes(before, snapshot(home))
    finally:
        fake.terminate()
        fake.wait()
    (out / "report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "changes"}))
    return 0


def outside(hermes: str, fixture: Path, out: Path) -> int:
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    home = out / "home"
    subprocess.run(["rm", "-rf", str(home)], check=True)
    subprocess.run(["cp", "-a", str(fixture), str(home)], check=True)
    env = {**os.environ, "COMPAT_HERMES": hermes}
    return subprocess.run([*loopback_only(), sys.executable, __file__, "--inside", str(home), str(out)],
                          env=env, check=False).returncode


if __name__ == "__main__":
    if sys.argv[1] == "--inside":
        raise SystemExit(inside(Path(sys.argv[2]), Path(sys.argv[3])))
    assert sys.argv[1] == "--hermes", __doc__
    raise SystemExit(outside(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])))
