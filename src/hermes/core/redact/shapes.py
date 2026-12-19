"""Rules that recognise a credential by its own shape: vendor tokens, private keys, bot tokens,
credential-bearing URLs, phone numbers and registered exact values.

Every rule yields ``Hit`` spans over the raw text; the engine merges and masks them.
"""

import base64
import bisect
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import NamedTuple

from hermes.core.redact import views
from hermes.core.redact.vocab import (
    BLOCK_TEXT,
    DSN_PW_PLACEHOLDER,
    is_mask,
    is_sensitive_url_param,
    is_userinfo_placeholder,
    literal_gate,
    rx,
    token_is_benign,
    vendor_matcher,
)

PHONE, PARTIAL, FULL, EXACT, BLOCK = 1, 2, 3, 4, 5


class Hit(NamedTuple):
    """Mask raw ``[start, end)``. ``repl`` is the literal replacement; else the engine renders
    ``rank`` from ``secret`` (default: the raw span)."""
    start: int
    end: int
    rank: int
    repl: str | None = None
    secret: str | None = None

    @classmethod
    def at(cls, span: tuple[int, int], rank: int, repl: str | None = None, secret: str | None = None) -> Hit:
        return cls(span[0], span[1], rank, repl, secret)


def line_bounds(text: str, pos: int) -> tuple[int, int]:
    end = text.find("\n", pos)
    return text.rfind("\n", 0, pos) + 1, len(text) if end < 0 else end


# --- vendor tokens -----------------------------------------------------------------------------

def _iter_with_swallowed(pattern: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    """``finditer`` plus each match that starts inside a yielded one and runs past its end
    (``1//0…log-sk-abc.<key>``); every search starts past the last, so the scan stays linear."""
    for m in pattern.finditer(text):
        yield m
        pos = m.start(1) + 1
        while (inner := pattern.search(text, pos)) is not None and inner.start(1) < m.end(1):
            if inner.end(1) > m.end(1):
                yield inner
                break
            pos = inner.end(1)


def _benign(token: str, view_text: str, start: int) -> bool:
    return token_is_benign(token, start > 0 and view_text[start - 1] in "-_")


def _tokens(view_text: str, patterns: tuple[str, ...]) -> Iterator[tuple[int, int, str]]:
    for m in _iter_with_swallowed(vendor_matcher(patterns), view_text):
        if not _benign(m.group(1), view_text, m.start(1)):
            yield m.start(1), m.end(1), m.group(1)


_WRAP_WINDOW = 512  # a hard-wrapped token's head, and the next line's start, are read this far


def _wrapped_tokens(text: str, joined: views.View, patterns: tuple[str, ...],
                    literals: tuple[str, ...]) -> Iterator[Hit]:
    """A token hard-wrapped across one line break (terminal width, ``fold``). Judged by the part
    before the break: a complete token ends there, and so does a word slug (``backup-sk-learn``);
    only an incomplete opaque head is joined to the next line's leading run."""
    matcher, jt, line_start = vendor_matcher(patterns), joined.text, 0
    for brk in rx(r"[\r\n\t]++").finditer(jt):
        lo, line_start = max(line_start, brk.start() - _WRAP_WINDOW), brk.end()
        nxt = rx(rf"[A-Za-z0-9_\-./+=]{{1,{_WRAP_WINDOW}}}").match(jt, brk.end())
        if nxt is None or not literal_gate(literals).search(jt, lo, brk.start()):
            continue
        cut = brk.start() - lo
        candidate = jt[lo:brk.start()] + nxt.group(0)
        for m in _iter_with_swallowed(matcher, candidate):
            s, e = m.span(1)
            head = candidate[s:cut]
            # A head complete but for a final dot ended its sentence: ``key is sk-….`` then a line.
            if not (s < cut < e) or matcher.fullmatch(head.rstrip(".")) or _benign(head, candidate, s):
                continue
            if not _benign(m.group(1), candidate, s):
                yield Hit(joined.raw_start(lo + s), joined.raw_end(brk.end() + e - cut), PARTIAL, None, m.group(1))


def vendor_tokens(text: str, decoded: views.View, joined: views.View | None,
                  patterns: tuple[str, ...], literals: tuple[str, ...]) -> Iterator[Hit]:
    gate = literal_gate(literals)
    if gate.search(decoded.text):
        for start, end, token in _tokens(decoded.text, patterns):
            yield Hit.at(decoded.span(start, end), PARTIAL, None, token)
    if joined is None or not gate.search(joined.text):  # noise can split the prefix itself
        return
    for start, end, token in _tokens(joined.text, patterns):
        rs, re_ = joined.span(start, end)
        if text[rs:re_] != token and not (re_ < len(text) and text[re_] == "="):  # else unsplit, or ``KEY=``
            yield Hit(rs, re_, PARTIAL, None, token)
    yield from _wrapped_tokens(text, joined, patterns, literals)


def joined_view_needed(text: str, literals: tuple[str, ...]) -> bool:
    """Noise can split a token, or a line can end inside one."""
    if rx(views._CSI + "|" + views._CONTROL).search(text):
        return True
    gate, run, brk = literal_gate(literals), rx(r"[A-Za-z0-9_\-./+=]*+"), rx(r"[\n\r\t]|\\++[nrt]|%0[9AaDd]")
    pos = 0
    while m := gate.search(text, pos):
        pos = run.match(text, m.end()).end()  # each token run is read once
        if brk.match(text, pos):
            return True
        pos = max(pos, m.start() + 1)
    return False


# --- bot tokens and other provider shapes ------------------------------------------------------

_TELEGRAM = r"(?<![A-Za-z_\d])(?:bot)?\d{8,}:([-A-Za-z0-9_]{30,})"
_DISCORD_TAIL = r"(?![A-Za-z0-9_-]|\.[A-Za-z0-9_-])"
_DISCORD = (rf"(?=(mfa\.[A-Za-z0-9_-]{{84}}){_DISCORD_TAIL})"
            rf"|(?=([MNO][A-Za-z0-9_-]{{22,27}}\.[A-Za-z0-9_-]{{6,7}}\.[A-Za-z0-9_-]{{27,}}){_DISCORD_TAIL})")
_TOKEN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-")
_ZHIPU = r"(?<![A-Za-z0-9_.-])([0-9a-f]{32}\.[A-Za-z0-9]{16,})(?![A-Za-z0-9_.-])"
_WEBAPP = r"(?:(?<![A-Za-z0-9_-])hermes-session=|/webapp/launch#(?:[^\s#&]*+&)*?ticket=)([A-Za-z0-9_-]{20,})"


def _is_snowflake(candidate: str) -> bool:
    head = candidate.split(".", 1)[0]
    try:
        decoded = base64.urlsafe_b64decode(head + "=" * (-len(head) % 4))
    except ValueError:
        return False
    return decoded.isdigit() and 17 <= len(decoded) <= 20


def provider_tokens(text: str, decoded: views.View, joined: views.View | None) -> Iterator[Hit]:
    v = decoded.text
    if ":" in v:
        for m in rx(_TELEGRAM).finditer(v):
            yield Hit.at(decoded.span(*m.span(1)), FULL, "***")
        if joined is not None:
            for m in rx(_TELEGRAM).finditer(joined.text):
                rs, re_ = joined.span(*m.span())
                if text[rs:re_] != m.group(0) and not views.has_break(text, rs, re_):  # split by noise only
                    yield Hit.at(joined.span(*m.span(1)), FULL, "***")
    if "." in v:
        pos = 0
        for m in rx(_DISCORD).finditer(v):
            mfa = m.group(1) is not None
            token, start = (m.group(1), m.start(1)) if mfa else (m.group(2), m.start(2))
            ok = (start == 0 or v[start - 1] not in _TOKEN_CHARS) if mfa else _is_snowflake(token)
            if start >= pos and ok:
                pos = start + len(token)
                yield Hit.at(decoded.span(start, pos), PARTIAL, None, token)
        for m in rx(_ZHIPU).finditer(v):
            yield Hit.at(decoded.span(*m.span(1)), PARTIAL, None, m.group(1))
    if "hermes-session=" in text or "/webapp/launch#" in text:
        for m in rx(_WEBAPP).finditer(text):
            yield Hit.at(m.span(1), FULL, "***")


# --- private keys ------------------------------------------------------------------------------

_PEM_BEGIN = r"-----BEGIN[A-Z ]{0,64}PRIVATE KEY-----"
_PEM_END = r"-----END[A-Z ]{0,64}PRIVATE KEY-----"
_ARMOR = r"-----(BEGIN|END)[A-Z ]{0,64}PRIVATE KEY-----"
_PEM_BODY_LINE = r"[ \t]*(?![0-9A-Fa-f]+[ \t]*$)[A-Za-z0-9+/=]{16,}[ \t]*"
_PEM_TRAILER = r"[ \t]*(?:[A-Za-z0-9+/]{1,15}={0,2}|==?)[ \t]*"
_PPK_EOL = r"(?:\r?\n|\\r\\n|\\n)"
_PUTTY = (rf"(?<![\w-])Private-Lines:[ \t]*+[0-9]++[ \t]*+(?P<eol>{_PPK_EOL})"
          rf"(?P<body>(?:[ \t]*+(?:[0-9]++(?:[|:]|\t)[ \t]*+)?[A-Za-z0-9+/=]{{16,}}+[ \t]*+{_PPK_EOL}?)++)")


def _blocks(text: str, begin: str, end: str) -> Iterator[Hit]:
    """Each BEGIN to the nearest END after it; one forward scan over both lists."""
    ends = [m.span() for m in rx(end).finditer(text)]
    pos = 0
    for m in rx(begin).finditer(text):
        if m.start() < pos:
            continue
        k = bisect.bisect_left(ends, (m.end(), 0))
        if k == len(ends):
            break
        pos = ends[k][1]
        yield Hit(m.start(), pos, BLOCK, BLOCK_TEXT)


def _partial_keys(text: str) -> Iterator[Hit]:
    """``head``/``tail`` of a key file keeps one armor line: mask the base64 run beside it."""
    starts = [0, *(m.end() for m in re.finditer("\n", text))]

    def line(k: int) -> str:
        return text[starts[k]:(starts[k + 1] - 1 if k + 1 < len(starts) else len(text))].rstrip("\r")

    def body(k: int) -> bool:
        return 0 <= k < len(starts) and rx(_PEM_BODY_LINE).fullmatch(line(k)) is not None

    def trailer(k: int) -> bool:
        return 0 <= k < len(starts) and rx(_PEM_TRAILER).fullmatch(line(k)) is not None

    for m in rx(_ARMOR).finditer(text):
        i = bisect.bisect_right(starts, m.start()) - 1
        step = 1 if m.group(1) == "BEGIN" else -1
        j = i + step
        if step < 0 and trailer(j) and body(j - 1):
            j -= 1  # a key's last body line can be short (``QFBgc=``)
        while body(j):
            j += step
        if step > 0 and i + 1 < j and trailer(j) and line(j).rstrip().endswith("="):
            j += 1
        if j == i + step:
            continue
        first, last = (i, j - 1) if step > 0 else (j + 1, i)
        end = starts[last + 1] - 1 if last + 1 < len(starts) else len(text)
        yield Hit(starts[first], end, BLOCK, BLOCK_TEXT)


def private_keys(text: str) -> Iterator[Hit]:
    if "PRIVATE KEY-----" in text:
        yield from _blocks(text, _PEM_BEGIN, _PEM_END)
        yield from _partial_keys(text)
    if "LS0tLS1CRUdJTi" in text:  # base64 of a PEM block (kubeconfig ``client-key-data``)
        for m in rx(r"LS0tLS1CRUdJTi[A-Za-z0-9+/=]{60,}").finditer(text):
            blob = m.group(0)
            head = base64.b64decode(blob[:88] + "=" * (-len(blob[:88]) % 4), validate=False)[:64]
            if head.startswith(b"-----BEGIN") and b"PRIVATE KEY" in head:
                yield Hit.at(m.span(), BLOCK, BLOCK_TEXT)
    if "END PGP PRIVATE KEY BLOCK" in text:
        yield from _blocks(text, r"-----BEGIN PGP PRIVATE KEY BLOCK-----", r"-----END PGP PRIVATE KEY BLOCK-----")
    if "Private-Lines:" in text:  # PuTTY .ppk: header kept, base64 body masked
        for m in rx(_PUTTY).finditer(text):
            yield Hit.at(m.span("body"), BLOCK, BLOCK_TEXT + m.group("eol"))
    if "AGE-SECRET-KEY-1" in text:
        for m in rx(r"AGE-SECRET-KEY-1[0-9A-Z]{20,}").finditer(text):
            yield Hit.at(m.span(), BLOCK, BLOCK_TEXT)


# --- URLs --------------------------------------------------------------------------------------

_DB_CONNSTR = (r"(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|rediss?|amqps?)://(?P<user>[^:\s]*+):"
               r"(?P<pw>(?:[^@\s:]++|:(?!//))++)@")
_DB_URL_QUERY = (r"(?:postgres(?:ql)?|mysql|mariadb|mongodb|rediss?|amqps?)(?:\+[a-z0-9]++)?://"
                 r"(?:[^\s?#:]|:(?!//))*+\?[^\s#\"<>]+")
_QUERY_PW_KEY = r"[?&;](?:(?:ssl)?password|passwd|pwd)="
_WEBHOOK_HOST_END = r"\.?(?::\d+)?/"
_WEBHOOK = (
    r"https?://hooks\.slack(?:-gov)?\.com" + _WEBHOOK_HOST_END + r"workflows/[A-Z0-9]+/[A-Z0-9]+/\d+/([A-Za-z0-9]{8,})"
    r"|https?://hooks\.slack(?:-gov)?\.com" + _WEBHOOK_HOST_END
    + r"(?:services|workflows|triggers)/[A-Z0-9]+/[A-Z0-9]+/(?!\d+/)([A-Za-z0-9]{8,})"
    r"|https?://(?:canary\.|ptb\.|www\.)?discord(?:app)?\.com" + _WEBHOOK_HOST_END
    + r"api/(?:v\d+/)?webhooks/\d+/([\w-]{8,})"
    r"|https?://[A-Za-z0-9.-]*\.?(?:webhook\.office\.com" + _WEBHOOK_HOST_END
    + r"webhookb2|outlook\.office\.com" + _WEBHOOK_HOST_END + r"webhook)/([\w@/%+=-]{8,})"
    r"|https?://[A-Za-z0-9.-]+\.(?:logic\.azure\.com|api\.powerplatform\.com)" + _WEBHOOK_HOST_END
    + r"(?:[^\s?#\"'<>/]{1,128}/){0,8}workflows/[^\s?#\"'<>]{1,512}?\?"
    r"(?:[^\s#\"'<>]{0,1024}?&)?sig=([A-Za-z0-9_%-]{8,})")
_URL_BARE_TOKEN = r"(?:https?|wss?|git|ssh|ftp|ftps|sftp)://([^\s:@/\"]{8,})@\S"
_USERINFO_PAIR = r"//([^/\s?#@\"]+)@"
_NETWORK_PATH = r"(?<![^\s\"'=(`,\[])//[^/\s?#@:\"]+:([^/\s?#@\"]{8,})@"
_STRICT_PARAM = r"[?#&;]([A-Za-z0-9_.~+%\-]+)=([^#&;\s\"'<>]*(?:'[A-Za-z0-9_~+%\-][^#&;\s\"'<>]*)*)"


def _db_query_passwords(text: str) -> Iterator[Hit]:
    for u in rx(_DB_URL_QUERY, re.IGNORECASE).finditer(text):
        query, base, pos = u.group(0), u.start(), 0
        while (key := rx(_QUERY_PW_KEY, re.IGNORECASE).search(query, pos)) is not None:
            head_end = rx(r"[^;&#\s\"'<>]*+").match(query, key.end()).end()
            head = query[key.end():head_end]
            template = head.startswith(("{", "${")) or is_userinfo_placeholder(head)
            if template and rx(r";[A-Za-z_][A-Za-z0-9_.-]*=").match(query, head_end):
                pos = head_end  # a template followed by a ``;key=`` sibling: judge the sibling alone
                continue
            pos = rx(r"[^&#\s\"'<>]*+").match(query, head_end).end()
            if pos > key.end() and not (pos == head_end and template):
                yield Hit(base + key.end(), base + pos, FULL, "***")


def url_credentials(text: str, *, code: bool, force: bool, strict: bool) -> Iterator[Hit]:
    if "://" in text:
        for m in rx(_DB_CONNSTR, re.IGNORECASE).finditer(text):
            pw = m.group("pw")
            if code and pw.startswith("{") and pw.endswith("}"):
                continue  # f-string template
            if not m.group("user") and rx(DSN_PW_PLACEHOLDER).fullmatch(pw):
                continue  # ``redis://:<password>@``
            yield Hit.at(m.span("pw"), FULL, "***")
        yield from _db_query_passwords(text)
        for m in rx(_WEBHOOK, re.IGNORECASE).finditer(text):
            g = next(i for i in range(1, 6) if m.group(i) is not None)
            yield Hit.at(m.span(g), PARTIAL)
        for m in rx(_URL_BARE_TOKEN, re.IGNORECASE).finditer(text):
            yield Hit.at(m.span(1), PARTIAL)
        for m in rx(_USERINFO_PAIR).finditer(text):
            user, sep, password = m.group(1).partition(":")
            if sep and password and not is_userinfo_placeholder(password):
                yield Hit(m.start(1) + len(user) + 1, m.end(1), FULL, "***")
    if force and "//" in text:
        for m in rx(_NETWORK_PATH).finditer(text):
            if not is_userinfo_placeholder(m.group(1)):
                yield Hit.at(m.span(1), FULL, "***")
    if strict:
        yield from strict_url_credentials(text)


def strict_url_credentials(text: str) -> Iterator[Hit]:
    """Credential-named query params and the whole userinfo: for sinks where nobody follows the URL."""
    if "=" in text:
        for m in rx(_STRICT_PARAM).finditer(text):
            if is_sensitive_url_param(m.group(1)):
                yield Hit.at(m.span(2), FULL, "***")
    if "//" in text:
        for m in rx(r"//([^/\s?#@\"]+)@").finditer(text):
            yield Hit.at(m.span(1), FULL, "***:***")


# --- phone numbers, bearer residue, exact values -----------------------------------------------

_PHONE = r"(?<![0-9A-Za-z_.])\+[1-9]\d{6,14}(?![A-Za-z0-9])"
_BEARER_RESIDUE = r"(?<![A-Za-z0-9_])Bearer\s+(?P<value>\[[^\]\n]+\]|[A-Za-z0-9._~+/-]{20,}=*)"


def phones(text: str) -> Iterator[Hit]:
    if "+" in text:
        for m in rx(_PHONE).finditer(text):
            phone = m.group(0)
            keep = 2 if len(phone) <= 8 else 4
            yield Hit.at(m.span(), PHONE, phone[:keep] + "****" + phone[-keep:])


def bearer_residue(text: str) -> Iterator[Hit]:
    """``Bearer <opaque>`` with no vendor shape, for text leaving the process."""
    if "earer" in text.lower():
        for m in rx(_BEARER_RESIDUE, re.IGNORECASE).finditer(text):
            if not is_mask(m.group("value")):  # an earlier pass's mask stays as it was
                yield Hit.at(m.span(), FULL, "Bearer [redacted]")


class ExactSecrets:
    """Registered secret values (vault fills, secret-source values), each with its placeholder."""

    __slots__ = ("longest", "pairs")

    def __init__(self, items: Iterable[str | tuple[str, str]] = ()) -> None:
        seen: dict[str, str] = {}
        for item in items:
            value, placeholder = (item, "«redacted-secret»") if isinstance(item, str) else item
            # The value as a JSON string spells it (a tool result carrying it serialized).
            for spelling in (value, json.dumps(value)[1:-1] if value else ""):
                if spelling and spelling not in seen:
                    seen[spelling] = placeholder
        self.pairs = tuple(sorted(seen.items(), key=lambda p: len(p[0]), reverse=True))
        self.longest = max((len(v) for v in seen), default=0)

    def __bool__(self) -> bool:
        return bool(self.pairs)

    def find(self, text: str) -> Iterator[Hit]:
        for value, placeholder in self.pairs:
            i = text.find(value)
            while i >= 0:
                yield Hit(i, i + len(value), EXACT, placeholder)
                i = text.find(value, i + len(value))

    def hits(self, text: str, decoded: views.View) -> Iterator[Hit]:
        yield from self.find(text)
        if decoded.text != text:  # percent-encoded / JSON-escaped spellings of a value
            for h in self.find(decoded.text):
                yield h._replace(start=decoded.raw_start(h.start), end=decoded.raw_end(h.end))

    def partial_suffix(self, text: str) -> int:
        """Length of the longest end of ``text`` that is a proper prefix of a value (KMP, linear)."""
        best = 0
        for value, _ in self.pairs:
            tail = text[max(0, len(text) - len(value) + 1):]
            if not tail or value[0] not in tail:
                continue
            failure, k = [0] * len(value), 0
            for i in range(1, len(value)):
                while k and value[i] != value[k]:
                    k = failure[k - 1]
                k += value[i] == value[k]
                failure[i] = k
            k = 0
            for ch in tail:
                while k and value[k] != ch:
                    k = failure[k - 1]
                k += value[k] == ch
            best = max(best, k)
        return best


# --- one-time codes ------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class OneTimeCode:
    """A verification code entered for a page (typed by the user, or generated from a saved authenticator key).
    Six digits are not a secret the way a password is: the same digits are a PR number, an order id, a line count.
    So a code is masked only as a whole run (no letter or digit touching it), only in what comes from the page it
    was entered on, and only until it expires (`main` masks it as a substring everywhere for the browser's life:
    harness invariant 49)."""

    value: str
    origin: str               # the page's origin when it was entered
    expires_at: float         # epoch seconds

    def current(self, origin: str | None, now: float) -> bool:
        """Whether output from *origin* at *now* can carry it. An output whose page is not known could."""
        return now < self.expires_at and (origin is None or origin == self.origin)


class OneTimeCodes:
    """The codes an output is checked for: those `current` for its page at its time."""

    __slots__ = ("values",)

    def __init__(self, codes: Iterable[OneTimeCode] = (), *, origin: str | None = None, now: float = 0.0) -> None:
        self.values = frozenset(code.value for code in codes if code.value and code.current(origin, now))

    def __bool__(self) -> bool:
        return bool(self.values)

    def find(self, text: str) -> Iterator[Hit]:
        for value in self.values:
            for m in rx(rf"(?<![^\W_]){re.escape(value)}(?![^\W_])").finditer(text):
                yield Hit.at(m.span(), EXACT, "«redacted-secret»")

    def hits(self, text: str, decoded: views.View) -> Iterator[Hit]:
        yield from self.find(text)
        if decoded.text != text:  # `%22482913%22`: whole in the decoded text, touching a digit in the raw one
            for h in self.find(decoded.text):
                yield h._replace(start=decoded.raw_start(h.start), end=decoded.raw_end(h.end))


NO_CODES = OneTimeCodes()
