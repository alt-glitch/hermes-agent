"""Real provider errors classify the way their recovery needs.

Each case in ``tests/fixtures/model_error_corpus.json`` is an error a provider, relay or SDK raised,
rebuilt with exactly the observables the classifier reads, together with the verdict
``providers.errors.classify`` owes it: the reason, the recovery hints, the ``error_context`` facts that
recovery reads, and the user-facing message where it is not the exception text. Cases carrying
``old_reason`` are the AC16 counterexamples the original classifier got wrong.
"""

from providers.errors import REASON_ACTIONS, Reason, classify
from tests.fixtures.model_error_corpus import build_error, call_kwargs, load_cases

CASES = load_cases()


def _verdict(case: dict) -> dict:
    error = build_error(case)
    verdict = classify(error, **call_kwargs(case))
    seen = {"reason": verdict.reason.value, "retryable": verdict.retryable, "compress": verdict.should_compress,
            "rotate": verdict.should_rotate_credential, "fallback": verdict.should_fallback}
    if verdict.error_context:
        # reset_at is a wall-clock instant: its presence is the contract, not its value.
        seen["context"] = {k: "*" if k == "reset_at" else v for k, v in sorted(verdict.error_context.items())}
    if verdict.message != str(error)[:500]:
        seen["message"] = verdict.message
    if verdict.status_code != case["error"].get("status"):
        seen["status"] = verdict.status_code
    return seen


def test_every_provider_error_gets_its_labelled_verdict():
    # One test, not one per case: each test gets a fresh HERMES_HOME, and the first classification in a
    # home discovers its plugins (about half a second).
    wrong = [(i, case["source"], seen, case["expect"]) for i, case in enumerate(CASES)
             if (seen := _verdict(case)) != case["expect"]]
    assert not wrong, f"{len(wrong)} of {len(CASES)} cases misclassified:\n" + "\n".join(
        f"#{i} {source}\n   got  {seen}\n   want {want}" for i, source, seen, want in wrong[:20])


def test_every_reason_has_an_action():
    assert set(REASON_ACTIONS) == set(Reason)


class _Response:
    def __init__(self, status_code=None, body=None):
        self.status_code, self._body, self.headers = status_code, body, {}

    def json(self):
        return self._body


def _with(error: Exception, **attrs) -> Exception:
    for name, value in attrs.items():
        setattr(error, name, value)
    return error


def _caused_by(outer: Exception, inner: Exception) -> Exception:
    outer.__cause__ = inner
    return outer


_QUOTA = {"error": {"message": "Usage limit reached, try again in 5 minutes"}}


def test_status_and_body_are_read_wherever_the_sdk_put_them():
    """The corpus stores errors flat; SDKs nest the same facts in several places."""
    shapes = {
        "status attribute": (_with(Exception("Service Unavailable"), status=503), 503, Reason.overloaded),
        "httpx response": (_with(Exception("boom"), response=_Response(529)), 529, Reason.overloaded),
        "botocore response": (_with(Exception("Too many requests"),
                                    response={"ResponseMetadata": {"HTTPStatusCode": 429}}), 429, Reason.rate_limit),
        "cause chain": (_caused_by(Exception("outer"), _with(Exception("inner"), status_code=402, body=_QUOTA)),
                        402, Reason.rate_limit),
        "response json body": (_with(Exception("Error code: 400"), status_code=400,
                                     response=_Response(400, {"error": {"code": "context_length_exceeded"}})),
                               400, Reason.context_overflow),
        "status only in an SSE body": (_with(Exception("stream error"), body={"error": {"code": 401, "message": "x"}}),
                                       401, Reason.auth),
        "class name": (type("RateLimitError", (Exception,), {})("slow down"), 429, Reason.rate_limit),
        "nothing": (Exception("generic"), None, Reason.unknown),
    }
    seen = {name: (v.status_code, v.reason) for name, (error, *_) in shapes.items() if (v := classify(error))}
    assert seen == {name: (status, reason) for name, (_, status, reason) in shapes.items()}
