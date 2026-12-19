"""Email: an IMAP inbox polled for new mail, replies over SMTP, with the standard library.

Configured by `EMAIL_ADDRESS`, `EMAIL_PASSWORD`, `EMAIL_IMAP_HOST`, `EMAIL_SMTP_HOST` (each also as
`address`, `imap_host`, `smtp_host` in the platform's block), with `EMAIL_IMAP_PORT` (993),
`EMAIL_SMTP_PORT` (587), `EMAIL_{IMAP,SMTP}_SECURITY` (`tls`, `starttls`, `plain`; SMTP defaults to
`tls` on 465, else `starttls`), `EMAIL_{IMAP,SMTP}_TLS_VERIFY`, `EMAIL_POLL_INTERVAL` (15 s),
`EMAIL_AUTHSERV_ID` / `authserv_id`, `EMAIL_TRUST_FROM_HEADER` / `require_authenticated_sender`,
`skip_attachments`, and `EMAIL_HOME_ADDRESS` for notices.

In: the first connect takes every message already in the inbox as old (only mail that arrives later
is answered); each poll reads the UNSEEN messages not handled yet. Their headers are read first,
and mail from ourselves, from automated senders (`noreply@`, `Auto-Submitted`, bulk `Precedence`,
`List-Unsubscribe`, ...) or whose `From:` the user's receiving server does not vouch for
(`sender.verify`) is marked seen and dropped without its body being downloaded. The rest becomes
one DM per sender: the chat is the sender's address, the message id its `Message-ID`, the text
`[Subject: ...]` and the body (no subject line for a `Re:`), the plain-text part or the HTML part
with its tags stripped. Attachments are files the gateway fetches by UID and part. A message is
marked seen after the gateway admitted it.

Out: one mail per part, plain text (the model is asked not to write Markdown), `Re: <subject>` of
the sender's last mail, `In-Reply-To`/`References` to it, a `Message-ID` on our domain; a file is
an attachment. Lengths are characters, 50,000 per mail.
"""

import asyncio
import contextlib
import email
import email.utils
import logging
import re
import smtplib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from email import encoders
from email.header import decode_header
from email.message import Message
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.parser import BytesHeaderParser
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.i18n import Strings
from hermes.core.scalars import parse_bool, parse_int
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.platforms.email import sender as _sender
from hermes.gateway.platforms.email.mailbox import Account, Mailbox, Server, quit_quietly, smtp_session
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Identity,
    ImageLinks,
    Inbound,
    MediaKind,
    MediaRef,
    Outbound,
    OutImage,
    OutPictures,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.email")

PICTURES = 100   # `main` sent a reply's whole batch in one mail
CAPS = AdapterCaps(max_len=50_000, files=frozenset({MediaKind.IMAGE, MediaKind.DOCUMENT}),
                   image_links=ImageLinks.NATIVE, pictures=PICTURES)
_ENGLISH = Strings()
# Only these headers are needed to turn a sender away; one byte past the cap is asked for, so a
# truncated answer is refused instead of trusted.
_HEADER_CAP = 64 * 1024
_PREFLIGHT = (f"(BODY.PEEK[HEADER.FIELDS (FROM AUTHENTICATION-RESULTS "
              f"{' '.join(name.upper() for name in _sender.AUTOMATED_HEADERS)})]<0.{_HEADER_CAP + 1}>)")
_IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp"})
_SECURITY = {"tls": "tls", "ssl": "tls", "implicit": "tls", "starttls": "starttls", "plain": "plain", "none": "plain"}
# Charset labels mail carries that Python has no codec for (QQ Mail's RFC 1428 placeholders), and
# GBK/GB2312 read as their superset so the extensions decode.
_CHARSETS = {"unknown-8bit": "utf-8", "unknown": "utf-8", "x-unknown": "utf-8", "default": "utf-8",
             "ansi_x3.110-1983": "latin-1", "cp-850": "cp850", "gb2312": "gb18030", "gbk": "gb18030",
             "ks_c_5601-1987": "cp949"}
_HTML = ((re.compile(r"<br\s*/?>", re.IGNORECASE), "\n"), (re.compile(r"<p[^>]*>", re.IGNORECASE), "\n"),
         (re.compile(r"</p>", re.IGNORECASE), "\n"), (re.compile(r"<[^>]+>"), ""), (re.compile(r"&nbsp;"), " "),
         (re.compile(r"&amp;"), "&"), (re.compile(r"&lt;"), "<"), (re.compile(r"&gt;"), ">"),
         (re.compile(r"\n{3,}"), "\n\n"))
_OPT_OUT = ("set platforms.email.require_authenticated_sender: false (or EMAIL_TRUST_FROM_HEADER=true) to accept "
            "the risk.")
_HINTS = {_sender.NO_HEADER: " If your mail server does not stamp Authentication-Results, " + _OPT_OUT,
          _sender.UNTRUSTED: " Check that platforms.email.authserv_id (EMAIL_AUTHSERV_ID) names your mail server."}


@dataclass(frozen=True, slots=True)
class Policy:
    poll_every: float = 15.0
    authenticate: bool = True
    authserv_id: str = ""
    skip_attachments: bool = False


@dataclass(frozen=True, slots=True)
class _Mail:
    uid: str
    message: Message


class EmailAdapter:
    caps = CAPS

    def __init__(self, account: Account, policy: Policy) -> None:
        self.account = account
        self.policy = policy
        self.mailbox = Mailbox(account)
        self.seen: set[str] | None = None
        # The sender's last mail (subject, Message-ID): what a reply's subject and threading follow.
        self.threads: dict[str, tuple[str, str]] = {}
        self._closed = asyncio.Event()
        self._warned_pin = False

    @property
    def me(self) -> str:
        return _sender.fold(self.account.address)

    async def connect(self) -> Identity:
        self._closed.clear()
        await asyncio.to_thread(self._probe)
        if self.policy.authenticate and not self.policy.authserv_id and not self._warned_pin:
            self._warned_pin = True
            log.warning("email %s: %s. Set EMAIL_AUTHSERV_ID (or platforms.email.authserv_id) to the receiving "
                        "MTA's exact authserv-id, or %s", self.account.address, _sender.NO_PIN, _OPT_OUT)
        return Identity(self.account.address, self.account.address)

    def _probe(self) -> None:
        """Log in to both servers. The first time, every message already there counts as old; after
        a reconnect the old set stands, so mail that arrived meanwhile is still answered."""
        try:
            with self.mailbox.session() as imap:
                if self.seen is None:
                    self.seen = set(self.mailbox.uids(imap, "ALL"))
                    log.info("email: %d existing messages skipped", len(self.seen))
        except Exception as error:
            raise ConnectionError(f"IMAP connection to {self.account.imap.host}:{self.account.imap.port} failed: "
                                  f"{error}") from None
        try:
            quit_quietly(smtp_session(self.account))
        except smtplib.SMTPAuthenticationError as error:
            raise Fatal(f"SMTP authentication failed for {self.account.address}: {error}. Check EMAIL_PASSWORD "
                        "(for Gmail/Outlook this must be an app password, not the account password).") from None
        except (OSError, smtplib.SMTPException) as error:
            raise ConnectionError(f"SMTP connection to {self.account.smtp.host} failed: {error}") from None

    async def listen(self, sink: Sink) -> None:
        while not self._closed.is_set():
            mails = await asyncio.to_thread(self._poll)
            handled: list[str] = []
            for mail in mails:
                inbound = self._inbound(mail)
                if inbound is not None:
                    await sink(inbound)
                handled.append(mail.uid)
            if handled:
                await asyncio.to_thread(self._mark, handled)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._closed.wait(), self.policy.poll_every)

    def _poll(self) -> list[_Mail]:
        """The new mail worth answering, in UID order; what is turned away is marked seen here."""
        assert self.seen is not None
        found: list[_Mail] = []
        with self.mailbox.session() as imap:
            refused: list[str] = []
            for uid in self.mailbox.uids(imap, "UNSEEN"):
                if uid in self.seen:
                    continue
                head = self.mailbox.fetch(imap, uid, _PREFLIGHT)
                if head is None or len(head) > _HEADER_CAP or not self._welcome(BytesHeaderParser().parsebytes(head)):
                    refused.append(uid)
                    continue
                body = self.mailbox.fetch(imap, uid, "(BODY.PEEK[])")
                if body is None:
                    continue   # refused this time: the next poll asks again
                found.append(_Mail(uid, email.message_from_bytes(body)))
            self.mailbox.mark_seen(imap, refused)
            self.seen.update(refused)
        return found

    def _mark(self, uids: list[str]) -> None:
        assert self.seen is not None
        self.seen.update(uids)
        with self.mailbox.session() as imap:
            self.mailbox.mark_seen(imap, uids)

    def _welcome(self, message: Message) -> bool:
        """Whether mail with these headers may reach the gateway at all."""
        sender = _sender.address(message.get("From", ""))
        if not sender or sender == self.me or _sender.automated(sender, dict(message.items())):
            log.debug("email: mail from %r dropped (no sender, ourselves or automated)", sender)
            return False
        if not self.policy.authenticate:
            return True
        trusted, why = _sender.verify(message, sender, authserv_id=self.policy.authserv_id)
        if not trusted:
            hint = _HINTS.get(why)
            level = logging.WARNING if hint else logging.DEBUG
            log.log(level, "email: dropping mail with unauthenticated From %s (%s).%s", sender, why, hint or "")
        return trusted

    def _inbound(self, mail: _Mail) -> Inbound | None:
        message = mail.message
        if not self._welcome(message):
            return None
        sender = _sender.address(message.get("From", ""))
        shown = _header(message.get("From", ""))
        name = (shown.split("<")[0].strip().strip('"') if "<" in shown else shown) or sender
        subject = _header(message.get("Subject", "(no subject)"))
        message_id = str(message.get("Message-ID", "") or "")
        body = _body(message).strip()
        text = f"[Subject: {subject}]\n\n{body}" if subject and not subject.startswith("Re:") else body
        self.threads[sender] = (subject, message_id)
        return Inbound(
            chat=ChatRef("email", ids.chat_id(sender), ChatType.DM, name=name),
            sender=Sender(ids.user_id(sender), name),
            message_id=ids.platform_message_id(message_id or f"imap-{mail.uid}"), text=text or "(empty email)",
            at=_date(message),
            media=() if self.policy.skip_attachments else _media(mail),
            reply_to=ids.platform_message_id(answered) if (answered := str(message.get("In-Reply-To", "") or ""))
            else None)

    # --- out ---------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        recipient = out.target.chat.chat_id
        attachments: list[Path] = []
        if isinstance(out.native, OutImage | OutPictures):   # one mail (`main`'s `send_multiple_images`)
            items = out.native.items if isinstance(out.native, OutPictures) else (out.native,)
            parts: list[str] = []
            for item in items:   # a linked picture in the body, never downloaded; a file attached
                caption = item.alt if isinstance(item, OutImage) else item.caption
                parts += [caption] if caption else []
                if isinstance(item, OutImage):
                    parts.append(_ENGLISH("platform.email.image_line", url=item.url))
                elif Path(item.path).exists():
                    attachments.append(Path(item.path))
                else:
                    log.warning("email: skipping a picture that is gone: %s", item.path)
            body = "\n\n".join(parts)
            if not body and not attachments:
                return SendResult.refused("none of the pictures is left to send")
        elif out.file is None:
            body = out.text
        else:
            body, attachments = out.file.caption or out.text, [Path(out.file.path)]
        try:
            message = self._compose(recipient, body, out.target.reply_to, attachments)
        except OSError as error:
            return SendResult.refused(f"cannot attach: {error}")
        return await asyncio.to_thread(self._deliver, message)

    def _compose(self, recipient: str, body: str, reply_to: str | None, attachments: list[Path]) -> MIMEMultipart:
        message = MIMEMultipart()
        subject, last = self.threads.get(recipient, ("Hermes Agent", ""))
        # A mail without a Message-ID has an id of ours (`imap-<uid>`), which must not become a header.
        original = reply_to if reply_to and not reply_to.startswith("imap-") else last
        domain = self.account.address.rsplit("@", 1)[-1] if "@" in self.account.address else ""
        message["From"] = self.account.address
        message["To"] = recipient
        message["Subject"] = subject if subject.startswith("Re:") else f"Re: {subject}"
        if original:
            message["In-Reply-To"] = original
            message["References"] = original
        message["Date"] = email.utils.formatdate(localtime=True)
        message["Message-ID"] = f"<hermes-{uuid.uuid4().hex[:12]}@{domain or 'localhost'}>"
        if body or not attachments:
            message.attach(MIMEText(body, "plain", "utf-8"))
        for attachment in attachments:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(attachment.read_bytes())
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", "attachment", filename=attachment.name)
            message.attach(part)
        return message

    def _deliver(self, message: MIMEMultipart) -> SendResult:
        """Connect and log in (a failure there sent nothing), then hand the mail over (a failure
        with no answer from the server may have delivered it)."""
        try:
            smtp = smtp_session(self.account)
        except (OSError, smtplib.SMTPException) as error:
            return SendResult.refused(f"SMTP: {error}")
        try:
            smtp.send_message(message)
        except smtplib.SMTPRecipientsRefused as error:
            return SendResult.refused(f"SMTP refused the recipient: {error.recipients}")
        except smtplib.SMTPResponseException as error:
            return SendResult.refused(f"SMTP {error.smtp_code}: {error.smtp_error!r}")
        except (OSError, smtplib.SMTPException) as error:
            return SendResult.unknown(f"SMTP: {type(error).__name__}: {error}")
        finally:
            quit_quietly(smtp)
        return SendResult.ok(str(message["Message-ID"]))

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("email has no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("a sent mail cannot be edited")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        uid, _, index = media.ref.partition("/")
        return await asyncio.to_thread(self._part, uid, int(index), limit)

    def _part(self, uid: str, index: int, limit: int) -> bytes:
        with self.mailbox.session() as imap:
            raw = self.mailbox.fetch(imap, uid, "(BODY.PEEK[])")
        if raw is None:
            raise LookupError(f"mail {uid} is no longer in the inbox")
        parts = _attachments(email.message_from_bytes(raw))
        if index >= len(parts):
            raise LookupError(f"mail {uid} has no attachment {index}")
        data = parts[index][1].get_payload(decode=True)
        payload = data if isinstance(data, bytes) else b""
        if len(payload) > limit:
            raise ValueError(f"the file is larger than {limit} bytes")
        return payload

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("a sent mail cannot be looked up")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()


def _decode(payload: bytes, charset: str | None) -> str:
    """Bytes in a mail's declared charset; never raises (an unknown codec falls back)."""
    label = (charset or "utf-8").strip().strip("\"'").lower() or "utf-8"
    for candidate in (_CHARSETS.get(label, label), "utf-8"):
        try:
            return payload.decode(candidate, errors="replace")
        except (LookupError, ValueError):
            continue
    return payload.decode("latin-1", errors="replace")


def _header(raw: object) -> str:
    """An RFC 2047 header as text; never raises."""
    try:
        parts = decode_header(str(raw))
    except Exception:
        return str(raw)
    return " ".join(_decode(part, charset) if isinstance(part, bytes) else part for part, charset in parts)


def _first(message: Message, kind: str) -> str:
    for part in message.walk():
        if "attachment" in str(part.get("Content-Disposition", "")) or part.get_content_type() != kind:
            continue
        if isinstance(payload := part.get_payload(decode=True), bytes) and payload:
            return _decode(payload, part.get_content_charset())
    return ""


def _body(message: Message) -> str:
    if message.is_multipart():
        html = _first(message, "text/html")
        return _first(message, "text/plain") or (_strip_html(html) if html else "")
    payload = message.get_payload(decode=True)
    text = _decode(payload, message.get_content_charset()) if isinstance(payload, bytes) and payload else ""
    return _strip_html(text) if message.get_content_type() == "text/html" else text


def _strip_html(html: str) -> str:
    for pattern, replacement in _HTML:
        html = pattern.sub(replacement, html)
    return html.strip()


def _attachments(message: Message) -> list[tuple[str, Message]]:
    """(file name, part) for each attached or inline file, in the order the mail holds them."""
    if not message.is_multipart():
        return []
    found: list[tuple[str, Message]] = []
    for part in message.walk():
        disposition, kind = str(part.get("Content-Disposition", "")), part.get_content_type()
        if "attachment" not in disposition and ("inline" not in disposition or kind in ("text/plain", "text/html")):
            continue
        name = _header(raw) if (raw := part.get_filename()) else f"attachment.{part.get_content_subtype() or 'bin'}"
        found.append((name, part))
    return found


def _media(mail: _Mail) -> tuple[MediaRef, ...]:
    refs: list[MediaRef] = []
    for index, (name, part) in enumerate(_attachments(mail.message)):
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or not payload:
            continue
        if Path(name).suffix.lower() in _IMAGE_SUFFIXES:
            if not _looks_like_image(payload):
                log.debug("email: %s is not an image; skipped", name)
                continue
            kind = MediaKind.IMAGE
        else:
            kind = MediaKind.DOCUMENT
        refs.append(MediaRef(kind, f"{mail.uid}/{index}", part.get_content_type(), name, len(payload)))
    return tuple(refs)


def _looks_like_image(data: bytes) -> bool:
    return (data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a"))
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


def _date(message: Message) -> float:
    try:
        return email.utils.parsedate_to_datetime(str(message.get("Date", ""))).timestamp()
    except (TypeError, ValueError, IndexError):
        return 0.0


def _security(value: Any, default: str) -> str:
    raw = str(value or "").strip().lower().replace("-", "").replace("_", "")
    if raw and raw not in _SECURITY:
        log.warning("unknown email security mode %r; using %r", value, default)
    return _SECURITY.get(raw, default)


def create(settings: PlatformSettings, home: Home) -> EmailAdapter:
    extra = settings.extra

    def setting(env: str, key: str) -> str:
        return str(settings.env(env) or extra.get(key) or "").strip()

    def verify(env: str, key: str) -> bool:
        return parse_bool(settings.env(env), default=parse_bool(extra.get(key), default=True))

    address, password = setting("EMAIL_ADDRESS", "address"), settings.secret("EMAIL_PASSWORD")
    imap_host, smtp_host = setting("EMAIL_IMAP_HOST", "imap_host"), setting("EMAIL_SMTP_HOST", "smtp_host")
    missing = [name for name, value in (("EMAIL_ADDRESS", address), ("EMAIL_PASSWORD", password),
                                        ("EMAIL_IMAP_HOST", imap_host), ("EMAIL_SMTP_HOST", smtp_host)) if not value]
    if missing or password is None:
        raise Fatal(f"Not configured — missing {', '.join(missing)}. Set it via `hermes gateway setup` (env) or "
                    "platforms.email in config.yaml.")
    smtp_port = parse_int((settings.env("EMAIL_SMTP_PORT") or "").strip() or 587, 587)
    account = Account(
        address, password,
        imap=Server(imap_host, parse_int((settings.env("EMAIL_IMAP_PORT") or "").strip() or 993, 993),
                    _security(setting("EMAIL_IMAP_SECURITY", "imap_security"), "tls"),
                    verify("EMAIL_IMAP_TLS_VERIFY", "imap_tls_verify")),
        smtp=Server(smtp_host, smtp_port,
                    _security(setting("EMAIL_SMTP_SECURITY", "smtp_security"),
                              "tls" if smtp_port == 465 else "starttls"),
                    verify("EMAIL_SMTP_TLS_VERIFY", "smtp_tls_verify")))
    if "require_authenticated_sender" in extra:
        authenticate = bool(extra["require_authenticated_sender"])
    else:
        authenticate = not parse_bool(settings.env("EMAIL_TRUST_FROM_HEADER"), default=False)
    policy = Policy(
        poll_every=float(parse_int((settings.env("EMAIL_POLL_INTERVAL") or "").strip() or 15, 15, lo=1)),
        authenticate=authenticate,
        authserv_id=str(extra.get("authserv_id") or settings.env("EMAIL_AUTHSERV_ID") or "").strip().lower(),
        skip_attachments=bool(extra.get("skip_attachments", False)))
    return EmailAdapter(account, policy)
