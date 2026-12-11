"""The mail account: IMAP to read the inbox, SMTP to send. Blocking; the adapter runs it in threads.

Every IMAP use is one short session (connect, log in, select INBOX, work, log out), as a poll every
few seconds needs nothing kept open and a broken connection is never reused. A session's socket is
closed even when `LOGOUT` fails on a broken connection (imaplib's `logout` lets `IMAP4.abort` escape
before its own shutdown, which leaked one descriptor per failed poll).
"""
from __future__ import annotations

import contextlib
import imaplib
import logging
import smtplib
import socket
import ssl
from collections.abc import Generator
from dataclasses import dataclass
from email.message import Message
from typing import Any

from hermes.core.secret import Secret

log = logging.getLogger("hermes.gateway.platforms.email")

SMTP_TIMEOUT = 30
IMAP_TIMEOUT = 30
LOOPBACK = ("127.0.0.1", "::1", "localhost")


@dataclass(frozen=True, slots=True)
class Server:
    host: str
    port: int
    security: str   # tls | starttls | plain
    verify: bool = True

    def context(self) -> ssl.SSLContext:
        if self.verify:
            return ssl.create_default_context()
        if self.host not in LOOPBACK:
            log.warning("TLS verification disabled for non-loopback host %s", self.host)
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context


@dataclass(frozen=True, slots=True)
class Account:
    address: str
    password: Secret
    imap: Server
    smtp: Server


class Mailbox:
    """IMAP sessions on the account's INBOX."""

    def __init__(self, account: Account, client_version: str = "0") -> None:
        self.account = account
        self.version = client_version

    @contextlib.contextmanager
    def session(self) -> Generator[imaplib.IMAP4]:
        server = self.account.imap
        if server.security == "tls":
            imap: imaplib.IMAP4 = imaplib.IMAP4_SSL(server.host, server.port, timeout=IMAP_TIMEOUT,
                                                    ssl_context=server.context())
        else:
            imap = imaplib.IMAP4(server.host, server.port, timeout=IMAP_TIMEOUT)
        try:
            if server.security == "starttls":
                imap.starttls(ssl_context=server.context())
            imap.login(self.account.address, self.account.password.reveal())
            self._identify(imap)
            imap.select("INBOX")
            yield imap
        finally:
            try:
                imap.logout()
            except Exception:
                with contextlib.suppress(Exception):
                    imap.shutdown()

    def _identify(self, imap: imaplib.IMAP4) -> None:
        """RFC 2971 `ID`: 163/NetEase refuse every UID command without it. Sent only when advertised:
        a server without it may answer `BYE` and close, which surfaces one command later."""
        if "ID" not in imap.capabilities:
            return
        try:
            imap.xatom("ID", f'("name" "hermes-agent" "version" "{self.version}" "vendor" "NousResearch" '
                             '"support-email" "noreply@nousresearch.com")')
        except Exception as error:
            log.debug("IMAP ID not accepted: %s", error)

    @staticmethod
    def uids(imap: imaplib.IMAP4, criterion: str) -> list[str]:
        status, data = imap.uid("search", criterion)
        found = data[0] if status == "OK" and data else None
        return found.decode("ascii", "replace").split() if isinstance(found, bytes) else []

    @staticmethod
    def fetch(imap: imaplib.IMAP4, uid: str, what: str) -> bytes | None:
        """One message's bytes for *what*; None when the server refused or answered oddly."""
        status, data = imap.uid("fetch", uid, what)
        if status != "OK":
            return None
        try:
            payload = data[0][1]   # type: ignore[index]
        except (IndexError, TypeError):
            return None
        return bytes(payload) if isinstance(payload, bytes | bytearray) else None

    @staticmethod
    def mark_seen(imap: imaplib.IMAP4, uids: list[str]) -> None:
        for uid in uids:
            status, _ = imap.uid("store", uid, "+FLAGS.SILENT", r"(\Seen)")
            if status != "OK":
                log.warning("could not mark UID %s seen", uid)


class _IPv4SMTP(smtplib.SMTP):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return _ipv4(host, port, timeout)


class _IPv4SMTPSSL(smtplib.SMTP_SSL):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return self.context.wrap_socket(_ipv4(host, port, timeout), server_hostname=host)


def _ipv4(host: str, port: int, timeout: float) -> socket.socket:
    last: OSError | None = None
    for family, kind, proto, _name, where in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM):
        sock = socket.socket(family, kind, proto)
        sock.settimeout(timeout)
        try:
            sock.connect(where)
            return sock
        except OSError as error:
            last = error
            sock.close()
    raise last or OSError(f"no IPv4 address for {host}:{port}")


def smtp_session(account: Account) -> smtplib.SMTP:
    """An SMTP connection, TLS set up, logged in. A connection failure other than TLS is tried once
    more over IPv4 only (an unreachable IPv6 address otherwise hangs until the timeout)."""
    server = account.smtp
    try:
        smtp = _open(server, smtplib.SMTP, smtplib.SMTP_SSL)
    except ssl.SSLError:
        raise
    except OSError:
        smtp = _open(server, _IPv4SMTP, _IPv4SMTPSSL)
    try:
        smtp.login(account.address, account.password.reveal())
    except BaseException:
        smtp.close()
        raise
    return smtp


def _open(server: Server, plain: type[smtplib.SMTP], secure: type[smtplib.SMTP_SSL]) -> smtplib.SMTP:
    if server.security == "tls":
        return secure(server.host, server.port, timeout=SMTP_TIMEOUT, context=server.context())
    smtp = plain(server.host, server.port, timeout=SMTP_TIMEOUT)
    if server.security == "starttls":
        try:
            smtp.starttls(context=server.context())
        except BaseException:
            smtp.close()
            raise
    return smtp


def quit_quietly(smtp: smtplib.SMTP) -> None:
    try:
        smtp.quit()
    except Exception:
        smtp.close()


def headers_of(message: Message) -> dict[str, Any]:
    return dict(message.items())
