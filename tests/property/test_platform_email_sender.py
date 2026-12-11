"""GD-14 for email: the identity a mail is admitted under is exactly the one mailbox its `From:`
names, and only the user's own receiving server can vouch for it.

An allowlist entry must admit exactly the principals whose canonical id equals it. For email the
canonical id is the `From:` mailbox, which the sender writes, so two things must hold for every
`From:` value and every stack of `Authentication-Results` headers:

1. `address` gives `""` or one `local@domain` that parses back as exactly that one mailbox (it is
   the reply's `To:`), folded in ASCII only: `str.lower` folds U+212A KELVIN SIGN onto `k`, which
   would let `<U+212A>ate@example.com` reach the session of an allowlisted `kate@example.com` while
   authentication proves only the domain (`main` fixed this; the `@example` below is that case).
2. `verify` reads only the topmost header (the one the user's server prepends): headers below it,
   which the sender may have written, never change the verdict, and a topmost header from any
   authserv-id but the pinned one never passes.

Broken variants shown to fail (evidence in `_refs/tmp/platforms/broken/email-gd14.txt`): folding
with `str.lower`, and trusting any `Authentication-Results` header that passes.
"""
from __future__ import annotations

import email
from email.utils import getaddresses

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.email import sender as _sender

KELVIN = "\N{KELVIN SIGN}"
_ATOM = st.text(alphabet="abcxyzKk.-_+0123456789" + KELVIN, min_size=1, max_size=8)
_DOMAIN = st.sampled_from(["example.com", "Example.COM", "sub.example.com", "evil.com", "x"])
_JUNK = st.sampled_from(["", " ", ",", ";", ":", '"', "<", ">", "(", ")", "@", "\r\n ", "=?utf-8?q?x?="])
_DISPLAY = st.text(alphabet='abc ,;:"()<>@\\', max_size=10)


@st.composite
def from_values(draw: st.DrawFn) -> str:
    box = f"{draw(_ATOM)}{draw(_JUNK)}@{draw(_DOMAIN)}{draw(_JUNK)}"
    shape = draw(st.sampled_from(["{box}", "{name}<{box}>", '"{name}" <{box}>', "{box} ({name})", "{name} {box}"]))
    return shape.format(box=box, name=draw(_DISPLAY))


@given(from_values())
@example(KELVIN + "ate@example.com")
@example('"a@x.com, b@y.com" <a@x.com>')
@example('victim"@evil.com')
@settings(max_examples=600, deadline=None)
def test_a_sender_is_exactly_one_folded_mailbox(raw: str) -> None:
    found = _sender.address(raw)
    if not found:
        return
    assert getaddresses([found]) == [("", found)], found
    local, _, domain = found.partition("@")
    assert local and domain and "@" not in domain
    assert found == found.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"))
    assert found.count("k") <= raw.count("k") + raw.count("K")   # the Kelvin sign never becomes a k


_VERDICTS = st.sampled_from(["dmarc=pass", "dmarc=fail", "spf=pass", "dkim=pass", "dkim=fail", "spf=neutral"])
_PROPS = st.sampled_from(["header.from=example.com", "header.d=example.com", "header.d=evil.com",
                          "smtp.mailfrom=a@example.com", "header.from=evil.com", "(comment)", 'x="spf=pass"'])


@st.composite
def results(draw: st.DrawFn, authserv: str) -> str:
    clauses = [f"{draw(_VERDICTS)} {' '.join(draw(st.lists(_PROPS, max_size=3)))}"
               for _ in range(draw(st.integers(0, 3)))]
    return "; ".join([authserv, *clauses])


@given(st.data())
@settings(max_examples=400, deadline=None)
def test_only_the_topmost_header_from_the_pinned_server_counts(data: st.DataObject) -> None:
    sender = "alice@example.com"
    top = data.draw(results(data.draw(st.sampled_from(["mx.test", "mx.evil", "MX.TEST"]))))
    below = data.draw(st.lists(results("mx.test"), max_size=3))

    def verdict(headers: list[str]) -> bool:
        raw = "".join(f"Authentication-Results: {h}\r\n" for h in headers) + f"From: {sender}\r\n\r\nx"
        return _sender.verify(email.message_from_string(raw), sender, authserv_id="mx.test")[0]

    alone = verdict([top])
    assert verdict([top, *below]) == alone
    if not top.lower().startswith("mx.test;"):
        assert not alone
