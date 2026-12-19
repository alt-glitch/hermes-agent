"""Email through the real gateway process against a local IMAP and SMTP server
(`email_standin.py`), with `tests/e2e/fake_provider.py` as the model.

What an email user sees: mail already in the inbox when the gateway starts is left alone; a new mail
is answered once, in its thread (`Re:` its subject, `In-Reply-To` it), and the model reads the
subject line and the body; the same mail delivered twice is answered once; mail from an automated
sender, from a sender the allowlist does not name, or whose `From:` the receiving server does not
vouch for gets no answer; an attachment reaches the model and a file the agent names goes back
attached; a refused password keeps the platform down and says why.
"""

import importlib.util
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from email_standin import StandIn, mail

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_email", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("posix")

type Start = Callable[..., tuple[StandIn, Path, Path]]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[Start]:
    procs: list[subprocess.Popen[bytes]] = []
    closers: list[Callable[[], None]] = []

    def start(steps: list[dict[str, Any]], *, before: tuple[bytes, ...] = (), refuse_smtp: bool = False,
              allow: str = "EMAIL_ALLOWED_USERS=alice@example.com", extra_yaml: str = "") -> tuple[StandIn, Path, Path]:
        standin = StandIn()
        standin.state.refuse_smtp = refuse_smtp
        closers.append(standin.close)
        for raw in before:
            standin.deliver(raw)
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        home.mkdir()
        server = fake_provider.serve(steps, log)
        closers.extend((server.server_close, server.shutdown))
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"platforms:\n  email:\n{extra_yaml}"
            "    extra:\n      imap_security: plain\n      smtp_security: plain\n")
        (home / ".env").write_text(
            f"OPENAI_API_KEY=sk-fake\nEMAIL_ADDRESS={standin.state.address}\n"
            f"EMAIL_PASSWORD={standin.state.password}\nEMAIL_IMAP_HOST=127.0.0.1\n"
            f"EMAIL_IMAP_PORT={standin.imap_port}\nEMAIL_SMTP_HOST=127.0.0.1\nEMAIL_SMTP_PORT={standin.smtp_port}\n"
            f"EMAIL_POLL_INTERVAL=1\nEMAIL_AUTHSERV_ID=mx.test\nEMAIL_HOME_ADDRESS=alice@example.com\n{allow}\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "EMAIL_"))}
        env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        procs.append(subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, cwd=home,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return standin, home, log

    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=20)
    for close in reversed(closers):
        close()


def _log_says(home: Path, text: str, timeout: float = 30) -> str:
    log = home / "logs" / "gateway.log"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if log.exists() and text in (content := log.read_text()):
            return content
        time.sleep(0.05)
    raise AssertionError(f"{text!r} never logged:\n" + (log.read_text() if log.exists() else ""))


def _text(message: Message) -> str:
    part = next(p for p in message.walk() if p.get_content_type() == "text/plain")
    payload = part.get_payload(decode=True)
    return payload.decode() if isinstance(payload, bytes) else ""


def _user_texts(log: Path) -> list[str]:
    """What the model was handed as the user's turns, oldest first (without the first-contact note)."""
    if not log.exists():
        return []
    rows = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    found: list[str] = []
    for row in rows:
        body = row.get("body", row)
        if not body.get("tools"):
            continue
        user = [m for m in body.get("messages", []) if m.get("role") == "user"]
        content = user[-1]["content"] if user else ""
        found.append(fake_provider.words(content if isinstance(content, str)
                                         else " ".join(p.get("text", "") for p in content)))
    return found


def test_new_mail_is_answered_once_in_its_thread(world: Start) -> None:
    old = mail(subject="Before you started", message_id="<old@example.com>")
    standin, home, log = world([{"text": "Here is the plan."}, {"text": "second"}], before=(old,))
    _log_says(home, "email connected as")
    first = mail(subject="Plan for Monday", body="What should I do first?", message_id="<m1@example.com>")
    standin.deliver(first)
    standin.wait(lambda: standin.sent())
    reply = standin.sent()[0]
    assert reply["To"] == "alice@example.com" and reply["From"] == "hermes@agent.test"
    assert reply["Subject"] == "Re: Plan for Monday"
    assert reply["In-Reply-To"] == "<m1@example.com>" and reply["References"] == "<m1@example.com>"
    assert reply["Message-ID"].startswith("<hermes-") and reply["Message-ID"].endswith("@agent.test>")
    assert _text(reply) == "Here is the plan."
    assert "[Subject: Plan for Monday]\n\nWhat should I do first?" in _user_texts(log)[0]
    standin.deliver(first)   # the same mail again, under a new UID
    standin.deliver(mail(subject="Re: Plan for Monday", body="thanks", message_id="<m2@example.com>"))
    standin.wait(lambda: len(standin.sent()) >= 2)
    time.sleep(2.5)
    assert len(standin.sent()) == 2
    texts = _user_texts(log)
    assert len(texts) == 2 and texts[1].endswith("thanks") and "[Subject:" not in texts[1]
    assert standin.seen()[1] is False   # the mail that was there before the gateway is left unread


def test_mail_the_gateway_must_not_answer(world: Start) -> None:
    standin, home, log = world([{"text": "for alice"}])
    _log_says(home, "email connected as")
    standin.deliver(mail(sender="noreply@example.com", message_id="<n1@example.com>"))
    standin.deliver(mail(sender="Alice <alice@example.com>", headers={"Auto-Submitted": "auto-replied"},
                         message_id="<n2@example.com>"))
    standin.deliver(mail(sender="Mallory <alice@example.com>", authserv="mx.mallory", message_id="<n3@example.com>"))
    standin.deliver(mail(sender="Bob <bob@example.com>", message_id="<n4@example.com>"))
    standin.deliver(mail(sender="Alice <alice@example.com>", body="real one", message_id="<n5@example.com>"))
    standin.wait(lambda: standin.sent())
    time.sleep(2.5)
    assert [m["In-Reply-To"] for m in standin.sent()] == ["<n5@example.com>"]
    assert len(_user_texts(log)) == 1
    assert all(standin.seen().values())   # every one of them is marked read
    content = (home / "logs" / "gateway.log").read_text()
    assert "unauthenticated From alice@example.com" in content


def test_strangers_are_ignored_unless_the_platform_opts_in(world: Start) -> None:
    """`main`'s email adapter ignores a sender it does not authorize unless `platforms.email.
    unauthorized_dm_behavior` says pair or decline (A:784-820); allowlist entries are compared in
    ASCII lower case (A:796-803)."""
    standin, home, log = world([{"text": "for alice"}], allow="EMAIL_ALLOWED_USERS=Alice@Example.COM")
    _log_says(home, "email connected as")
    standin.deliver(mail(sender="Bob <bob@example.com>", message_id="<s1@example.com>"))
    standin.deliver(mail(sender="Alice <alice@example.com>", body="hi", message_id="<s2@example.com>"))
    standin.wait(lambda: standin.sent())
    time.sleep(2.5)
    assert [m["In-Reply-To"] for m in standin.sent()] == ["<s2@example.com>"]   # nothing to bob, no pairing code
    assert _user_texts(log) and _user_texts(log)[-1].endswith("hi")


def test_a_stranger_gets_a_pairing_code_when_email_opts_in(world: Start) -> None:
    standin, home, _log = world([{"text": "never"}], allow="", extra_yaml="    unauthorized_dm_behavior: pair\n")
    _log_says(home, "email connected as")
    standin.deliver(mail(sender="Bob <bob@example.com>", message_id="<p1@example.com>"))
    standin.wait(lambda: standin.sent())
    assert standin.sent()[0]["To"] == "bob@example.com" and "pairing" in _text(standin.sent()[0]).lower()


def test_attachments_in_and_out(world: Start, tmp_path: Path) -> None:
    report = tmp_path / "report.txt"
    report.write_text("quarterly numbers")
    standin, home, log = world([{"text": f"Attached.\nMEDIA:{report}"}])
    _log_says(home, "email connected as")
    standin.deliver(mail(subject="Notes", body="see attached", message_id="<a1@example.com>",
                         attachments=(("notes.md", "text/markdown", b"# todo\n- ship it\n"),)))
    standin.wait(lambda: len(standin.sent()) >= 2)
    turn = _user_texts(log)[0]
    assert "see attached" in turn and "notes.md" in turn
    parts = [p for m in standin.sent() for p in m.walk() if p.get_filename()]
    assert [(p.get_filename(), p.get_payload(decode=True)) for p in parts] == [("report.txt", b"quarterly numbers")]


def test_a_refused_password_keeps_email_down(world: Start) -> None:
    standin, home, _log = world([], refuse_smtp=True)
    content = _log_says(home, "email stays down")
    assert "SMTP authentication failed for hermes@agent.test" in content and "app password" in content
    state = json.loads((home / "gateway_state.json").read_text())
    assert state["platforms"]["email"]["state"] == "fatal"
    standin.deliver(mail(message_id="<x@example.com>"))
    time.sleep(1.5)
    assert not standin.sent()
