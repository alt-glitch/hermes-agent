"""A local stand-in for a mail account: an IMAP server holding an INBOX and an SMTP server that
keeps what it is handed. Plain TCP (the adapter is configured with `*_security: plain`).

IMAP speaks what `imaplib` sends: CAPABILITY, LOGIN, ID, SELECT, UID SEARCH (ALL, UNSEEN),
UID FETCH (`BODY.PEEK[HEADER.FIELDS (...)]<0.n>`, `BODY.PEEK[]`, `BODY[]`, `RFC822`), UID STORE
(`\\Seen`), NOOP, LOGOUT. A fetch without PEEK sets `\\Seen`, as a real server does. SMTP speaks
EHLO, AUTH PLAIN/LOGIN, MAIL, RCPT, DATA, RSET, NOOP, QUIT, and either can be told to refuse logins.
"""
from __future__ import annotations

import base64
import email
import email.policy
import re
import socketserver
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import EmailMessage, Message


@dataclass
class Stored:
    uid: int
    raw: bytes
    seen: bool = False
    after: int = 0   # visible once this many logins have happened (mail that arrives mid-run)


@dataclass
class State:
    address: str
    password: str
    inbox: list[Stored] = field(default_factory=list)
    sent: list[tuple[str, list[str], bytes]] = field(default_factory=list)
    imap_commands: list[str] = field(default_factory=list)
    refuse_login: bool = False
    refuse_smtp: bool = False
    next_uid: int = 1
    logins: int = 0
    lock: threading.Condition = field(default_factory=threading.Condition)


class StandIn:
    def __init__(self, address: str = "hermes@agent.test", password: str = "app-password") -> None:
        self.state = State(address, password)
        self.imap = _Server(("127.0.0.1", 0), _imap_handler(self.state))
        self.smtp = _Server(("127.0.0.1", 0), _smtp_handler(self.state))
        for server in (self.imap, self.smtp):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    @property
    def imap_port(self) -> int:
        return self.imap.server_address[1]

    @property
    def smtp_port(self) -> int:
        return self.smtp.server_address[1]

    def close(self) -> None:
        for server in (self.imap, self.smtp):
            server.shutdown()
            server.server_close()

    def deliver(self, raw: bytes, *, seen: bool = False, after_logins: int = 0) -> int:
        """Put a mail in the INBOX (visible from the *after_logins*-th IMAP login on)."""
        with self.state.lock:
            uid = self.state.next_uid
            self.state.next_uid += 1
            self.state.inbox.append(Stored(uid, raw, seen, after_logins))
            self.state.lock.notify_all()
            return uid

    def sent(self) -> list[Message]:
        with self.state.lock:
            return [email.message_from_bytes(raw) for _, _, raw in self.state.sent]

    def envelopes(self) -> list[tuple[str, list[str]]]:
        with self.state.lock:
            return [(sender, recipients) for sender, recipients, _ in self.state.sent]

    def seen(self) -> dict[int, bool]:
        with self.state.lock:
            return {stored.uid: stored.seen for stored in self.state.inbox}

    def wait(self, condition: Callable[[], object], timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.05)
        raise AssertionError("the stand-in never saw what the test waited for")


def mail(sender: str = "Alice <alice@example.com>", subject: str = "Hello", body: str = "Hi there",
         *, to: str = "hermes@agent.test", message_id: str | None = None, authserv: str | None = "mx.test",
         verdict: str = "dmarc=pass header.from=example.com", headers: dict[str, str] | None = None,
         attachments: tuple[tuple[str, str, bytes], ...] = (), html: str | None = None) -> bytes:
    """A mail as a receiving server would store it, `Authentication-Results` on top."""
    message = EmailMessage()
    if authserv is not None:
        message["Authentication-Results"] = f"{authserv}; {verdict}"
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message["Date"] = "Tue, 08 Dec 2026 10:00:00 +0000"
    message["Message-ID"] = message_id or f"<{time.monotonic_ns()}@example.com>"
    for name, value in (headers or {}).items():
        message[name] = value
    if html is not None:
        message.set_content(html, subtype="html")
    else:
        message.set_content(body)
    for name, kind, data in attachments:
        main, _, sub = kind.partition("/")
        message.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return message.as_bytes(policy=email.policy.SMTP)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def _imap_handler(state: State) -> type[socketserver.StreamRequestHandler]:
    class Handler(socketserver.StreamRequestHandler):
        def send(self, text: str | bytes) -> None:
            self.wfile.write(text if isinstance(text, bytes) else text.encode())

        def handle(self) -> None:
            self.send("* OK [CAPABILITY IMAP4rev1 ID AUTH=PLAIN] stand-in ready\r\n")
            while line := self.rfile.readline():
                tag, _, rest = line.decode().rstrip("\r\n").partition(" ")
                command, _, args = rest.partition(" ")
                with state.lock:
                    state.imap_commands.append(f"{command.upper()} {args}".strip())
                if not self.dispatch(tag, command.upper(), args):
                    return

        def dispatch(self, tag: str, command: str, args: str) -> bool:
            if command == "CAPABILITY":
                self.send(f"* CAPABILITY IMAP4rev1 ID AUTH=PLAIN\r\n{tag} OK done\r\n")
            elif command == "LOGIN":
                user, password = (part.strip('"') for part in args.split(" ", 1))
                if state.refuse_login or user != state.address or password != state.password:
                    self.send(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials\r\n")
                else:
                    with state.lock:
                        state.logins += 1
                    self.send(f"{tag} OK LOGIN completed\r\n")
            elif command == "ID":
                self.send(f'* ID ("name" "standin")\r\n{tag} OK ID completed\r\n')
            elif command == "SELECT":
                with state.lock:
                    count = len(state.inbox)
                self.send(f"* {count} EXISTS\r\n* 0 RECENT\r\n{tag} OK [READ-WRITE] SELECT completed\r\n")
            elif command == "UID":
                self.uid(tag, args)
            elif command == "NOOP":
                self.send(f"{tag} OK NOOP completed\r\n")
            elif command == "LOGOUT":
                self.send(f"* BYE logging out\r\n{tag} OK LOGOUT completed\r\n")
                return False
            else:
                self.send(f"{tag} BAD unknown command\r\n")
            return True

        def uid(self, tag: str, args: str) -> None:
            verb, _, rest = args.partition(" ")
            verb = verb.upper()
            with state.lock:
                inbox = [stored for stored in state.inbox if state.logins >= stored.after]
            if verb == "SEARCH":
                unseen = "UNSEEN" in rest.upper()
                found = [str(s.uid) for s in inbox if not (unseen and s.seen)]
                self.send(f"* SEARCH {' '.join(found)}\r\n{tag} OK SEARCH completed\r\n")
                return
            uid_text, _, what = rest.partition(" ")
            stored = next((s for s in inbox if str(s.uid) == uid_text), None)
            if stored is None:
                self.send(f"{tag} OK no such message\r\n")
                return
            position = inbox.index(stored) + 1
            if verb == "STORE":
                if "\\SEEN" in what.upper():
                    with state.lock:
                        stored.seen = "-FLAGS" not in what.upper()
                self.send(f"{tag} OK STORE completed\r\n")
                return
            item, data = _fetched(stored.raw, what)
            if "PEEK" not in what.upper():
                with state.lock:
                    stored.seen = True
            self.send(f"* {position} FETCH (UID {stored.uid} {item} {{{len(data)}}}\r\n".encode() + data + b")\r\n")
            self.send(f"{tag} OK FETCH completed\r\n")

    return Handler


def _fetched(raw: bytes, what: str) -> tuple[str, bytes]:
    upper = what.upper()
    if "HEADER.FIELDS" in upper:
        names = re.search(r"HEADER\.FIELDS \(([^)]*)\)", upper)
        wanted = set((names.group(1) if names else "").split())
        head = raw.split(b"\r\n\r\n", 1)[0].decode("utf-8", "replace")
        lines: list[str] = []
        keep = False
        for line in head.split("\r\n"):
            if line[:1] in (" ", "\t"):
                if keep:
                    lines.append(line)
                continue
            keep = line.split(":", 1)[0].upper() in wanted
            if keep:
                lines.append(line)
        data = ("\r\n".join(lines) + "\r\n\r\n").encode()
        part = re.search(r"<(\d+)\.(\d+)>", upper)
        if part:
            data = data[int(part.group(1)):int(part.group(1)) + int(part.group(2))]
        return f"BODY[HEADER.FIELDS ({' '.join(sorted(wanted))})]<0>", data
    if "RFC822" in upper:
        return "RFC822", raw
    return "BODY[]", raw


def _smtp_handler(state: State) -> type[socketserver.StreamRequestHandler]:
    class Handler(socketserver.StreamRequestHandler):
        def send(self, text: str) -> None:
            self.wfile.write(text.encode())

        def handle(self) -> None:
            self.send("220 standin ESMTP ready\r\n")
            sender, recipients = "", []
            while line := self.rfile.readline():
                text = line.decode().rstrip("\r\n")
                verb = text.split(" ", 1)[0].upper()
                if verb in ("EHLO", "HELO"):
                    self.send("250-standin\r\n250-AUTH PLAIN LOGIN\r\n250 8BITMIME\r\n")
                elif verb == "AUTH":
                    self.auth(text)
                elif verb == "MAIL":
                    sender, recipients = text.split(":", 1)[1].strip().strip("<>").split(">")[0], []
                    self.send("250 OK\r\n")
                elif verb == "RCPT":
                    recipients.append(text.split(":", 1)[1].strip().strip("<>"))
                    self.send("250 OK\r\n")
                elif verb == "DATA":
                    self.send("354 go ahead\r\n")
                    body = bytearray()
                    while (chunk := self.rfile.readline()) not in (b".\r\n", b""):
                        body += chunk[1:] if chunk.startswith(b"..") else chunk
                    with state.lock:
                        state.sent.append((sender, recipients, bytes(body)))
                        state.lock.notify_all()
                    self.send("250 OK queued\r\n")
                elif verb == "QUIT":
                    self.send("221 bye\r\n")
                    return
                else:
                    self.send("250 OK\r\n")

        def auth(self, text: str) -> None:
            parts = text.split()
            if parts[1].upper() == "PLAIN":
                encoded = parts[2] if len(parts) > 2 else self.ask("334 \r\n")
                _, user, password = base64.b64decode(encoded).decode().split("\x00")
            else:
                user = base64.b64decode(self.ask("334 VXNlcm5hbWU6\r\n")).decode()
                password = base64.b64decode(self.ask("334 UGFzc3dvcmQ6\r\n")).decode()
            if state.refuse_smtp or user != state.address or password != state.password:
                self.send("535 5.7.8 Username and Password not accepted\r\n")
            else:
                self.send("235 2.7.0 Accepted\r\n")

        def ask(self, prompt: str) -> str:
            self.send(prompt)
            return self.rfile.readline().decode().strip()

    return Handler
