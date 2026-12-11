"""Who sent a mail, and whether the receiving server vouches for it.

`From:` is whatever the sender typed. Every conversation and every reply is keyed on it, so a forged
`From:` would put a stranger's text into another person's conversation and make the agent mail them.
The only signal worth trusting is the `Authentication-Results` header the user's own receiving server
prepends (RFC 8601): the topmost one, and only when it names the authserv-id the user pinned. It
vouches for the `From:` domain on a DMARC pass, an aligned SPF pass, or an aligned DKIM pass.

`address` reduces a `From:` value to exactly one `local@domain` mailbox (ASCII case folded only:
`str.lower` folds U+212A KELVIN SIGN to `k`, and authentication proves only the domain), or `""`
when the value is not one mailbox, which drops the mail.
"""
from __future__ import annotations

import re
import string
from collections.abc import Callable, Mapping
from email.message import Message
from email.utils import getaddresses, parseaddr

_FOLD = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
# parseaddr is pure Python and superlinear on hostile input; a real From: is far below this.
_LONGEST_FROM = 2048
_MOST_PARENS = 64
_BRACKETED = re.compile(r'([^"<>]*)<([^<>\s]+)>\s*')
_ONE_MAILBOX = re.compile(r"[^@,;:]+@[^@,;:]+")
_COMMENT = re.compile(r"\([^()]*\)")

NO_HEADER = "no Authentication-Results header"
UNTRUSTED = "no Authentication-Results from trusted authserv-id"
NO_PIN = "authserv-id is not configured; refusing to trust Authentication-Results"

_METHOD = re.compile(r"\s*(dmarc|dkim|spf)\s*=\s*([a-z]+)", re.IGNORECASE)
_QUOTED = r'"(?:[^"\\]|\\.)*"'
# A property we read (`header.from=x`, the value possibly quoted), or any other token taken whole, so
# text inside a quoted string or another value is never read as a property.
_TOKEN = re.compile(rf'(header\.from|header\.d|smtp\.mailfrom|smtp\.from|envelope-from)\s*=\s*((?:{_QUOTED}|[^\s";])+)'
                    rf'|(?:{_QUOTED}|[^\s"])+', re.IGNORECASE)

# Automated senders are never answered: address fragments, and bulk-mail headers with their test.
_AUTOMATED_ADDRESSES = ("noreply", "no-reply", "no_reply", "donotreply", "do-not-reply", "mailer-daemon", "postmaster",
                        "bounce", "notifications@", "automated@", "auto-confirm", "auto-reply", "automailer")
AUTOMATED_HEADERS: Mapping[str, Callable[[str], bool]] = {
    "Auto-Submitted": lambda value: value.lower() != "no",
    "Precedence": lambda value: value.lower() in {"bulk", "list", "junk"},
    "X-Auto-Response-Suppress": bool,
    "List-Unsubscribe": bool,
}


def fold(text: str) -> str:
    return text.translate(_FOLD)


def address(raw: str) -> str:
    """The one mailbox a `From:` value names, folded, or `""`."""
    value = re.sub(r"\r?\n[ \t]+", " ", str(raw or ""))
    if len(value) > _LONGEST_FROM or value.count("(") > _MOST_PARENS:
        return ""
    _, found = parseaddr(value)
    if not found and (match := _BRACKETED.fullmatch(value)):
        display, inside = _uncomment(match.group(1)).strip(), match.group(2)
        # `Doe, John <j@x>` is one mailbox parseaddr refuses; take it only when the display part
        # cannot hide a second mailbox or a group.
        if (_ONE_MAILBOX.fullmatch(inside) and not any(c in display for c in ";:()")
                and ("@" not in display or display.lower() == inside.lower())):
            found = inside
    found = fold(found.strip())
    local, at, domain = found.partition("@")
    # It becomes the reply's To:, so it must parse back as exactly this one mailbox.
    if not (local and at and domain and "@" not in domain and getaddresses([found]) == [("", found)]):
        return ""
    return found


def _uncomment(text: str) -> str:
    while (bare := _COMMENT.sub(" ", text)) != text:
        text = bare
    return text


def automated(sender: str, headers: Mapping[str, str]) -> bool:
    lowered = sender.lower()
    return any(part in lowered for part in _AUTOMATED_ADDRESSES) or any(
        (value := headers.get(name, "")) and test(value) for name, test in AUTOMATED_HEADERS.items())


def _clauses(text: str) -> list[str] | None:
    """An Authentication-Results value split on `;` outside quoted strings and comments, comments
    dropped; None when a quote or a comment is left open."""
    clauses: list[str] = []
    current: list[str] = []
    depth, quoted, index = 0, False, 0
    while index < len(text):
        char = text[index]
        if char == "\\" and (quoted or depth):
            if quoted:
                current.append(text[index:index + 2])
            index += 2
            continue
        if quoted:
            quoted = char != '"'
            current.append(char)
        elif depth:
            depth += 1 if char == "(" else -1 if char == ")" else 0
            if not depth:
                current.append(" ")
        elif char == "(":
            depth = 1
        elif char == ")":
            return None
        elif char == '"':
            quoted = True
            current.append(char)
        elif char == ";":
            clauses.append("".join(current))
            current = []
        else:
            current.append(char)
        index += 1
    return None if quoted or depth else [*clauses, "".join(current)]


def _domain(mailbox: str) -> str:
    return fold(mailbox.rpartition("@")[2].strip())


def _aligned(a: str, b: str) -> bool:
    """Relaxed DMARC alignment: the same domain, or one a subdomain of the other."""
    a, b = fold(a.strip()).rstrip("."), fold(b.strip()).rstrip(".")
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


def verify(message: Message, sender: str, *, authserv_id: str) -> tuple[bool, str]:
    """Whether the receiving server pinned by *authserv_id* authenticated *sender*'s domain, and why."""
    from_domain = _domain(sender)
    if not from_domain:
        return False, "missing From domain"
    headers = message.get_all("Authentication-Results")
    if not headers:
        return False, NO_HEADER
    topmost = " ".join(str(headers[0]).split())
    clauses = _clauses(topmost)
    if clauses is None:
        return False, "unbalanced quote or comment in Authentication-Results"
    if not authserv_id:
        return False, NO_PIN
    if clauses[0].strip().lower() != authserv_id:
        return False, UNTRUSTED
    verdicts: dict[str, list[tuple[str, list[tuple[str, str]]]]] = {"dmarc": [], "spf": [], "dkim": []}
    for clause in clauses:
        if method := _METHOD.match(clause):
            props = [(name.lower(), value.strip('"')) for name, value in _TOKEN.findall(clause) if name]
            verdicts[method.group(1).lower()].append((method.group(2).lower(), props))

    def aligned(props: list[tuple[str, str]], names: tuple[str, ...], *, required: bool = True) -> bool:
        domains = [_domain(value) for name, value in props if name in names]
        return (bool(domains) or not required) and all(_aligned(domain, from_domain) for domain in domains)

    if len(verdicts["dmarc"]) > 1:
        return False, "ambiguous dmarc result"
    dmarc = verdicts["dmarc"]
    if any(result == "pass" and aligned(props, ("header.from",), required=False) for result, props in dmarc):
        return True, "dmarc=pass"
    # One SMTP transaction has one MAIL FROM: a second spf verdict makes the signal untrustworthy.
    if len(verdicts["spf"]) == 1:
        result, props = verdicts["spf"][0]
        if result == "pass" and aligned(props, ("smtp.mailfrom", "smtp.from", "envelope-from")):
            return True, "spf=pass aligned"
    for result, props in verdicts["dkim"]:
        names = ("header.d",) if any(name == "header.d" for name, _ in props) else ("header.from",)
        if result == "pass" and aligned(props, names):
            return True, "dkim=pass aligned"
    return False, f"authentication failed ({topmost[:120]})"
