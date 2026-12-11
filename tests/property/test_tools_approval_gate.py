"""Approval gate properties: TS03 (every prompt ends in exactly one outcome, and only the user's own
"deny" reads as a denial) and TS04 (an "always" answer patches `command_allowlist` without losing
what anyone else wrote there, and never truncates a file it cannot read)."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools import ApprovalReply, ConversationState, NoReply, Outcome, ToolContext
from hermes.tools.approval import Allow, Block, Kind, Request, check
from hermes.tools.approval.grants import remember_always
from hermes.tools.approval.policy import read_allowlist

FLAGGED = "rm -rf ./build-output"
CONSENT = ("once", "session", "always")

replies = st.one_of(
    st.sampled_from((*CONSENT, "deny")).map(ApprovalReply),
    st.text(max_size=8).map(ApprovalReply),  # type: ignore[arg-type]
    st.sampled_from(list(Outcome)).map(lambda o: NoReply(o, "why")),
)


def _ctx(home: Path, state: ConversationState, reply, *, mode: str, guardian_says: str | None) -> ToolContext:
    (home / "config.yaml").write_text(f"approvals:\n  mode: {mode}\n", encoding="utf-8")
    environ = {"PATH": os.environ.get("PATH", "")}
    return ToolContext(home=Home.at(home), cwd=home, environ=environ,
                       config=ConfigStore(home).load(lookup=environ.get), session_id="s", platform="cli",
                       state=state, ask=lambda _q: reply,
                       guardian=None if guardian_says is None else (lambda _s, _u: guardian_says))


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(reply=replies, mode=st.sampled_from(["manual", "smart"]),
       guardian_says=st.sampled_from([None, "APPROVE", "DENY", "ESCALATE", "garbage"]))
@example(reply=NoReply(Outcome.CANCELLED, "the session ended"), mode="manual", guardian_says=None)
@example(reply=NoReply(Outcome.UNDELIVERED, "no client"), mode="smart", guardian_says="DENY")
def test_one_outcome_and_only_a_deny_is_a_denial(reply, mode: str, guardian_says: str | None) -> None:
    """TS03. Baseline counterexample class (2dfb795cb7, 6332216384): an undelivered or withdrawn
    prompt was reported as the user's denial. Here: a NoReply never allows and never reads as
    "denied"; only ApprovalReply("deny") does; only once/session/always allow; a remembered grant
    appears only after session/always outside a one-shot (guardian-denied) prompt."""
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        state = ConversationState()
        verdict = check(Request(Kind.COMMAND, FLAGGED), _ctx(home, state, reply, mode=mode,
                                                             guardian_says=guardian_says))
        assert isinstance(verdict, Allow | Block)
        if mode == "smart" and guardian_says == "APPROVE":
            assert isinstance(verdict, Allow) and not state.approvals.session_keys
            return
        if isinstance(reply, NoReply):
            assert isinstance(verdict, Block) and verdict.outcome in ("timeout", "cancelled")
            assert "User denied" not in verdict.message
        elif reply.decision == "deny":
            assert isinstance(verdict, Block) and verdict.outcome == "denied"
        elif reply.decision in CONSENT:
            assert isinstance(verdict, Allow)
        else:
            assert isinstance(verdict, Block) and verdict.outcome == "unrecognized_answer"
        one_shot = mode == "smart" and guardian_says == "DENY"
        remembers = isinstance(reply, ApprovalReply) and reply.decision in ("session", "always") and not one_shot
        assert bool(state.approvals.session_keys) == remembers


keys = st.sampled_from(["recursive delete", "delete in root path", "git force push (rewrites remote history)",
                        "make deploy", "podman *", "SQL DROP"])


class AllowlistFile(RuleBasedStateMachine):
    """TS04. Two conversations answer "always" while the user edits `command_allowlist` by hand and
    sometimes breaks the file. Baseline (9b06d3d081): saving the allowlist deleted entries the
    user added by hand and resurrected ones they removed."""

    def __init__(self) -> None:
        super().__init__()
        self.dir = Path(tempfile.mkdtemp())
        self.model: set[str] = set()
        self.broken = False
        self.path.write_text("# my notes\nmodel:\n  default: m\n", encoding="utf-8")

    @property
    def path(self) -> Path:
        return self.dir / "config.yaml"

    def _write(self, entries: set[str]) -> None:
        ConfigStore(self.dir).set(("command_allowlist",), sorted(entries))

    @rule(key=keys, writer=st.integers(0, 1))
    def answer_always(self, key: str, writer: int) -> None:
        remember_always(self.dir, [key])
        if not self.broken:
            self.model.add(key)

    @rule(entry=keys)
    def user_adds(self, entry: str) -> None:
        if not self.broken:
            self.model.add(entry)
            self._write(self.model)

    @rule(entry=keys)
    def user_removes(self, entry: str) -> None:
        if not self.broken:
            self.model.discard(entry)
            self._write(self.model)

    @precondition(lambda self: not self.broken)
    @rule()
    def user_breaks_the_file(self) -> None:
        self.saved = self.path.read_text(encoding="utf-8")
        self.path.write_text(self.saved + "\n  : [unclosed\n", encoding="utf-8")
        self.broken = True

    @rule()
    def user_repairs_the_file(self) -> None:
        if self.broken:
            self.path.write_text(self.saved, encoding="utf-8")
            self.broken = False

    @invariant()
    def file_matches_the_model(self) -> None:
        if self.broken:
            assert self.path.read_text(encoding="utf-8").endswith("\n  : [unclosed\n")
            return
        text = self.path.read_text(encoding="utf-8")
        assert text.startswith("# my notes\n")
        assert set(read_allowlist(ConfigStore(self.dir).user().get("command_allowlist"))) == self.model


TestAllowlistFile = AllowlistFile.TestCase
TestAllowlistFile.settings = settings(max_examples=60, stateful_step_count=25, deadline=None)
