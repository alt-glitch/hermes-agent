"""AC15: a streamed tool call runs only with the arguments the model finished emitting.

Generated argument objects hold strings full of ``}]{[",\\`` and control characters, numbers
including ``1e400``, nesting and lists, serialized with varied spacing. Invariants:

- intact text is ``Complete`` and unchanged, and its canonical replay form is RFC 8259 JSON with
  the same value (no ``Infinity``);
- any cut prefix is ``Truncated`` unless the provider reported the call finished, and when a
  finished call is repaired, every key, string and number in the result is one the model wrote at
  that place (a repair only drops a tail, never rewrites);
- repair is idempotent.
"""

import json
from decimal import Decimal

from hypothesis import example, given, settings, strategies as st

from providers.wire.args import Complete, Truncated, assemble, canonical, repair

tricky = st.text(alphabet=st.sampled_from(list('ab }]{[",\\:\n\t') + ["é"]), max_size=8)
numbers = st.sampled_from(["0", "-0", "3", "300", "1.50", "1e400", "-2.5E-3", "12345678901234567890"])
scalars = st.one_of(tricky.map(json.dumps), numbers, st.sampled_from(["true", "false", "null"]))


def _obj(children):
    return st.dictionaries(tricky, children, max_size=3).map(lambda d: "{" + ", ".join(f"{json.dumps(k)}: {v}" for k, v in d.items()) + "}")


values = st.recursive(scalars, lambda c: st.one_of(_obj(c), st.lists(c, max_size=3).map(lambda v: "[" + ", ".join(v) + "]")),
                      max_leaves=8)
documents = st.dictionaries(tricky, values, min_size=1, max_size=4).map(
    lambda d: "{" + ", ".join(f"{json.dumps(k)}: {v}" for k, v in d.items()) + "}")


def _exact(text):
    """Parse keeping numbers as their exact decimal value and rejecting NaN/Infinity tokens."""
    def reject(token):
        raise ValueError(token)
    return json.loads(text, parse_float=Decimal, parse_int=Decimal, parse_constant=reject)


def _consistent(got, original):
    """``got`` keeps what it has of ``original`` exactly: a dict's keys map to consistent values,
    a list is a consistent prefix, a scalar is equal."""
    if isinstance(original, dict):
        return isinstance(got, dict) and all(k in original and _consistent(v, original[k]) for k, v in got.items())
    if isinstance(original, list):
        return isinstance(got, list) and len(got) <= len(original) and all(map(_consistent, got, original))
    return got == original and type(got) is type(original)


@settings(max_examples=300, deadline=None)
@given(documents)
@example('{"x": 1e400}')
def test_finished_text_runs_unchanged(doc):
    assert assemble(doc, provider_finished=False) == Complete(doc, repaired=False)
    assert _exact(canonical(doc)) == _exact(doc)


R1 = '{"path": "a.py", "content": "x = [1, 2, ]"}'
TIMEOUT = '{"cmd": "x", "timeout": 300}'


@settings(max_examples=300, deadline=None)
@given(documents, st.integers(min_value=0), st.booleans())
@example(R1, len(R1) - 2, True)
@example(TIMEOUT, TIMEOUT.index("00}"), True)
def test_cut_text_never_runs_altered(doc, k, finished):
    prefix = doc[:1 + k % (len(doc) - 1)]
    result = assemble(prefix, provider_finished=finished)
    if isinstance(result, Truncated):
        return
    assert finished, f"a dropped stream ran: {prefix!r} -> {result.text!r}"
    assert _consistent(_exact(result.text), _exact(doc)), f"{prefix!r} -> {result.text!r} alters {doc!r}"


@settings(max_examples=300, deadline=None)
@given(documents, st.data())
def test_repair_is_idempotent(doc, data):
    fixed = repair(doc[:data.draw(st.integers(1, len(doc)))])
    if fixed is not None:
        assert repair(fixed) == fixed
