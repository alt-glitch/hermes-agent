"""The password managers' unlock sessions (main agent/vault_backends/unlock.py and tests/agent/
test_vault_unlock_tokens.py), over generated runs of unlocks, locks, uses and idle time:

- a token lives until it has been idle for the idle time, or a lock: never longer, never shorter;
- a use refreshes the idle time, a status read does not;
- an unlock that began before a lock never commits after it (a slow `bw unlock` must not undo a Lock);
- the expiry timer drops what is idle without anyone calling (main: by a timer, not at the next call).
"""

from collections.abc import Callable

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.tools.browser.vault.sources import Manager, Sessions

IDLE = 100.0


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Timers:
    """Timers started by the store (a delay from now), fired by the test once the clock reaches their time."""

    def __init__(self, clock: Clock | None = None) -> None:
        self.clock = clock or Clock()
        self.armed: list[tuple[float, Callable[[], None], "Timer"]] = []

    def start(self, delay: float, run: Callable[[], None]) -> "Timer":
        timer = Timer()
        self.armed.append((self.clock.now + delay, run, timer))
        return timer


class Timer:
    def __init__(self) -> None:
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


step = st.one_of(
    st.tuples(st.just("unlock"), st.sampled_from(Manager)),
    st.tuples(st.just("lock"), st.sampled_from([*Manager, None])),
    st.tuples(st.just("use"), st.sampled_from(Manager)),
    st.tuples(st.just("read"), st.sampled_from(Manager)),
    st.tuples(st.just("wait"), st.floats(0, 2 * IDLE)),
)


@given(st.lists(step, max_size=30))
# A use moves expiry later, so the first timer fires early, finds nothing idle and arms again for the rest.
@example([("unlock", Manager.BITWARDEN), ("wait", 50.0), ("use", Manager.BITWARDEN), ("wait", 60.0),
          ("read", Manager.BITWARDEN), ("wait", 45.0), ("read", Manager.BITWARDEN)])
# The float edge where `now - last_used >= idle` and `last_used + idle - now` disagreed: one deadline settles it.
@example([("unlock", Manager.BITWARDEN), ("wait", 60.09999999999998), ("use", Manager.BITWARDEN), ("wait", 100.0),
          ("read", Manager.BITWARDEN)])
def test_a_token_lives_exactly_until_idle_or_lock(steps: list[tuple[str, object]]) -> None:
    clock = Clock()
    timers = Timers(clock)
    sessions = Sessions(idle=IDLE, clock=clock, start_timer=timers.start)
    # The model: when each manager was last used, if unlocked.
    used: dict[Manager, float] = {}
    for kind, arg in steps:
        if kind == "unlock" and isinstance(arg, Manager):
            assert sessions.commit(arg, f"token-{arg}", sessions.begin(arg))
            used[arg] = clock.now
        elif kind == "lock":
            sessions.lock(arg if isinstance(arg, Manager) else None)
            for manager in Manager if arg is None else (arg,):
                used.pop(manager, None)
        elif kind == "use" and isinstance(arg, Manager):
            alive = arg in used and used[arg] + IDLE > clock.now
            assert (sessions.token(arg) == f"token-{arg}") is alive
            if alive:
                used[arg] = clock.now
            else:
                used.pop(arg, None)
        elif kind == "read" and isinstance(arg, Manager):
            alive = arg in used and used[arg] + IDLE > clock.now
            assert sessions.unlocked(arg) is alive
            if not alive:
                used.pop(arg, None)
        elif kind == "wait" and isinstance(arg, float):
            clock.now += arg
            # Fire every live timer now due, as the daemon thread would.
            while due := [t for t in timers.armed if not t[2].cancelled and t[0] <= clock.now]:
                timers.armed.remove(due[0])
                due[0][1]()
            for manager in [m for m, at in used.items() if at + IDLE <= clock.now]:
                del used[manager]
                # Expired by the timer: gone without anyone asking.
                assert repr(sessions).count(manager.value) == 0


def test_an_unlock_that_began_before_a_lock_never_commits() -> None:
    sessions = Sessions(idle=IDLE, clock=Clock(), start_timer=Timers().start)
    generation = sessions.begin(Manager.BITWARDEN)
    sessions.lock(Manager.BITWARDEN)
    assert not sessions.commit(Manager.BITWARDEN, "late", generation)
    assert not sessions.unlocked(Manager.BITWARDEN)
    # Locking every manager fences each one, and a fresh unlock after it commits.
    generation = sessions.begin(Manager.ONEPASSWORD)
    sessions.lock()
    assert not sessions.commit(Manager.ONEPASSWORD, "late", generation)
    assert sessions.commit(Manager.ONEPASSWORD, "fresh", sessions.begin(Manager.ONEPASSWORD))


def test_the_token_never_shows_in_a_repr() -> None:
    sessions = Sessions(idle=IDLE, clock=Clock(), start_timer=Timers().start)
    sessions.commit(Manager.BITWARDEN, "secret-session-value", sessions.begin(Manager.BITWARDEN))
    assert "secret-session-value" not in repr(sessions)
