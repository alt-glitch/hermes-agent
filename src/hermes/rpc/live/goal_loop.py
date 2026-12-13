"""After a conversation's turn is answered, its standing goal (`/goal`) is judged and, while it is not
done, the next turn is queued: `main`'s post-turn goal hook (`gateway/run_goals.py`
`_post_turn_goal_continuation`, its terminal UI's chain after `message.complete`). The judge runs on
the finished turn's thread, after `turn.finished` went out; its line goes to the conversation's
followers as a notice, and the continuation is an ordinary queued turn, so a message the user sent
meanwhile runs first.
"""

import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING

from hermes.core.ids import stored_session_id
from hermes.rpc.handlers import config_files
from hermes.rpc.methods import Send
from hermes.rpc.types import RequestId, SessionId
from hermes.slash.goals import JUDGE_MAX_TOKENS, JUDGE_TIMEOUT, GoalManager, goal_budget

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


# The conversations whose clients draw a turn this server queued and show its notices. A chat's turns
# reach it through the gateway's own delivery, which does not carry server-queued turns yet: there the
# loop would spend the goal's budget on replies nobody sees, so it waits for that delivery.
_DELIVERED = frozenset({"tui", "desktop", "cli"})


def after_turn(services: Services, notice: Callable[[SessionId, str], None]) -> Callable[[SessionId, float], None]:
    """The hook `Live` calls after an answered turn of *key* that started at *started* (epoch seconds)."""

    def judge_and_continue(key: SessionId, started: float) -> None:
        row = services.catalog.get(key)
        if row is None or row.source not in _DELIVERED:
            return
        mgr = GoalManager(services.catalog.db, stored_session_id(key),
                          goal_budget(config_files.read(services.home).merged))
        state = mgr.state
        if state is None or not mgr.active() or started < state.created_at:
            return   # no goal, or one set while this turn ran: its own kickoff turn starts the loop

        def judge(system: str, user: str) -> str:
            return services.engine.use(key, lambda session: session.side_text(
                "goal_judge", system, user, max_tokens=JUDGE_MAX_TOKENS, timeout=JUDGE_TIMEOUT))

        decision = mgr.after_turn(_last_answer(services, key), judge)
        if decision.message:
            notice(key, decision.message)
        if decision.should_continue and decision.prompt:
            request = RequestId(f"goal_{uuid.uuid4().hex[:20]}")
            services.live.send(Send(session=key, request=request, text=decision.prompt, mode="queue"),
                               lambda session: services.catalog.get(session) is not None)

    return judge_and_continue


def _last_answer(services: Services, key: SessionId) -> str:
    rows, _more = services.catalog.messages(key, before=None, limit=50)
    for row in reversed(rows):
        if row.role == "assistant" and isinstance(row.content, str) and row.content.strip():
            return row.content
    return ""
