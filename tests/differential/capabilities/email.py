"""Email: both adapters against `tests/integration/email_standin.py` (an IMAP inbox and an SMTP server).

Compared: each mail the SMTP server was handed while the case ran: the envelope (MAIL FROM, RCPT TO),
From, To, Subject, In-Reply-To, References, and every part (content type, the file name the reader is
shown, the bytes; the text of a text part), and what each side returned. Message-ID and Date are minted
by each side and are left out; the Message-ID's domain is compared. Inbound: one mail with one
attachment that arrives after each adapter's first login (mail that comes in while the gateway runs),
read by `main`'s poll loop (connect starts it) and by the rewrite's `listen`; compared as the model
gets it (kind, mime, text, bytes).
"""

import asyncio
import json
from pathlib import Path
from typing import Any

from tests.integration.email_standin import StandIn, mail

from capabilities.harness import FILES, Rig, Step, digest, file, inbound, linked, pictures
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings
from hermes.gateway.platforms.email import EmailAdapter, create
from hermes.gateway.types import ids

PLATFORM = "email"
ALICE = "alice@example.com"
EXTRA = {"imap_security": "plain", "smtp_security": "plain"}

CASES = {
    "outbound:image": file("image", "photo.png"),
    "linked:image": linked("photo.png", "a photo"),
    "outbound:pictures": pictures(("photo.png", "a chart"), ("dance.gif", ""), "photo.jpg", ("photo.jpg", "a cat")),
    "outbound:document": file("document", "report.pdf"),
    "inbound:image": inbound("image/png", "photo.png", "a picture"),
    "inbound:document": inbound("application/pdf", "report.pdf", "the report"),
}

MAIN = r'''
import asyncio, json, os
from gateway.config import PlatformConfig
from plugins.platforms.email.adapter import EmailAdapter


async def make(case):
    os.environ.update(json.loads(case["url"]))   # the stand-in's account, as variables
    adapter = EmailAdapter(PlatformConfig(enabled=True, extra=case["extra"]))
    adapter.set_authorization_check(lambda *a, **k: True)
    adapter.seen = asyncio.get_running_loop().create_future()

    async def capture(event):
        if not adapter.seen.done():
            adapter.seen.set_result(event)
    adapter.handle_message = capture
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def inbound(adapter, case):
    return await asyncio.wait_for(adapter.seen, 30)
'''


def env(standin: StandIn) -> dict[str, str]:
    return {"EMAIL_ADDRESS": standin.state.address, "EMAIL_PASSWORD": standin.state.password,
            "EMAIL_IMAP_HOST": "127.0.0.1", "EMAIL_IMAP_PORT": str(standin.imap_port),
            "EMAIL_SMTP_HOST": "127.0.0.1", "EMAIL_SMTP_PORT": str(standin.smtp_port), "EMAIL_POLL_INTERVAL": "60",
            "EMAIL_AUTHSERV_ID": "mx.test", "EMAIL_ALLOW_ALL_USERS": "true"}


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    if step.op == "inbound":
        name = step.args["name"]
        raw = mail(sender=f"Alice <{ALICE}>", subject="Files", body=step.args["text"], message_id="<in-1@example.com>",
                   attachments=((name, step.args["mime"], FILES[name]),))
        standin.deliver(raw, after_logins=2)


def received(standin: StandIn, step: Step) -> list[dict[str, Any]]:
    out = []
    for (sender, recipients), message in zip(standin.envelopes(), standin.sent(), strict=True):
        parts = []
        for part in message.walk():
            if part.is_multipart():
                continue
            payload = part.get_payload(decode=True)
            data = payload if isinstance(payload, bytes) else b""
            text = data.decode() if part.get_content_maintype() == "text" else None
            parts.append({"type": part.get_content_type(), "name": part.get_filename(), "digest": digest(data),
                          "text": text})
        out.append({"envelope": [sender, recipients], "from": message["From"], "to": message["To"],
                    "subject": message["Subject"], "in_reply_to": message["In-Reply-To"],
                    "references": message["References"], "id_domain": str(message["Message-ID"]).split("@")[-1],
                    "parts": parts})
    return out


def ours(standin: StandIn) -> EmailAdapter:
    return create(PlatformSettings(PLATFORM, extra=EXTRA, secrets=env(standin)), None)  # ty: ignore[invalid-argument-type]


async def read_inbound(adapter: Any, standin: StandIn, step: Step) -> tuple[Inbound, bytes]:
    got: asyncio.Future[Inbound] = asyncio.get_running_loop().create_future()

    async def sink(found: Inbound) -> None:
        if not got.done():
            got.set_result(found)

    listening = asyncio.ensure_future(adapter.listen(sink))
    try:
        found = await asyncio.wait_for(got, 30)
    finally:
        await adapter.close()
        await listening
    return found, await adapter.fetch(found.media[0], 1 << 20)


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=StandIn, url=lambda s: json.dumps(env(s)), main_setup=MAIN, ours=ours,
    chat=ChatRef(PLATFORM, ids.chat_id(ALICE), ChatType.DM), received=received, prepare=prepare,
    ours_inbound=read_inbound, main_extra=lambda step: {"extra": EXTRA},
)
