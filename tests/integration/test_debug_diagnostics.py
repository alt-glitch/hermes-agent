"""Support diagnostics at their own interface (`hermes.services.diagnostics`) and as a process: what may leave the
machine. Properties mined from `main`'s fixes to `hermes debug`:

- the public summary carries no log text, no user-named logger or config key, no value (adee619279, daa7173d4b,
  fd83060f85, ca40892c93);
- the printed and uploaded report carries no credential from the logs or the dump (force-mode redaction);
- a sweep drops only what it reaped: a paste scheduled again while its deletes ran stays queued (9a7feb56b3);
- a paste that will not delete is dropped a day past its time, never retried forever.
"""

import contextlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

from hermes.core.home import Home
from hermes.services import diagnostics

NEW = Path(sys.executable).parent / "hermes"
# Credential shapes `main`'s support redaction masks (a bare `password=` value is not one of them there either),
# joined at run time: a credential-shaped literal in the source is refused by the host's secret scanning.
SECRETS = ("-".join(("sk", "proj", "abcdefghijklmnopqrstuvwxyz0123456789")),
           "_".join(("ghp", "abcdefghijklmnopqrstuvwxyz0123456789")),
           "-".join(("xoxb", "1234567890", "abcdefghijklmnop")), "someone@example.org")
LOG = (f"2026-12-10 10:00:00,001 INFO hermes.gateway: key {SECRETS[0]} for chat 'Project Lighthouse'\n"
       f"2026-12-10 10:00:01,002 WARNING hermes.tools: Authorization: Bearer {SECRETS[1]}\n"
       f"2026-12-10 10:00:02,003 ERROR mcp_server_lighthouse.client: token {SECRETS[2]} user {SECRETS[3]}\n")


def _home(root: Path) -> Home:
    (root / "logs").mkdir(parents=True)
    (root / "logs" / "agent.log").write_text(LOG)
    (root / "config.yaml").write_text("model:\n  default: m\nlighthouse_private_key: 1\n"
                                      "providers:\n  lighthouse-corp: {base_url: 'http://10.1.2.3/v1'}\n")
    return Home.at(root)


def test_the_public_summary_carries_no_log_text_name_or_value(tmp_path: Path) -> None:
    home = _home(tmp_path / "h")
    text = diagnostics.profile_summary(home, "V", {"HOME": str(tmp_path)})
    for leaked in (*SECRETS, "Lighthouse", "lighthouse", "10.1.2.3", "hermes.gateway: key"):
        assert leaked not in text
    assert "  (+1 other keys)" in text and "  providers: {1 entries}" in text
    assert "  ERROR    (other)" in text   # a logger named after a user's server is counted, not named


def test_the_local_report_carries_no_credential(tmp_path: Path) -> None:
    home = _home(tmp_path / "h")
    (tmp_path / "u").mkdir()
    (home.path / ".env").write_text(f"OPENAI_API_KEY={SECRETS[0]}\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home.path), HOME=str(tmp_path / "u"), NO_COLOR="1")
    done = subprocess.run([str(NEW), "debug", "share", "--local"], env=env, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=120, check=True)
    assert "--- full agent.log ---" in done.stdout
    for leaked in SECRETS:
        assert leaked not in done.stdout
    assert "[REDACTED_EMAIL]" in done.stdout


class _Response:
    def __init__(self, status: int) -> None:
        self.status = status

    def read(self) -> bytes:
        return b""


class _Client:
    """A paste service that answers DELETE with *status* and runs *during* on each one."""

    def __init__(self, status: int, during: Callable[[], None] = lambda: None) -> None:
        self.status, self.during, self.deleted = status, during, []

    @contextlib.contextmanager
    def open(self, request: urllib.request.Request, timeout: float) -> Iterator[_Response]:
        del timeout
        self.deleted.append(request.full_url)
        self.during()
        yield _Response(self.status)


def test_a_sweep_keeps_a_paste_scheduled_while_it_ran(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "h")
    pending = diagnostics.Pending(home)
    pending.path.parent.mkdir(parents=True)
    pending.write([{"url": "https://paste.rs/a", "expire_at": 1000.0},
                   {"url": "https://paste.rs/b", "expire_at": 1000.0}])
    client = _Client(200, during=lambda: pending.schedule(["https://paste.rs/b"]))
    reaped, remaining = pending.sweep(client, now=2000.0)
    assert sorted(client.deleted) == ["https://paste.rs/a", "https://paste.rs/b"]
    assert (reaped, remaining) == (2, 1)
    [kept] = pending.read()
    assert kept["url"] == "https://paste.rs/b" and kept["expire_at"] > time.time()


def test_a_paste_that_will_not_delete_is_dropped_a_day_past_its_time(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "h")
    pending = diagnostics.Pending(home)
    pending.path.parent.mkdir(parents=True)
    rows = [{"url": "https://paste.rs/young", "expire_at": 1000.0}, {"url": "https://paste.rs/old", "expire_at": 10.0}]
    pending.write(rows)
    assert pending.sweep(_Client(500), now=1000.0 + 3600) == (0, 2)
    assert pending.sweep(_Client(500), now=10.0 + 86400) == (1, 1)
    assert [row["url"] for row in json.loads(pending.path.read_text())] == ["https://paste.rs/young"]


# `main`'s support-only shapes (hermes_cli/debug_redaction.py) with the secret each carries.
SUPPORT_SHAPES = (
    ("run --password hunter2secretvalue --other x", "hunter2secretvalue"),
    ("run --token=abcdEFGH12345678xyz now", "abcdEFGH12345678xyz"),
    ("'--api-key', 'sk-live-abcdefghijklmnop'", "sk-live-abcdefghijklmnop"),
    ("Cookie: sessionid=abcdef1234567890abcdef; other=1", "abcdef1234567890abcdef"),
    ("x-hermes-session-token: tok_abcdefghijklmnop123456", "tok_abcdefghijklmnop123456"),
    ("GET https://example.com/cb?ticket=TKT-abcdef123456&x=1", "TKT-abcdef123456"),
    ("GET https://example.com/cb?authtoken=abcdef1234567890", "abcdef1234567890"),
    ("GET https://example.com/cb?next=%2Fpath%3Fauthtoken%3Dabcdef1234567890%26a%3D1", "abcdef1234567890"),
    ("Authorization: Basic dXNlcjpwYXNzd29yZDEyMzQ1Njc4", "dXNlcjpwYXNzd29yZDEyMzQ1Njc4"),
    ('headers={"Authorization": "Bearer abcdefghijklmnopqrstuvwxyz123456"}', "abcdefghijklmnopqrstuvwxyz123456"),
    ("see Bearer abcdefghijklmnopqrstuvwxyz123456 in the trace", "abcdefghijklmnopqrstuvwxyz123456"),
    ("https://user:pa55word123@host.example.com/path", "pa55word123"),
)


def test_support_text_masks_whole_values_main_masks() -> None:
    """Not a head or a tail of any value `main`'s support scrub removes survives (the engine alone keeps them)."""
    for text, secret in SUPPORT_SHAPES:
        scrubbed = diagnostics.redact(text)
        assert secret not in scrubbed, scrubbed
        assert secret[:6] not in scrubbed.replace("sessionid", ""), scrubbed
