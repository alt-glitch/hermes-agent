"""Email against `main`: the same mailbox, read and answered by `main`'s `EmailAdapter` and by the
rewrite's, must give the model the same turns and the sender the same replies.

A corpus of mails (new subjects and `Re:`, HTML-only bodies, encoded names and subjects, odd
charsets, attachments, automated senders, forged and authenticated `From:`) sits in a local IMAP
stand-in (`tests/integration/email_standin.py`); it arrives after each adapter's first login, as
mail that comes in while the gateway runs. `main` runs in its own interpreter (`HERMES_BASELINE`)
against one stand-in, the rewrite in-process against another. Compared per mail: whether it became
a turn, the chat and sender it was keyed to (the session key is `agent:main:email:dm:<chat>`), the
sender's name, the message id, the text, the message it answers, the kinds of its files; and per
reply: To, From, Subject, In-Reply-To, References and the body.

Also compared over generated `From:` values and `Authentication-Results` headers: the mailbox each
side reads from `From:`, and whether each side trusts it.
"""

import asyncio
import email
import random
import sys
from pathlib import Path
from typing import Any

from baseline import requires_baseline, run_baseline

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration"))
from email_standin import StandIn, mail

from hermes.gateway.config import PlatformSettings
from hermes.gateway.platforms.email import create
from hermes.gateway.platforms.email import sender as _sender
from hermes.gateway.types import Inbound, Outbound, ReplyTarget

pytestmark = requires_baseline

_GB = ("From: Wei <wei@example.com>\r\nTo: hermes@agent.test\r\nSubject: =?gb2312?b?xOO6ww==?=\r\n"
       "Authentication-Results: mx.test; dmarc=pass header.from=example.com\r\nMessage-ID: <gb@example.com>\r\n"
       "Content-Type: text/plain; charset=gb2312\r\nContent-Transfer-Encoding: base64\r\n\r\nxOO6w6OsysC956Gj\r\n")
_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

CORPUS: list[bytes] = [
    mail(subject="Plan for Monday", body="What should I do first?\n\n-- \nAlice", message_id="<c1@example.com>"),
    mail(subject="Re: Plan for Monday", body="ok thanks", message_id="<c2@example.com>",
         headers={"In-Reply-To": "<hermes-abc@agent.test>"}),
    mail(sender='"Doe, John" <john@example.com>', subject="HTML", html="<p>Hello&nbsp;<b>there</b></p><br>x &amp; y",
         message_id="<c3@example.com>", verdict="dmarc=pass header.from=example.com"),
    mail(sender="=?utf-8?q?J=C3=BCrgen?= <jurgen@example.com>", subject="=?utf-8?q?Gr=C3=BC=C3=9Fe?= aus Berlin",
         message_id="<c4@example.com>"),
    _GB.encode(),
    mail(subject="Files", body="see attached", message_id="<c5@example.com>",
         attachments=(("report.pdf", "application/pdf", b"%PDF-1.4 fake"), ("shot.png", "image/png", _PNG),
                      ("fake.png", "image/png", b"<html>not an image</html>"))),
    mail(sender="noreply@example.com", message_id="<c6@example.com>"),
    mail(subject="Digest", message_id="<c7@example.com>", headers={"Precedence": "bulk"}),
    mail(sender="Bob <bob@mail.example.com>", subject="spf", message_id="<c8@example.com>",
         verdict="spf=pass smtp.mailfrom=bounce@example.com"),
    mail(sender="Carol <carol@example.com>", subject="dkim elsewhere", message_id="<c9@example.com>",
         verdict="dkim=pass header.d=other.org"),
    mail(sender="Mallory <alice@example.com>", subject="forged", message_id="<c10@example.com>", authserv="mx.evil"),
    mail(sender="ALICE@Example.COM", subject="shouting", message_id="<c11@example.com>"),
    mail(sender="Dan <dan@example.com>", subject="", body="", message_id="<c12@example.com>"),
    mail(sender="hermes@agent.test", subject="from myself", message_id="<c13@example.com>"),
]

_MAIN = r"""
import asyncio, json, os, sys
cfg = json.load(sys.stdin)
os.environ.update(cfg["env"])
from gateway.config import PlatformConfig
from plugins.platforms.email.adapter import EmailAdapter

async def run():
    adapter = EmailAdapter(PlatformConfig(enabled=True, extra=cfg["extra"]))
    events = []
    async def capture(event):
        events.append(event)
    adapter.handle_message = capture
    assert await adapter.connect()
    for _ in range(100):
        await asyncio.sleep(0.1)
        if len(events) >= cfg["expect"]:
            break
    await asyncio.sleep(0.5)
    await adapter.disconnect()
    out = []
    for event in events:
        s = event.source
        out.append({"chat": s.chat_id, "user": s.user_id, "name": s.user_name, "chat_name": s.chat_name,
                    "type": s.chat_type, "id": event.message_id, "text": event.text,
                    "reply_to": event.reply_to_message_id, "files": sorted(event.media_types)})
        await adapter.send(s.chat_id, "Reply for " + event.message_id, reply_to=event.message_id)
    print(json.dumps(out))

asyncio.run(run())
"""


def _env(standin: StandIn) -> dict[str, str]:
    return {"EMAIL_ADDRESS": standin.state.address, "EMAIL_PASSWORD": standin.state.password,
            "EMAIL_IMAP_HOST": "127.0.0.1", "EMAIL_IMAP_PORT": str(standin.imap_port), "EMAIL_SMTP_HOST": "127.0.0.1",
            "EMAIL_SMTP_PORT": str(standin.smtp_port), "EMAIL_POLL_INTERVAL": "60", "EMAIL_AUTHSERV_ID": "mx.test",
            "EMAIL_ALLOW_ALL_USERS": "true"}


_EXTRA = {"imap_security": "plain", "smtp_security": "plain"}
_ACCEPTED = 9   # mails in the corpus either side turns into a message


def _stocked() -> StandIn:
    standin = StandIn()
    for raw in CORPUS:
        standin.deliver(raw, after_logins=2)   # after connect's login: mail that arrives while running
    return standin


def _ours(standin: StandIn) -> list[dict[str, Any]]:
    adapter = create(PlatformSettings("email", extra=_EXTRA, secrets=_env(standin)), None)  # ty: ignore[invalid-argument-type]

    async def run() -> list[Inbound]:
        got: list[Inbound] = []

        async def sink(inbound: Inbound) -> None:
            got.append(inbound)

        await adapter.connect()
        listening = asyncio.create_task(adapter.listen(sink))
        for _ in range(100):
            await asyncio.sleep(0.1)
            if len(got) >= _ACCEPTED:
                break
        await asyncio.sleep(0.5)
        await adapter.close()
        await listening
        for inbound in got:
            target = ReplyTarget(inbound.chat, inbound.message_id)
            await adapter.send(Outbound(target, "Reply for " + inbound.message_id))
        return got

    return [{"chat": i.chat.chat_id, "user": i.sender.id, "name": i.sender.name, "chat_name": i.chat.name,
             "type": i.chat.chat_type.value, "id": i.message_id, "text": i.text, "reply_to": i.reply_to,
             "files": sorted(m.mime or "" for m in i.media)} for i in asyncio.run(run())]


def _replies(standin: StandIn) -> list[dict[str, Any]]:
    return [{"to": m["To"], "from": m["From"], "subject": m["Subject"], "in_reply_to": m["In-Reply-To"],
             "references": m["References"],
             "body": next((p.get_payload(decode=True) for p in m.walk() if p.get_content_type() == "text/plain"), b"")
             .decode()} for m in standin.sent()]


def test_the_same_mailbox_gives_the_same_turns_and_replies() -> None:
    theirs_box, ours_box = _stocked(), _stocked()
    try:
        theirs = run_baseline(_MAIN, {"env": _env(theirs_box), "extra": _EXTRA, "expect": _ACCEPTED})
        ours = _ours(ours_box)
        assert len(theirs) == _ACCEPTED
        assert ours == theirs
        assert _replies(ours_box) == _replies(theirs_box)
        assert [m["Message-ID"].split("@")[1] for m in ours_box.sent()] == [
            m["Message-ID"].split("@")[1] for m in theirs_box.sent()]
    finally:
        theirs_box.close()
        ours_box.close()


_SENDER = r"""
import email, json, sys
from plugins.platforms.email.adapter import _extract_email_address, _verify_sender_authentication
out = []
for case in json.load(sys.stdin):
    message = email.message_from_string(case["raw"])
    found = _extract_email_address(case["from"])
    out.append([found, list(_verify_sender_authentication(message, found, authserv_id=case["pin"]))[0]])
print(json.dumps(out))
"""


def _sender_cases(count: int) -> list[dict[str, str]]:
    rng = random.Random(11)
    names = ['', 'Alice ', '"Doe, John" ', 'Doe, John ', '(c) ', 'a@x.com ', '"q\\"x" ', 'Bob (work) ']
    boxes = ['alice@example.com', 'ALICE@Example.COM', 'a@sub.example.com', 'a@x.com,b@y.com', 'victim"@evil.com',
             'bare', 'x@y@z', 'a:b@x.com', '\N{KELVIN SIGN}elvin@example.com', 'a@example.com.']
    methods = ['dmarc=pass', 'dmarc=fail', 'spf=pass', 'spf=softfail', 'dkim=pass', 'dkim=neutral']
    props = ['header.from=example.com', 'header.from=evil.com', 'header.d=example.com', 'header.d=sub.example.com',
             'header.d=other.org', 'smtp.mailfrom=bounce@example.com', 'smtp.mailfrom=x@evil.com',
             'header.from="example.com"', '(header.d=example.com)', 'reason="spf=pass header.d=example.com"']
    cases = []
    for _ in range(count):
        box = rng.choice(boxes)
        sender = rng.choice([f"{rng.choice(names)}<{box}>", box, f"{box} ({rng.choice(names)})"])
        clauses = [f"{rng.choice(methods)} {' '.join(rng.sample(props, rng.randint(0, 3)))}"
                   for _ in range(rng.randint(0, 3))]
        pin = rng.choice(["mx.test", "mx.test", "MX.test ", "mx.evil"])
        tops = [f"{pin.strip()}{rng.choice(['', ' 1', ' (comment; x)'])}; " + "; ".join(clauses)]
        if rng.random() < 0.3:
            tops.append("mx.test; dmarc=pass header.from=example.com")
        if rng.random() < 0.1:
            tops = []
        headers = "".join(f"Authentication-Results: {t}\r\n" for t in tops)
        cases.append({"from": sender, "raw": f"{headers}From: {sender}\r\n\r\nbody", "pin": "mx.test"})
    return cases


def test_the_sender_and_its_authentication_match_main() -> None:
    cases = _sender_cases(1000)
    theirs = run_baseline(_SENDER, cases)
    ours = []
    for case in cases:
        found = _sender.address(case["from"])
        ours.append([found, _sender.verify(email.message_from_string(case["raw"]), found, authserv_id=case["pin"])[0]])
    assert ours == theirs
    assert sum(1 for _, trusted in ours if trusted) > 20 and sum(1 for found, _ in ours if not found) > 20
