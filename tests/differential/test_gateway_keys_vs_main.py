"""Session keys are users' data: for every id, `:` and `%` included, `hermes.gateway.session_key`
(the label resolution starts from) must give the key `main`'s `gateway.session.build_session_key`
gives, byte for byte. Beside the key, whether the conversation is its sender's alone
(`hermes.gateway.keys.single_principal`, `main`'s `is_single_principal_session`: who `/yolo` may turn on for).

Runs `main` once over a batch of generated sources (skipped unless `HERMES_BASELINE` is set).
WhatsApp is left out: its adapter canonicalizes ids before keying, which the rewrite does in the
adapter, not in the key function.
"""

import random

from baseline import requires_baseline, run_baseline

from hermes.gateway import ChatRef, ChatType, KeyPolicy, Sender, session_key
from hermes.gateway.keys import single_principal

_CODE = r"""
import json, sys
from gateway.config import Platform
from gateway.session import SessionSource, build_session_key
out = []
for case in json.load(sys.stdin):
    source = SessionSource(platform=Platform(case["platform"]), chat_id=case["chat_id"], chat_type=case["chat_type"],
                           user_id=case["user_id"], user_id_alt=case["user_id_alt"], thread_id=case["thread_id"],
                           scope_id=case["scope_id"], prospective_thread_id=case["prospective"],
                           shared_session=case["shared"])
    out.append(build_session_key(source, case["group_per_user"], case["thread_per_user"], case["profile"]))
print(json.dumps(out))
"""

_SINGLE = r"""
import json, sys
from gateway.config import Platform
from gateway.session import SessionSource, is_single_principal_session
out = []
for case in json.load(sys.stdin):
    source = SessionSource(platform=Platform(case["platform"]), chat_id=case["chat_id"], chat_type=case["chat_type"],
                           user_id=case["user_id"], user_id_alt=case["user_id_alt"], thread_id=case["thread_id"],
                           scope_id=case["scope_id"], prospective_thread_id=case["prospective"],
                           shared_session=case["shared"])
    out.append(is_single_principal_session(source, group_sessions_per_user=case["group_per_user"],
                                           thread_sessions_per_user=case["thread_per_user"]))
print(json.dumps(out))
"""


def _cases(count: int, platforms: tuple[str, ...] = ("telegram", "slack", "discord", "matrix", "signal")
           ) -> list[dict[str, object]]:
    rng = random.Random(7)

    def maybe(pool: list[str]) -> str | None:
        return rng.choice([None, *pool])

    cases = []
    for _ in range(count):
        cases.append({
            "platform": rng.choice(platforms),
            "chat_id": rng.choice(["", "123", "-100200", "C42", "D9", "!room:example.org", "group:aGk=", "a:1x%2"]),
            "chat_type": rng.choice([t.value for t in ChatType]),
            "user_id": maybe(["77", "U1", "alice", "@u:example.org"]), "user_id_alt": maybe(["lid9", "29:x"]),
            "thread_id": maybe(["5", "1700.1", "$ev:example.org"]), "scope_id": maybe(["T123"]),
            "prospective": maybe(["th8"]),
            "shared": rng.random() < 0.2, "group_per_user": rng.random() < 0.7, "thread_per_user": rng.random() < 0.3,
            "profile": rng.choice([None, "default", "main", "work"]),
        })
    return cases


@requires_baseline
def test_keys_match_main_byte_for_byte() -> None:
    cases = _cases(600)
    expected = run_baseline(_CODE, cases)
    for case, want in zip(cases, expected, strict=True):
        chat = ChatRef(platform=str(case["platform"]), chat_id=str(case["chat_id"]),
                       chat_type=ChatType(case["chat_type"]), thread_id=case["thread_id"],  # type: ignore[arg-type]
                       scope_id=case["scope_id"], prospective_thread_id=case["prospective"],  # type: ignore[arg-type]
                       shared=bool(case["shared"]))
        sender = Sender(id=case["user_id"], id_alt=case["user_id_alt"])  # type: ignore[arg-type]
        policy = KeyPolicy(group_per_user=bool(case["group_per_user"]), thread_per_user=bool(case["thread_per_user"]))
        assert session_key(chat, sender, policy, str(case["profile"] or "default")) == want, case


def _chat(case: dict[str, object]) -> tuple[ChatRef, Sender, KeyPolicy]:
    chat = ChatRef(platform=str(case["platform"]), chat_id=str(case["chat_id"]),
                   chat_type=ChatType(case["chat_type"]), thread_id=case["thread_id"],  # type: ignore[arg-type]
                   scope_id=case["scope_id"], prospective_thread_id=case["prospective"],  # type: ignore[arg-type]
                   shared=bool(case["shared"]))
    sender = Sender(id=case["user_id"], id_alt=case["user_id_alt"])  # type: ignore[arg-type]
    return chat, sender, KeyPolicy(bool(case["group_per_user"]), bool(case["thread_per_user"]))


@requires_baseline
def test_who_a_conversation_belongs_to_matches_main() -> None:
    cases = _cases(600, ("telegram", "slack", "discord", "matrix", "signal", "ntfy"))
    expected = run_baseline(_SINGLE, cases)
    for case, want in zip(cases, expected, strict=True):
        assert single_principal(*_chat(case)) == want, case
