"""Bedrock's two stream and signing boundaries.

AC15 (a streamed tool call executes with altered arguments): the AWS event-stream decoder reads the same
events however the network cuts the bytes, and a frame whose checksum does not match is refused with a
classified error, never read as an event: a flipped byte inside a tool call's JSON must not reach dispatch
as different arguments.

SigV4 (botocore's, under `sign`): the signature is a function of the request, not of how its headers are
spelled or ordered; `sign` reproduces AWS's published test vectors and botocore's output byte for byte (captured with
`main`'s botocore 1.43.115 under a fixed clock: `_refs/tmp/model/m4/aws_capture.py`).
"""

import datetime
import json

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from hermes.model import ModelError
from hermes.model.aws_auth import Credentials, sign
from hermes.model.wire.eventstream import Decoder, Message, bedrock_event, encode

NAMES = st.sampled_from([":event-type", ":content-type", ":message-type", "x-é"])
TEXT = st.text(alphabet=st.characters(codec="utf-8", exclude_categories=("Cs",)), max_size=40)
FRAMES = st.lists(st.tuples(st.dictionaries(NAMES, TEXT, max_size=3), st.binary(max_size=300)), min_size=1,
                  max_size=5)


def decode(pieces: list[bytes]) -> list[Message]:
    decoder = Decoder()
    out = [message for piece in pieces for message in decoder.feed(piece)]
    decoder.close()
    return out


def cut(data: bytes, points: list[int]) -> list[bytes]:
    edges = sorted({min(p, len(data)) for p in points})
    return [data[a:b] for a, b in zip([0, *edges], [*edges, len(data)], strict=True)]


@given(frames=FRAMES, points=st.lists(st.integers(0, 2000), max_size=12))
@example(frames=[({":event-type": "contentBlockDelta"}, b'{"delta":{"toolUse":{"input":"{\\"a\\""}}}')],
         points=[1, 11, 12, 13])
def test_any_cut_of_the_stream_decodes_to_the_same_messages(frames, points) -> None:
    data = b"".join(encode(headers, payload) for headers, payload in frames)
    whole = decode([data])
    assert [(dict(m.headers), m.payload) for m in whole] == [(h, p) for h, p in frames]
    assert decode(cut(data, points)) == whole


@given(frames=FRAMES, position=st.integers(0, 10_000), flip=st.integers(1, 255))
@example(frames=[({":event-type": "chunk"}, b'{"bytes":"e30="}')], position=20, flip=1)
def test_a_corrupted_byte_is_refused_never_decoded(frames, position, flip) -> None:
    data = bytearray(b"".join(encode(headers, payload) for headers, payload in frames))
    position %= len(data)
    data[position] ^= flip
    with pytest.raises(ModelError) as raised:
        decode([bytes(data)])
    assert raised.value.classified.status is None  # the stream broke: retried, never shown as an answer


def test_a_stream_cut_mid_message_is_an_error() -> None:
    data = encode({":event-type": "messageStart"}, b'{"role":"assistant"}')
    with pytest.raises(ModelError):
        decode([data[:-1]])


def test_an_exception_frame_raises_with_its_status() -> None:
    frame = Message({":message-type": "exception", ":exception-type": "throttlingException"},
                    json.dumps({"message": "Too many tokens, please wait"}).encode())
    with pytest.raises(ModelError) as raised:
        bedrock_event(frame)
    assert raised.value.classified.status == 429 and raised.value.classified.reason.value == "rate_limit"


# SigV4 -------------------------------------------------------------------------------------------

VECTOR_KEY = Credentials("AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY")
VECTOR_TIME = datetime.datetime(2015, 8, 30, 12, 36, tzinfo=datetime.UTC)
# aws-sig-v4-test-suite (region us-east-1, service "service"): name, method, URL, headers, body, signature.
AWS_VECTORS = [
    ("get-vanilla", "GET", "https://example.amazonaws.com/", {}, b"",
     "5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"),
    ("post-vanilla", "POST", "https://example.amazonaws.com/", {}, b"",
     "5da7c1a2acd57cee7505fc6676e4e544621c30862966e37dddb68e92efbe5d6b"),
    ("get-vanilla-query-order-key-case", "GET", "https://example.amazonaws.com/?Param2=value2&Param1=value1", {}, b"",
     "b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500"),
    ("post-x-www-form-urlencoded", "POST", "https://example.amazonaws.com/",
     {"Content-Type": "application/x-www-form-urlencoded"}, b"Param1=value1",
     "ff11897932ad3f4e8b18135d722051e5ac45fc38421b1da7b9d196a0fe09473a"),
]
BOTO_TIME = datetime.datetime(2026, 12, 10, 8, 30, 15, tzinfo=datetime.UTC)
# botocore SigV4Auth(credentials, "bedrock", region).add_auth, same key, the clock above.
BOTOCORE_CASES = [
    ("POST", "https://bedrock-runtime.us-east-1.amazonaws.com/model/amazon.nova-pro-v1:0/converse-stream",
     {"Content-Type": "application/json"}, b'{"messages":[]}', "", "us-east-1",
     "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20261210/us-east-1/bedrock/aws4_request, "
     "SignedHeaders=content-type;host;x-amz-date, "
     "Signature=710a0c06cfb35a8ade1566e568ca7b909ea0ac285165605a674ff775809435b0"),
    ("POST", "https://bedrock-runtime.eu-west-1.amazonaws.com/model/us.anthropic.claude-opus-5-5-v1%3A0/"
     "invoke-with-response-stream", {"Content-Type": "application/json", "anthropic-beta": "a,b"},
     '{"x": "é"}'.encode(), "FQoGZXIvYXdzEJr//////////wEaDNy/session+token==", "eu-west-1",
     "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20261210/eu-west-1/bedrock/aws4_request, "
     "SignedHeaders=anthropic-beta;content-type;host;x-amz-date;x-amz-security-token, "
     "Signature=ec545ee11142c4887abef91ff878fe707a66477d60659e068f545ecbc0d468f8"),
    ("GET", "https://bedrock.us-west-2.amazonaws.com/foundation-models?byOutputModality=TEXT&a=b%20c",
     {"X-Custom": "  two   spaces  "}, b"", "", "us-west-2",
     "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20261210/us-west-2/bedrock/aws4_request, "
     "SignedHeaders=host;x-amz-date;x-custom, "
     "Signature=24455ab70ed2f4ebf30280031afc05bd31d473bc3a839a8b2a6dbf14b0e9e531"),
]


@pytest.mark.parametrize(("name", "method", "url", "headers", "body", "signature"), AWS_VECTORS)
def test_sign_matches_the_aws_test_suite(name, method, url, headers, body, signature) -> None:
    out = sign(method, url, headers, body, VECTOR_KEY, "us-east-1", "service", VECTOR_TIME)
    assert out["Authorization"].endswith(f"Signature={signature}"), name
    assert out["X-Amz-Date"] == "20150830T123600Z" and ";host;" in out["Authorization"].replace("=", ";")


@pytest.mark.parametrize(("method", "url", "headers", "body", "token", "region", "authorization"), BOTOCORE_CASES)
def test_sign_matches_botocore(method, url, headers, body, token, region, authorization) -> None:
    credentials = Credentials(VECTOR_KEY.access_key, VECTOR_KEY.secret_key, token)
    out = sign(method, url, headers, body, credentials, region, "bedrock", BOTO_TIME)
    assert out["Authorization"] == authorization
    assert out.get("X-Amz-Security-Token", "") == token


HEADERS = st.dictionaries(st.sampled_from(["Content-Type", "X-Amz-Target", "anthropic-beta", "X-Custom"]),
                          st.text(alphabet="ab ,;=/", max_size=12), max_size=4)


@given(headers=HEADERS, order=st.randoms(use_true_random=False), upper=st.lists(st.booleans(), min_size=4,
                                                                                    max_size=4))
def test_header_spelling_and_order_do_not_change_the_signature(headers, order, upper) -> None:
    url = "https://bedrock-runtime.us-east-1.amazonaws.com/model/m/converse-stream"
    base = sign("POST", url, headers, b"{}", VECTOR_KEY, "us-east-1", "bedrock", BOTO_TIME)["Authorization"]
    items = list(headers.items())  # at most 4, one case flag each
    order.shuffle(items)
    respelled = {(name.upper() if up else name.lower()): value for (name, value), up in zip(items, upper, strict=False)}
    assert sign("POST", url, respelled, b"{}", VECTOR_KEY, "us-east-1", "bedrock", BOTO_TIME)["Authorization"] == base
