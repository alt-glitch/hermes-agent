"""The redactor: every rule runs over the original text, the spans they find are merged, and each
merged span is masked once. No rule ever reads another rule's output, so a mask is never re-masked
(``R(R(x)) == R(x)``) and the order of the rules does not matter.
"""

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import Enum
from typing import Any

from hermes.core.redact import fields, shapes, views
from hermes.core.redact.shapes import BLOCK, EXACT, FULL, NO_CODES, PARTIAL, ExactSecrets, Hit, OneTimeCodes
from hermes.core.redact.vocab import (
    BLOCK_TEXT,
    VENDOR_LITERALS,
    VENDOR_PATTERNS,
    is_mask,
    is_numeric_secret_key,
    label_of,
    literal_gate,
    literal_prefix,
    mask_secret,
    rx,
    vendor_matcher,
)

REDACT_WALK_MAX_DEPTH = 320
REDACT_WALK_DEPTH_MARKER = "[redacted: nesting limit]"
_UNVERIFIED = "[redaction-unverified]"


class Source(Enum):
    """What kind of text is being redacted; it decides which name-shaped rules apply."""
    TEXT = "text"                # prose, logs, tool results: every rule
    CODE = "code"                # source code: no ``KEY=value``/field rules (``MAX_TOKENS=100`` stays)
    TERMINAL = "terminal"        # command output: CODE plus repr fields on Python diagnostic lines
    CODE_OUTPUT = "code_output"  # script stdout: CODE plus whole-line ``NAME=value`` dumps
    SECRET_FILE = "secret_file"  # a source known to hold credentials: fields plus store line grammars


@dataclass(frozen=True, slots=True)
class RedactPolicy:
    """One profile's redaction settings, resolved once by the caller and never re-read.

    ``enabled``: ``security.redact_secrets`` / ``HERMES_REDACT_SECRETS``. Registered exact values
    are masked even when it is off. ``phone_numbers``: ``security.redact_phone_numbers``, honoured
    only by chat-egress modes; logs and tool output always mask phone numbers."""
    enabled: bool = True
    phone_numbers: bool = True


@dataclass(frozen=True, slots=True)
class Mode:
    source: Source = Source.TEXT
    force: bool = False     # a safety boundary: mask even when the policy is off, plus force-only rules
    sentinel: bool = False  # content the agent may write back: «redacted:ghp_…» instead of a head/tail mask
    urls: bool = False      # credential-named query params and whole URL userinfo
    phones: bool = True     # mask E.164 phone numbers
    chat: bool = False      # chat egress: phone numbers follow ``RedactPolicy.phone_numbers``
    egress: bool = False    # leaving the process: also sweep ``Bearer <opaque>``


_KEY = object()


class Redacted(str):
    """Text that has been through ``Redactor.redact``; only the redactor builds one."""

    __slots__ = ()

    def __new__(cls, value: str, key: object = None) -> Redacted:
        if key is not _KEY:
            raise TypeError("Redacted text is built by Redactor.redact(), not by hand")
        return super().__new__(cls, value)

    def __reduce__(self) -> tuple[type, tuple[str]]:
        return str, (str(self),)


def cap(text: Redacted, limit: int, *, label: str = "OUTPUT", head_ratio: float = 0.4) -> Redacted:
    """Head and tail of ``text`` around a truncation notice, keeping exactly ``limit`` characters.

    Only redacted text can be capped: a cut through a raw secret leaves a fragment that no rule
    recognises, so the cut must come after the mask."""
    if not isinstance(text, Redacted):
        raise TypeError("cap() takes Redacted text: redact the whole output before cutting it")
    if len(text) <= limit:
        return text
    head = int(limit * head_ratio)
    tail = limit - head
    omitted = len(text) - head - tail
    notice = f"\n\n... [{label} TRUNCATED - {omitted:,} chars omitted out of {len(text):,} total] ...\n\n"
    return Redacted(text[:head] + notice + text[len(text) - tail:], _KEY)


def _identity(text: str) -> views.View:
    return views.View(text, [0], [0], [-1])


class Redactor:
    """``Redactor(policy, exact_secrets)``: ``exact_secrets`` items are values or
    ``(value, placeholder)`` pairs; ``patterns`` adds vendor token grammars (plugin-registered); ``codes``
    the one-time codes current for this output (``OneTimeCodes``), masked as whole runs only."""

    __slots__ = ("codes", "exact", "literals", "patterns", "policy")

    def __init__(self, policy: RedactPolicy = RedactPolicy(), exact_secrets: Iterable[str | tuple[str, str]] = (),
                 *, patterns: Iterable[str] = (), codes: OneTimeCodes = NO_CODES) -> None:
        extra = tuple(p for p in patterns if p not in VENDOR_PATTERNS)
        self.policy = policy
        self.exact = ExactSecrets(exact_secrets)
        self.codes = codes  # one-time codes current for this output: whole runs only
        self.patterns = VENDOR_PATTERNS + extra
        self.literals = VENDOR_LITERALS + tuple(literal_prefix(p) for p in extra)

    def redact(self, text: str, mode: Mode = Mode()) -> Redacted:
        return Redacted(self._rewrite(text, self.hits(text, mode), mode), _KEY)

    def stream(self, mode: Mode = Mode()) -> StreamRedactor:
        return StreamRedactor(self, mode)

    def hits(self, text: str, mode: Mode, *, whole: bool = True) -> list[Hit]:
        if not text:
            return []
        decoded = views.build(text, joined=False) if views.has_special(text) else _identity(text)
        found: list[Hit] = list(self.exact.hits(text, decoded)) if self.exact else []
        if self.codes:
            found += self.codes.hits(text, decoded)
        if not (mode.force or self.policy.enabled):
            return found
        joined = views.build(text, joined=True) if shapes.joined_view_needed(text, self.literals) else None
        found += shapes.private_keys(text)
        vendors = list(shapes.vendor_tokens(text, decoded, joined, self.patterns, self.literals))
        found += vendors
        found += shapes.provider_tokens(text, decoded, joined)
        found += self._field_hits(text, mode, whole, {(hit.start, hit.end) for hit in vendors})
        if mode.phones and (self.policy.phone_numbers or not mode.chat):
            found += shapes.phones(text)
        found = [h for h in found if h.start == h.end or not is_mask(text[h.start:h.end])]
        if mode.egress:  # a fallback: only where no rule recognised anything
            spans = sorted((h.start, h.end) for h in found)
            found += (h for h in shapes.bearer_residue(text) if not _overlaps(spans, h))
        return found

    def _field_hits(self, text: str, mode: Mode, whole: bool, vendors: set[tuple[int, int]]) -> Iterator[Hit]:
        src = mode.source
        named = src in (Source.TEXT, Source.SECRET_FILE)
        if src is Source.SECRET_FILE:
            yield from fields.credential_stores(text)
        if named:
            for rule in (fields.assignments, fields.numeric_fields, fields.repr_fields, fields.cookie_assignments):
                yield from rule(text)
            # Main masks vendor tokens first, then masks a credential field containing the
            # shortened token in full. Decide from its raw span without reparsing masked text.
            for rule in (fields.json_fields, fields.yaml_fields):
                for hit in rule(text):
                    yield hit._replace(rank=FULL) if (hit.start, hit.end) in vendors else hit
        elif src is Source.TERMINAL:
            yield from fields.diagnostic_lines(text)
        elif src is Source.CODE_OUTPUT:
            yield from fields.env_dump_lines(text)
        yield from fields.cli_flags(text)
        yield from fields.labelled_fields(text)
        if mode.force:
            yield from fields.basic_pairs(text)
        yield from fields.headers(text)
        yield from shapes.url_credentials(text, code=not named, force=mode.force, strict=mode.urls)
        yield from fields.kv_connection_strings(text, code=not named)
        if whole:
            yield from fields.form_body(text)

    def _rewrite(self, text: str, found: list[Hit], mode: Mode) -> str:
        if not found:
            return text
        found.sort(key=lambda h: (h.start, -h.end))
        out: list[str] = []
        pos = i = 0
        while i < len(found):
            group, start, end = [found[i]], found[i].start, found[i].end
            i += 1
            while i < len(found) and (found[i].start < end or (found[i].start == end and end > start)):
                group.append(found[i])
                end = max(end, found[i].end)
                i += 1
            out += (text[pos:start], self._render(text, start, end, group, mode))
            pos = end
        out.append(text[pos:])
        return "".join(out)

    def _render(self, text: str, start: int, end: int, group: list[Hit], mode: Mode) -> str:
        top = max(h.rank for h in group)
        cover = [h for h in group if h.start == start and h.end == end and h.rank == top]
        if cover:
            h = min(cover, key=lambda c: (c.repl is None, c.secret is None))
            if h.repl is not None:
                return h.repl
            if top == PARTIAL or (top == FULL and mode.sentinel):  # file content gets the sentinel
                return self._partial(h.secret or text[start:end], mode)
            return _FIXED[top]
        if top == EXACT:
            return next(h.repl for h in group if h.rank == EXACT and h.repl)
        return self._partial(text[start:end], mode) if top == PARTIAL else _FIXED.get(top, "***")

    def _partial(self, secret: str, mode: Mode) -> str:
        if mode.sentinel:
            label = label_of(secret, self.literals)
            return f"«redacted:{label}…»" if label else "«redacted-secret»"
        masked = mask_secret(secret, head=6, tail=4, floor=18) or "***"
        # A head or tail carrying a quote or backslash could unbalance the syntax around the value.
        return "***" if any(c in masked for c in "\"'\\`") else masked

    # --- structured payloads -----------------------------------------------------------------

    def walk(self, payload: Any, mode: Mode = Mode(force=True)) -> Any:
        """String leaves redacted with their key as context (``{"api_key": "<opaque>"}``), numbers
        under credential keys masked, structure kept. If the serialized result still redacts
        differently, every leaf is masked; failing that, the payload is withheld."""
        for hard in (False, True):
            walked = self._walk(payload, None, hard, None, 0, mode)
            try:
                serialized = json.dumps(walked, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                continue
            if self.redact(serialized, mode) == serialized:
                return walked
        if isinstance(payload, dict):
            return {"_redaction": _UNVERIFIED}
        return [_UNVERIFIED] if isinstance(payload, (list, tuple)) else _UNVERIFIED

    def _walk(self, value: Any, key: Any, hard: bool, number_key: Any, depth: int, mode: Mode) -> Any:
        if depth > REDACT_WALK_MAX_DEPTH:
            return REDACT_WALK_DEPTH_MARKER
        if isinstance(value, dict):
            out = {}
            for k, item in value.items():
                safe = self._leaf(k, None, mode) if isinstance(k, str) else k
                nkey = _list_item_key(safe) if isinstance(item, (list, tuple)) else safe
                out[safe] = self._walk(item, safe, hard, nkey, depth + 1, mode)
            return out
        if isinstance(value, (list, tuple)):
            items = [self._walk(v, None, hard, number_key, depth + 1, mode) for v in value]
            return items if isinstance(value, list) else tuple(items)
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return self._number(value, number_key, mode)
        if hard:
            return "***"
        return self._leaf(value if isinstance(value, str) else str(value), key, mode)

    def _leaf(self, value: str, key: Any, mode: Mode) -> str:
        prefix = "" if key is None else json.dumps(key, ensure_ascii=False) + ": "
        field = prefix + json.dumps(value, ensure_ascii=False)
        redacted = self.redact(field, mode)
        if redacted == field:
            return value
        if not redacted.startswith(prefix):
            return "***"
        try:
            lifted = json.loads(redacted[len(prefix):])
        except ValueError:
            return "***"
        return lifted if isinstance(lifted, str) else "***"

    def _number(self, value: float, key: Any, mode: Mode) -> Any:
        try:
            literal = json.dumps(value)
        except ValueError:  # an int too long to print has no text to check
            return "***"
        keyed = isinstance(key, str)
        if (not (keyed and is_numeric_secret_key(key)) and not any(v == literal for v, _ in self.exact.pairs)
                and literal not in self.codes.values):
            return value
        field = (json.dumps(key, ensure_ascii=False) + ": " if keyed else "") + literal
        return value if self.redact(field, mode) == field else "***"


_FIXED = {FULL: "***", BLOCK: BLOCK_TEXT, shapes.PHONE: "***"}


def _overlaps(spans: list[tuple[int, int]], hit: Hit) -> bool:
    return any(s < hit.end and hit.start < e for s, e in spans)


def _list_item_key(key: Any) -> Any:
    """A list under a plural credential key holds that credential (``api_keys: [9182…]``); plural
    ``*tokens`` lists are token-id arrays."""
    if not isinstance(key, str) or not key.endswith(("s", "S")):
        return key
    singular = key[:-1]
    return key if singular.casefold().endswith("token") or not is_numeric_secret_key(singular) else singular


# --- streaming -----------------------------------------------------------------------------------

_BODY_LINE = r"[ \t]*+(?:[0-9]++(?:[|:]|\t)[ \t]*+)?(?![0-9A-Fa-f]+[ \t]*$)[A-Za-z0-9+/=]{16,}[ \t]*\r?"
_TRAILER_LINE = r"[ \t]*(?:[A-Za-z0-9+/]{1,15}={0,2}|==?)[ \t]*\r?"
_OPEN_BLOCK = (r"-----BEGIN[A-Z ]{0,64}PRIVATE KEY-----|-----BEGIN PGP PRIVATE KEY BLOCK-----",
               r"-----END[A-Z ]{0,64}PRIVATE KEY-----|-----END PGP PRIVATE KEY BLOCK-----")


class StreamRedactor:
    """Feed chunks in order; the concatenated output equals ``redact`` of the whole stream.

    Text is released a line at a time, once no later text can change how it redacts: a line is held
    while it is inside an open private key block, is base64 a later END line would mask, ends inside
    a token the next line could continue, or ends with the start of a registered value."""

    def __init__(self, redactor: Redactor, mode: Mode) -> None:
        if mode.source is Source.SECRET_FILE:
            raise ValueError("credential stores are redacted whole, not streamed")
        self._r, self._mode = redactor, mode
        self._buf = self._ctx = ""
        self._multiline = False

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        self._multiline = self._multiline or "\n" in chunk
        if not self._multiline:  # a single-line stream may be one ``k=v&k=v`` body: hold it whole
            return ""
        cut = self._safe_cut()
        if cut <= 0:
            return ""
        piece, self._buf = self._buf[:cut], self._buf[cut:]
        return self._emit(piece, whole=False)

    def flush(self) -> str:
        piece, self._buf = self._buf, ""
        return self._emit(piece, whole=not self._multiline) if piece else ""

    def _emit(self, piece: str, *, whole: bool) -> str:
        text, base = self._ctx + piece, len(self._ctx)
        found = [h._replace(start=h.start - base, end=h.end - base)
                 for h in self._r.hits(text, self._mode, whole=whole) if h.start >= base]
        self._ctx = piece[piece.rfind("\n", 0, len(piece) - 1) + 1:]
        return self._r._rewrite(piece, found, self._mode)

    def _safe_cut(self) -> int:
        buf = self._buf
        cut = buf.rfind("\n") + 1
        while cut > 0:
            held = self._hold(buf, cut)
            if held == cut:
                return cut
            cut = held
        return 0

    def _hold(self, buf: str, cut: int) -> int:
        def line_start(pos: int) -> int:
            return buf.rfind("\n", 0, pos) + 1

        text = buf[:cut]
        begins = list(rx(_OPEN_BLOCK[0]).finditer(text))
        if begins and not rx(_OPEN_BLOCK[1]).search(text, begins[-1].end()):
            return line_start(begins[-1].start())
        # base64 lines a later END line (partial key print) or trailer would still mask
        pos, first = cut, True
        while pos > 0:
            ls = line_start(pos - 1)
            line = buf[ls:pos - 1]
            prev = buf[line_start(ls - 1):ls - 1] if ls else ""
            if rx(_BODY_LINE).fullmatch(line) or (first and ls and rx(_TRAILER_LINE).fullmatch(line)
                                                  and rx(_BODY_LINE).fullmatch(prev)):
                pos, first = ls, False
                continue
            break
        if pos < cut:
            return pos
        # a token running into the line end that the next line could continue
        offset = line_start(max(0, cut - 4096))
        tail = buf[offset:cut]
        joined = views.build(tail, joined=True)
        lit = literal_gate(self._r.literals).pattern
        m = rx(rf"(?<![A-Za-z0-9])(?:{lit})[A-Za-z0-9_\-./+=]*+\Z").search(joined.text)
        if m:
            start = joined.raw_start(m.start())
            brk = rx(r"[\n\r\t]|\\++[nrt]|%0[9AaDd]").search(tail, start)
            head = views.build(tail[start:brk.start() if brk else len(tail)], joined=True).text
            if not vendor_matcher(self._r.patterns).fullmatch(head):  # else a complete token ends the line
                return line_start(offset + start)
        if (n := self._r.exact.partial_suffix(text)) > 0:
            return line_start(cut - n)
        base = len(self._ctx)
        for h in self._r.hits(self._ctx + buf, self._mode, whole=False):
            if h.start - base < cut < h.end - base and h.start >= base:
                return line_start(h.start - base)
        return cut
