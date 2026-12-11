"""AC10 (compression produces a lossy transcript), for skills: a skill whose instructions leave the
context always leaves a `[SKILL_PRUNED: ...]` marker naming how to reload it, and the rule for
reacting to markers is stated exactly once wherever a marker is.

Generated conversations of user turns, `skill_view` rounds (skills of several sizes, some loaded
twice), `/skill` turns that carry a skill inline, and terminal reads, compacted through
`compaction.compact` (twice: the second compaction updates the first summary) by a summarizer that
paraphrases markers away or keeps them. After each compaction, for every skill whose instructions
were in the rows (a whole `skill_view` body, a `/skill` turn) or named by a marker before it: either
its body is still in the rows whole, or a row names its marker. Real files, the real archive; the
summarizer is the only stand-in (the property is about what compaction does with any reply).
"""

import json
import re
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.agent.compaction import CompactionPolicy, Outcome, Place, compact
from hermes.agent.compaction.row_kinds import read, rows_of
from hermes.core.config.store import Config

SKILLS = ("deploy", "lint", "review", "checks")
POLICY = CompactionPolicy.from_config(Config({"model": {"context_length": 64_000},
                                              "compression": {"threshold_tokens": 6_000}}))
RULE = "## Skill Safety Rule"


def marker(name: str) -> str:
    return f"[SKILL_PRUNED: content lost in compression; reload with skill_view(name='{name}')]"


def body(name: str, steps: int) -> str:
    return f"# {name}\n" + "".join(f"{n}. Step {n} of the {name} procedure.\n" for n in range(steps))


def invoked(name: str, steps: int, instruction: str) -> dict:
    return {"role": "user", "content": (
        f'[IMPORTANT: The user has invoked the "{name}" skill, indicating they want you to follow its '
        f"instructions. The full skill content is loaded below.]\n\n{body(name, steps)}\n\n"
        f"The user has provided the following instruction alongside the skill invocation: {instruction}")}


def round_of(n: int, kind: str, name: str, size: int) -> list[dict]:
    call_id = f"call_{n}"
    if kind == "skill":
        args, content = {"name": name}, json.dumps({"success": True, "name": name, "content": body(name, size)})
    else:
        args, content = {"command": f"cat f{n}.txt"}, json.dumps({"output": "word " * (size * 8), "exit_code": 0})
    tool = "skill_view" if kind == "skill" else "terminal"
    return [{"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": tool, "arguments": json.dumps(args)}}]},
        {"role": "tool", "tool_call_id": call_id, "content": content}]


STEP = st.tuples(st.sampled_from(["skill", "terminal", "terminal"]), st.sampled_from(SKILLS), st.integers(1, 120))
TURN = st.tuples(st.booleans(), st.sampled_from(SKILLS), st.integers(1, 80), st.lists(STEP, max_size=8))
SETTINGS = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


def build(turns: list, start: int) -> list[dict]:
    rows: list[dict] = []
    for t, (slash, name, size, steps) in enumerate(turns):
        rows.append(invoked(name, size, f"do part {t}") if slash else {"role": "user", "content": f"turn {t}: go on"})
        for k, (kind, skill, amount) in enumerate(steps):
            rows += round_of(start + t * 10 + k, kind, skill, amount)
        rows.append({"role": "assistant", "content": f"turn {t} done"})
    return rows


def carried(rows: list[dict]) -> dict[str, list[str]]:
    """Each skill whose instructions the rows hold (or a marker names): the bodies that carry it."""
    found: dict[str, list[str]] = {}
    for row in rows:
        text = str(row.get("content") or "")
        if row.get("role") == "tool" and text.startswith("{") and '"success": true' in text:
            found.setdefault(json.loads(text)["name"], []).append(text)  # the result as the model reads it
        match = re.match(r'\[IMPORTANT: The user has invoked the "([^"]+)" skill', text)
        if row.get("role") == "user" and match:
            found.setdefault(match.group(1), []).append(text.split("\n\n", 1)[1].split("\n\nThe user has", 1)[0])
        for name in re.findall(r"reload with skill_view\(name='([^']+)'\)", text):
            found.setdefault(name, [])
    return found


def assert_no_ghost(before: list[dict], after: list[dict]) -> None:
    texts = [str(row.get("content") or "") for row in after]
    joined = "\n".join(texts)
    for name, bodies in carried(before).items():
        whole = any(b and b in joined for b in bodies)
        assert whole or marker(name) in joined, f"skill {name!r} left without a marker"
    if "[SKILL_PRUNED:" in joined:
        assert joined.count(RULE) == 1, f"the skill rule appears {joined.count(RULE)} times"


def summarizer(keep_markers: bool):
    def summarize(messages: tuple[dict, ...]) -> str:
        seen = "\n".join(str(m.get("content") or "") for m in messages)
        kept = sorted(set(re.findall(r"\[SKILL_PRUNED:[^\]]*\]", seen))) if keep_markers else []
        return "## Goal\nKeep working.\n" + "\n".join(kept)
    return summarize


# Found against `main`'s rule (skills named only from calls among the summarized rows): the first
# compaction merges its summary into `lint`'s call row; the second summarizes that row away and
# drops `lint`'s result with it (its call is gone), leaving no marker for `lint`.
STRANDED = ([(False, "deploy", 1, []), (False, "deploy", 1, [("skill", "deploy", 77), ("skill", "lint", 1)])],
            [(False, "deploy", 1, [])])


# The newest turn's oldest round, a `skill_view`, is past the newest six rounds the tail keeps whole:
# demoted at compaction, it must carry its marker (a broken demotion without it is caught here only).
STALE = ([(False, "lint", 1, [("terminal", "lint", 120)] * 4)] * 3
         + [(False, "deploy", 1, [("skill", "checks", 60)] + [("terminal", "lint", 5)] * 7)], [(False, "lint", 1, [])])


@SETTINGS
@given(first=st.lists(TURN, min_size=2, max_size=6), second=st.lists(TURN, min_size=1, max_size=4),
       keep=st.booleans())
@example(first=STRANDED[0], second=STRANDED[1], keep=False)
@example(first=STALE[0], second=STALE[1], keep=False)
def test_a_skill_that_leaves_the_context_leaves_a_marker(tmp_path_factory, first: list, second: list,
                                                         keep: bool) -> None:
    home = Path(tmp_path_factory.mktemp("skills"))
    place = Place(home, str(home), "sid", "2026-01-02")
    rows = read(build(first, 0))
    result = compact(rows, POLICY, place, summarizer(keep))
    if result.outcome is Outcome.COMPACTED:
        assert_no_ghost(rows_of(rows), rows_of(result.rows))
        rows = list(result.rows)
    rows += read(build(second, 1_000))
    result = compact(rows, POLICY, place, summarizer(keep))
    if result.outcome is Outcome.COMPACTED:
        assert_no_ghost(rows_of(rows), rows_of(result.rows))
