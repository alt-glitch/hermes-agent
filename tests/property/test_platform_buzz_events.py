"""GD-04 (inbound dedupe across reconnects and restarts) for Buzz, and the signature the relay checks.

GD-04: a relay event delivered again (a resubscription from the cursor's inclusive `since`, or a
restarted gateway whose cursor file was lost) reaches the gateway's ledger under the same key and the
same chat; the same event read twice by one cursor is handed on once. `main` deduplicated by the
cursor's in-memory `seen` set alone (`plugins/platforms/buzz/adapter.py:1444-1450`), which a lost or
foreign cursor file emptied; the rewrite keys by the Nostr event id, which the durable ledger keeps.

Signatures: every NIP-42 answer the adapter signs verifies under BIP-340 (the relay rejects anything
else and Buzz stays down); the BIP's own vectors 0 and 1 are examples.
"""
from __future__ import annotations

from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.buzz import _nostr
from hermes.gateway.platforms.buzz._inbound import Channel, Me, Policy, translate

ME = Me("c0" * 32, "", "Chip")
HEX = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)


@st.composite
def events(draw: st.DrawFn) -> dict[str, Any]:
    tags = [["h", "chan"]]
    if draw(st.booleans()):
        tags.append(["p", draw(st.sampled_from([ME.pubkey, "d1" * 32]))])
    if draw(st.booleans()):
        tags.append(["e", draw(HEX), "", draw(st.sampled_from(["root", "reply", ""]))])
    return {"id": draw(HEX), "pubkey": draw(st.sampled_from(["a1" * 32, ME.pubkey, ""])),
            "created_at": draw(st.integers(0, 2**34)), "kind": draw(st.sampled_from([9, 45001, 45003, 7, 44100])),
            "content": draw(st.sampled_from(["hi", "@Chip hi", "", "  ", "x @chip, y"])), "tags": tags}


@settings(max_examples=1500, deadline=None)
@given(events(), st.sampled_from(["group", "dm"]), st.booleans())
def test_an_event_read_again_has_the_same_key_and_is_handed_on_once(event: dict[str, Any], kind: str,
                                                                    mention: bool) -> None:
    policy = Policy("https://relay.example", mention)
    kept = Channel(kind)
    first, again = translate("chan", kept, event, ME, policy), translate("chan", kept, event, ME, policy)
    restarted = translate("chan", Channel(kind), event, ME, policy)
    assert again.inbound is None
    assert (first.inbound is None) == (restarted.inbound is None)
    if first.inbound is not None and restarted.inbound is not None:
        assert first.inbound.dedupe_key == restarted.inbound.dedupe_key
        assert first.inbound.chat == restarted.inbound.chat


@settings(max_examples=60, deadline=None)
@given(st.integers(1, _nostr.N - 1), st.binary(min_size=32, max_size=32), st.binary(min_size=32, max_size=32))
@example(3, bytes(32), bytes(32))
@example(0xB7E151628AED2A6ABF7158809CF4F3C762E7160F38B4DA56A784D9045190CFEF,
         bytes.fromhex("243F6A8885A308D313198A2E03707344A4093822299F31D0082EFA98EC4E6C89"), bytes(31) + b"\x01")
def test_every_signature_verifies(secret: int, message: bytes, aux: bytes) -> None:
    key = f"{secret:064x}"
    signature = _nostr.sign(message, key, aux)
    assert _nostr.verify(message, _nostr.public_key(key), signature)
    if secret == 3 and message == bytes(32):
        assert signature.hex().upper().startswith("E907831F80848D1069A5371B402410364BDF1C5F8307B008")
    nsec = _nostr.encode("nsec", bytes.fromhex(key))
    assert _nostr.secret_key(nsec) == secret
