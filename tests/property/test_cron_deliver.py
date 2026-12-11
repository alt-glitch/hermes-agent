"""A report the run meant to deliver is never suppressed; an intended silence is never delivered (CRON-11).
Where a job's result goes follows `main`'s resolution order (local, origin, platform:chat, platform, all)."""
from datetime import UTC

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.cron.deliver import Target, resolve, silent
from hermes.cron.record import Job, decode

MARKERS = ["[SILENT]", "SILENT", "NO_REPLY", "NO REPLY", "silent", "No reply", "[silent]"]
WRAPS = ["{}", "`{}`", "**{}**", "```\n{}\n```", "  {}  ", "_{}_"]
words = st.text(st.characters(categories=("L", "N"), max_codepoint=0x24F), min_size=2, max_size=12)
content_line = st.lists(words, min_size=2, max_size=8).map(" ".join)


@given(st.sampled_from(MARKERS), st.sampled_from(WRAPS))
def test_a_marker_alone_is_silence(marker: str, wrap: str) -> None:
    assert silent(wrap.format(marker))


@given(st.lists(content_line, min_size=1, max_size=5), st.sampled_from(MARKERS), st.integers(0, 6))
@example(["ALERT: disk 98% full on db-1"], "Silent", 1)
@example(["Inbox check: 3 emails need an answer today.", "", "Status of last reminder:"], "No reply", 3)
@example(["Actually the deploy failed: rollback needed"], "SILENT", 0)
def test_a_report_with_a_marker_line_is_delivered(lines: list[str], marker: str, at: int) -> None:
    """The counterexamples are `main`'s (`notes/bugclasses/cron-time-misc.md` CRON-11): each was
    suppressed there."""
    lines = list(lines)
    lines.insert(min(at, len(lines)), marker)
    assert not silent("\n".join(lines))


def test_one_line_bracketed_note_is_silence() -> None:
    assert silent("[SILENT] No changes detected")
    assert not silent("Silent retry succeeded")


def _job(**fields: object) -> Job:
    job = decode(0, {"id": "job1", "schedule": {"kind": "interval", "minutes": 5}, **fields}, UTC)
    assert isinstance(job, Job), job
    return job


HOMES = {"telegram": Target("telegram", "111"), "discord": Target("discord", "222"),
         "loopback": Target("loopback", "home")}


@given(st.permutations(sorted(HOMES)))
def test_origin_without_origin_takes_the_first_home_in_mains_order(order: list[str]) -> None:
    homes = {p: HOMES[p] for p in order}
    assert resolve(_job(deliver="origin"), homes)[0] == [HOMES["telegram"]]


def test_resolution_order_and_duplicates() -> None:
    origin = {"platform": "telegram", "chat_id": "-100", "thread_id": "7"}
    targets, skipped = resolve(_job(deliver="origin, telegram:-100, discord, local, slack", origin=origin), HOMES)
    assert targets == [Target("telegram", "-100", "7"), HOMES["discord"]]
    assert skipped == ["delivery target 'slack' skipped: slack has no home channel"]
    assert resolve(_job(deliver="local"), HOMES) == ([], [])
    assert resolve(_job(), HOMES) == ([], [])
    assert resolve(_job(deliver="all"), HOMES)[0] == [HOMES["telegram"], HOMES["discord"], HOMES["loopback"]]
    failing = _job(deliver="telegram", failure_deliver="discord:9")
    assert resolve(failing, HOMES, for_failure=True)[0] == [Target("discord", "9")]
