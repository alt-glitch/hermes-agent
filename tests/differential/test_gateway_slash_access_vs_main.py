"""Who may run which slash command in a chat, against `main`'s own gate.

`main` runs its `gateway/slash_access.py` policy and the refusal its runner builds
(`run_busy.py` `_check_slash_access` and `_slash_access_reply`, in its own words through `t()`) over
the same generated cases: platform blocks with admin and command lists in every spelling users write
(lists, comma strings, `/help`, upper case, retired names, a DM borrowing the group's commands), chat
types, senders, commands and their folded forms. Each case must give the same refusal text, or none
on both sides. Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""
from __future__ import annotations

from typing import Any

from baseline import requires_baseline, run_baseline
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.gateway import slash_access
from hermes.gateway.types import ChatType

pytestmark = requires_baseline

USERS = ("u1", "u2", "admin", "42")
COMMANDS = ("help", "whoami", "status", "model", "goal", "busy", "approve", "deny", "new", "stop", "billing")
NAMES = ("status", "/Status", "MODEL", "approve", "busy", "egress", "subgoal", "codex_runtime", "goal-add",
         "model-runtime", "topup", "commands", " new ")
ARGS = ("", "add buy milk", "remove 1", "subgoals", "--runtime", "--runtime codex", "gpt-5", "egress")

MAIN = r"""
import json, sys
from types import SimpleNamespace
from agent.i18n import t
from gateway.slash_access import display_command, invocation_keys, policy_for_chat_type

def check(policy, user, key):
    if not key or not policy.enabled or policy.can_run(user, key):
        return None
    preview = sorted(policy.user_runnable_commands)
    if preview:
        suffix = (t("gateway.unauthorized.admin_only_can_run") + ", ".join(map(display_command, preview[:12]))
                  + ("…" if len(preview) > 12 else "") + t("gateway.unauthorized.admin_only_whoami_hint"))
    else:
        suffix = t("gateway.unauthorized.admin_only_none")
    return t("gateway.unauthorized.admin_only", command=display_command(key).lstrip("/"), suffix=suffix)

out = []
for case in json.load(sys.stdin):
    policy = policy_for_chat_type(case["extra"], case["chat_type"])
    denials = [check(policy, case["user"], key) for key in invocation_keys(case["command"], case["args"])]
    out.append(None if None in denials else denials[0])
print(json.dumps(out))
"""

_lists = st.one_of(st.none(), st.lists(st.sampled_from(USERS), max_size=3),
                   st.lists(st.sampled_from(USERS), min_size=1, max_size=3).map(",".join))
_commands = st.one_of(st.none(), st.lists(st.sampled_from(NAMES), max_size=4),
                      st.lists(st.sampled_from(NAMES), min_size=1, max_size=3).map(", ".join))
_extra = st.fixed_dictionaries({}, optional={
    "allow_admin_from": _lists, "user_allowed_commands": _commands,
    "group_allow_admin_from": _lists, "group_user_allowed_commands": _commands})
_case = st.fixed_dictionaries({
    "extra": _extra, "chat_type": st.sampled_from(["dm", "group", "channel", "thread", None]),
    "user": st.sampled_from(USERS), "command": st.sampled_from(COMMANDS), "args": st.sampled_from(ARGS)})


def _ours(case: dict[str, Any]) -> str | None:
    chat_type = None if case["chat_type"] is None else ChatType(case["chat_type"])
    rule = slash_access.policy(case["extra"], chat_type)
    return slash_access.denial(rule, case["user"], case["command"], case["args"])


def test_the_refusal_is_mains_for_every_case() -> None:
    seen: list[dict[str, Any]] = []

    @settings(max_examples=600, deadline=None, database=None, suppress_health_check=list(HealthCheck))
    @given(_case)
    def draw(case: dict[str, Any]) -> None:
        seen.append(case)

    draw()
    cases = seen
    theirs = run_baseline(MAIN, cases)
    mismatches = [(case, mine, main) for case, mine, main in zip(cases, map(_ours, cases), theirs, strict=True)
                  if mine != main]
    assert not mismatches, mismatches[:5]
    assert any(t is not None for t in theirs) and any(t is None for t in theirs)
