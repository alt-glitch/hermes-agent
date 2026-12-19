"""`hermes debug`, differential: the same generated home through `main` and through this build.

Nothing here reaches a paste service: every upload goes through a proxy on a closed local port, so it fails on
both sides with the same standard-library error, and `--nous` goes to a local stand-in for Nous storage
(`HERMES_DIAGNOSTICS_BASE_URL`, `main`'s override), which records what each side puts. Compared:

- bare `debug`, `delete` without URLs and with URLs no service can delete, the consent gate (no terminal and no
  `--yes`: refused, exit 1) for the public paste and for `--nous`, a failed upload's words and exit;
- the paste queue after a sweep: a paste whose time has not come stays, one a day past its time that would not
  delete is dropped;
- `--local`: everything after the dump (each log's tail with its heading, each full log); the dump is the
  install's own and has its own comparison;
- `--nous`: the envelope (format, redaction flag, file names) and each file's log text;
- the public summary itself (`main`'s `collect_public_summary` against this build's), on logs whose loggers are
  third-party modules both builds have.
"""

import gzip
import json
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from cli_pair import Ran, run
from main_tree import CHECKOUT, environment, requires_main, venv

pytestmark = requires_main

DEAD_PROXY = {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}
LOG = ("2026-12-10 10:00:00,001 INFO httpx: HTTP Request: GET https://example.com \"HTTP/1.1 200 OK\"\n"
       "2026-12-10 10:00:01,002 WARNING httpx: retrying after status 503\n"
       "2026-12-10 10:00:02,003 ERROR asyncio: Task exception was never retrieved\n"
       "Traceback (most recent call last):\n  File \"x.py\", line 1, in <module>\n"
       "TimeoutError: the read timed out\n"
       "2026-12-10 10:00:03,004 WARNING asyncio.base_events: slow callback (HTTP 429)\n"
       "2026-12-10 10:00:04,005 ERROR someplugin.secret_user_name: ValueError and KeyError: boom\n"
       "2026-12-10 10:00:05,006 ERROR httpx: ValueError again\n")
CONFIG = ("model:\n  default: m\n  provider: custom\n  base_url: http://127.0.0.1:9/v1\nagent:\n  max_turns: 5\n"
          "toolsets: [web, terminal, my-own-set]\nmy_custom_key: 1\nmcp_servers:\n  one: {command: x}\n")


def _home(root: Path, logs: dict[str, str] | None = None, files: dict[str, str] | None = None) -> Path:
    (root / "h" / "logs").mkdir(parents=True)
    (root / "u").mkdir()
    (root / "bin").mkdir()
    for tool in ("realpath", "dirname"):   # main's launcher script needs them
        (root / "bin" / tool).symlink_to(shutil.which(tool) or tool)
    (root / "h" / "config.yaml").write_text(CONFIG)
    for name, text in (logs or {}).items():
        (root / "h" / "logs" / name).write_text(text)
    for name, text in (files or {}).items():
        (root / "h" / name).parent.mkdir(parents=True, exist_ok=True)
        (root / "h" / name).write_text(text)
    return root


def _both(tmp_path: Path, argv: list[str], environ: dict[str, str] | None = None, **home: dict[str, str]
          ) -> tuple[Ran, Ran]:
    ran = []
    for side in ("main", "new"):
        root = _home(tmp_path / side, **home)
        ran.append(run(side, argv, root, {"PATH": str(root / "bin"), **DEAD_PROXY, **(environ or {})}, timeout=180))
    return ran[0], ran[1]


@pytest.mark.parametrize("argv", [
    ["debug"],
    ["debug", "delete"],
    ["debug", "delete", "https://dpaste.com/ABC123", "https://example.com/a", "ftp://paste.rs.evil/x"],
    ["debug", "share"],
    ["debug", "share", "--no-redact"],
    ["debug", "share", "--nous"],
    ["debug", "share", "--yes", "--expire", "3"],
], ids=" ".join)
def test_output_and_exit_match_main(argv: list[str], tmp_path: Path) -> None:
    theirs, ours = _both(tmp_path, argv)
    assert (ours.out, ours.code) == (theirs.out, theirs.code)
    assert ours.err == theirs.err


def test_the_sweep_keeps_what_is_not_due_and_gives_up_a_day_late(tmp_path: Path) -> None:
    queue = json.dumps([{"url": "https://paste.rs/notyet", "expire_at": 4102444800.0},
                        {"url": "https://paste.rs/stale", "expire_at": 1000.0},
                        {"url": "https://paste.rs/odd"}, "junk"])
    left = []
    for side in ("main", "new"):
        root = _home(tmp_path / side, files={"pastes/pending.json": queue})
        ran = run(side, ["debug"], root, {"PATH": str(root / "bin"), **DEAD_PROXY}, timeout=180)
        assert ran.code == 0
        left.append(json.loads((root / "h" / "pastes" / "pending.json").read_text()))
    assert left[1] == left[0] == [{"url": "https://paste.rs/notyet", "expire_at": 4102444800.0}]


def _without_dumps(text: str) -> str:
    """The text with each `hermes dump` block (the install's own) replaced by a marker."""
    return re.sub(r"--- hermes dump ---\n.*?--- end dump ---", "<DUMP>", text, flags=re.S)


@pytest.mark.parametrize("flags", [[], ["--lines", "3"], ["--no-redact"]], ids=" ".join)
def test_local_report_logs_match_main(flags: list[str], tmp_path: Path) -> None:
    logs = {"agent.log": LOG, "errors.log": LOG.replace("httpx", "httpcore"), "gateway.log": "",
            "gui.log.1": "2026-12-10 10:00:00,001 INFO uvicorn: rotated\n"}
    theirs, ours = _both(tmp_path, ["debug", "share", "--local", *flags], logs=logs)
    assert ours.code == theirs.code == 0
    assert ours.out.startswith("Collecting debug report...\n")
    assert theirs.out.count("--- end dump ---") > 1   # the report's dump, then each full log's own copy
    assert _without_dumps(ours.out) == _without_dumps(theirs.out)


class _Nous(BaseHTTPRequestHandler):
    """Nous storage: mints an upload URL on itself, keeps what is put there."""

    puts: list[bytes]

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        asked = json.loads(self.rfile.read(length))
        body = json.dumps({"uploadUrl": f"http://127.0.0.1:{self.server.server_port}/put/1", "id": "u1",
                           "viewUrl": "https://view.example/u1", "expiresAt": "2026-12-27T00:00:00Z",
                           "asked": asked}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PUT(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        type(self).puts.append(self.rfile.read(length))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def nous() -> Iterator[tuple[str, list[bytes]]]:
    handler = type("Nous", (_Nous,), {"puts": []})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", handler.puts
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("flags", [[], ["--no-redact"]], ids=" ".join)
def test_nous_upload_matches_main(flags: list[str], tmp_path: Path, nous: tuple[str, list[bytes]]) -> None:
    base, puts = nous
    environ = {"HERMES_DIAGNOSTICS_BASE_URL": base, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1",
               "HTTPS_PROXY": "", "HTTP_PROXY": ""}
    # errors.log present and empty, as every start of `main` leaves it (its logging creates the file).
    logs = {"agent.log": LOG, "errors.log": "", "desktop.log": "2026-12-10 10:00:00,001 INFO hermes: desktop line\n"}
    theirs, ours = _both(tmp_path, ["debug", "share", "--nous", "--yes", *flags], environ, logs=logs)
    assert (ours.out, ours.code) == (theirs.out, theirs.code)
    assert len(puts) == 2
    envelopes = [json.loads(gzip.decompress(put)) for put in puts]
    for envelope in envelopes:
        envelope.pop("created")
        envelope["files"] = {name: _without_dumps(text) for name, text in envelope["files"].items()}
    assert envelopes[1] == envelopes[0]
    assert set(envelopes[0]["files"]) == {"report", "agent.log", "desktop.log"}


def _summary(side: str, root: Path) -> str:
    env = {"HOME": str(root / "u"), "HERMES_HOME": str(root / "h"), "PATH": "/usr/bin:/bin", "TZ": "UTC"}
    if side == "main":
        base = environment()
        env.update({k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
        code = "from hermes_cli.debug_summary import collect_public_summary as c; print(c(log_lines=200), end='')"
        command, cwd = [str(venv() / "bin" / "python"), "-c", code], CHECKOUT
    else:
        code = ("import os; from hermes.core.home import Home; from hermes.services import diagnostics as d; "
                "print(d.profile_summary(Home.at(os.environ['HERMES_HOME']), 'V', os.environ), end='')")
        command, cwd = [sys.executable, "-c", code], Path(__file__).resolve().parents[2]
    done = subprocess.run(command, env=env, cwd=cwd, capture_output=True, text=True, timeout=120, check=True)
    return done.stdout


def test_public_summary_matches_main(tmp_path: Path) -> None:
    logs = {"agent.log": LOG, "errors.log": LOG, "update.log": ""}
    texts = []
    for side in ("main", "new"):
        root = _home(tmp_path / side, logs=logs)
        lines = _summary(side, root).splitlines()
        # The install's own lines: its version and kind.
        texts.append([line for line in lines if not line.startswith(("hermes:", "install_kind:"))])
    assert texts[1] == texts[0]
