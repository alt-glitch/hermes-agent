"""AC16: a provider error's class follows its cause, whatever shape it arrives in.

Messages are drawn from the labelled corpus (``tests/fixtures/model_error_corpus.json``, the cases whose
label rests on their text and status alone). Hypothesis varies the status (HTTP codes and junk
integers), the body shape (absent, a string, a dict, or the SDK's ``Error code: N - {...}`` string with
no body), the exception type, and the message's case and surrounding whitespace.

* Totality and determinism: every input gets a verdict, the same one twice.
* Labels survive: a rate-limit message never reads as billing; an overflow message never as billing or
  auth. A 401, 402, 403 or 404 is itself a verdict on the account (and a 429 a throttle or quota
  wall), so these hold for the statuses that are not, plus 429 for rate-limit messages.
* Status-less agrees: with no status, a message gets the recovery action it gets under the status it
  arrived with, or ``unknown`` (retry with backoff) when it cannot tell.
"""

from hypothesis import example, given, settings, strategies as st

from providers.errors import REASON_ACTIONS, Classified, Reason, classify
from tests.fixtures.model_error_corpus import load_cases

ACCOUNT_STATUSES = frozenset({401, 402, 403, 404})
STATUSES = [None, 400, 401, 402, 403, 404, 408, 413, 429, 500, 502, 503, 504, 529]
SDK_NEUTRAL = ["APIError", "APIStatusError", "BadRequestError", "InternalServerError", "Exception", "ProviderError"]
# Some names carry meaning of their own: a status (RateLimitError, AuthenticationError) or a transport failure.
ANY_TYPE = SDK_NEUTRAL + ["RateLimitError", "AuthenticationError", "PermissionDeniedError", "ReadTimeout",
                          "APIConnectionError", "RuntimeError", "ValueError", "SSLError"]


_MEANINGFUL_TYPE_WORDS = ("Timeout", "Connect", "SSL", "DNS", "RateLimit", "Authentication", "Protocol",
                          "Disconnect", "BrokenPipe", "ReadError", "RuntimeError")


def _text_only(case: dict) -> bool:
    """A case whose label rests on its text and status: no headers, codes, route or session facts, an
    exception type that says nothing, and a body (if any) that only repeats the message."""
    error, call = case["error"], case.get("call", {})
    if set(error) - {"type", "message", "status", "body"} or set(call) - {"provider", "model"}:
        return False
    if any(w in error["type"] for w in _MEANINGFUL_TYPE_WORDS):
        return False
    body = error.get("body")
    if body in (None, {}):
        return True
    inner = body.get("error", body) if isinstance(body, dict) else None
    return (isinstance(inner, dict) and set(inner) <= {"message"}
            and str(inner.get("message", "")).lower() in error["message"].lower())


POOL = [(c["error"]["message"], Reason(c["expect"]["reason"]), c["error"].get("status"))
        for c in load_cases() if _text_only(c)]
LABELLED = {r: [p for p in POOL if p[1] is r] for r in (Reason.rate_limit, Reason.context_overflow)}

statuses = st.one_of(st.sampled_from(STATUSES), st.integers(min_value=-3, max_value=999))
shapes = st.sampled_from(["absent", "str", "dict", "sdk"])
pads = st.sampled_from(["", " ", "\n", "\t ", "  \n"])


class _SdkError(Exception):
    status_code: int | None = None
    body: object = None


def _make(type_name: str, message: str, status: int | None, shape: str) -> Exception:
    text = f"Error code: {status} - {{'error': {{'message': {message!r}}}}}" if shape == "sdk" and status else message
    cls: type[_SdkError] = type(type_name, (_SdkError,), {})
    error = cls(text)
    if status is not None:
        error.status_code = status
    if shape == "str":
        error.body = message
    elif shape == "dict" or shape == "sdk" and not status:
        error.body = {"error": {"message": message}}
    return error


@st.composite
def spelled(draw, pool: list) -> tuple[str, Reason, int | None]:
    message, label, canonical = draw(st.sampled_from(pool))
    flips = draw(st.lists(st.booleans(), min_size=len(message), max_size=len(message)))
    pad = draw(pads)
    return pad + "".join(c.swapcase() if f else c for c, f in zip(message, flips)) + pad[::-1], label, canonical


def _classify(type_name: str, message: str, status: int | None, shape: str) -> Classified:
    return classify(_make(type_name, message, status, shape), provider="openrouter", model="m")


def _key(v: Classified) -> tuple:
    return (v.reason, v.retryable, v.should_compress, v.should_rotate_credential, v.should_fallback,
            sorted(v.error_context))


@settings(max_examples=300, deadline=None)
@given(spelled(POOL), statuses, shapes, st.sampled_from(ANY_TYPE))
def test_every_input_gets_one_deterministic_verdict(drawn, status, shape, type_name):
    message = drawn[0]
    first = _classify(type_name, message, status, shape)
    assert isinstance(first.reason, Reason) and first.reason in REASON_ACTIONS
    assert all(isinstance(x, bool) for x in _key(first)[1:5])
    assert _key(_classify(type_name, message, status, shape)) == _key(first)


@settings(max_examples=400, deadline=None)
@given(spelled(LABELLED[Reason.rate_limit]), statuses, shapes, st.sampled_from(SDK_NEUTRAL))
@example(("Rate limit exceeded, please slow down.", Reason.rate_limit, None), None, "absent", "APIError")
@example(("Rate limit exceeded", Reason.rate_limit, None), None, "dict", "APIError")
@example(("Resource has been exhausted (e.g. check quota).", Reason.rate_limit, 429), 429, "absent", "APIStatusError")
@example(("Resource has been exhausted (e.g. check quota).", Reason.rate_limit, 429), None, "absent", "APIError")
def test_rate_limit_message_is_never_billing(drawn, status, shape, type_name):
    message = drawn[0]
    if status in ACCOUNT_STATUSES:
        return
    assert _classify(type_name, message, status, shape).reason is not Reason.billing, (message, status, shape)


@settings(max_examples=400, deadline=None)
@given(spelled(LABELLED[Reason.context_overflow]), statuses, shapes, st.sampled_from(SDK_NEUTRAL))
@example(("Token limit exceeded", Reason.context_overflow, None), None, "absent", "APIError")
@example(("Context length limit exceeded", Reason.context_overflow, None), None, "dict", "APIError")
@example(("context_length_exceeded", Reason.context_overflow, 500), 503, "absent", "InternalServerError")
def test_overflow_message_is_never_billing_or_auth(drawn, status, shape, type_name):
    message = drawn[0]
    if status in ACCOUNT_STATUSES or status == 429:
        return
    reason = _classify(type_name, message, status, shape).reason
    assert reason not in (Reason.billing, Reason.auth, Reason.auth_permanent), (message, status, shape, reason)


@settings(max_examples=400, deadline=None)
@given(spelled([p for p in POOL if p[2] is not None]), shapes, st.sampled_from(SDK_NEUTRAL))
@example(("Rate limit exceeded, please slow down.", Reason.rate_limit, 429), "absent", "APIError")
@example(("Token limit exceeded", Reason.context_overflow, 400), "absent", "APIError")
@example(("Resource has been exhausted (e.g. check quota).", Reason.rate_limit, 429), "dict", "APIError")
@example(("Unsupported parameter: 'max_tokens' is not supported with this model.", Reason.format_error, 400), "absent",
         "APIError")
def test_statusless_message_gets_the_action_of_its_own_status(drawn, shape, type_name):
    message, _, canonical = drawn
    if canonical in ACCOUNT_STATUSES:  # the status is the verdict there; the words alone need not agree
        return
    bare = _classify(type_name, message, None, "dict" if shape == "sdk" else shape).reason
    stated = _classify(type_name, message, canonical, shape).reason
    assert Reason.unknown in (bare, stated) or REASON_ACTIONS[bare] is REASON_ACTIONS[stated], (
        message, canonical, bare, stated)
