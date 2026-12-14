"""Bot Mode's relay roster and addressing against `main`'s (bots/relay.py): the rows a desktop push keeps, which agent
a target names across connections, the one form each agent is offered under, and the sender stamp a relayed message
gets on the receiving gateway (#103731); and the outbox drain: which envelopes it hands out, in what order, and the
answers it writes for the ones that waited too long.

Rosters, targets and stamps are drawn by Hypothesis once per run (colliding handles and titles, the `default`
profile, invalid rows, mixed case, connection-qualified forms) and sent to `main` in one batch.
"""

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.tools.bots import relay

pytestmark = requires_baseline

MAIN_ADDRESSING = """
import json, sys, tempfile
from bots.relay import (qualify_sender_stamp, read_remote_roster, remote_target_forms, resolve_remote_target,
                        write_remote_roster)
out = []
for rows, targets, taken, stamps in json.load(sys.stdin):
    folder = tempfile.mkdtemp()
    count = write_remote_roster(folder, rows)
    roster = read_remote_roster(folder)
    found = []
    for target in targets:
        match = resolve_remote_target(target, roster)
        found.append(match if match is None or match == "ambiguous" else [match["connection_id"], match["profile"]])
    out.append([count, roster, found, remote_target_forms(roster, set(taken)),
                [qualify_sender_stamp(m, h, c, roster, set(taken)) for m, h, c in stamps]])
print(json.dumps(out))
"""

PROFILES = st.sampled_from(["default", "work", "scribe", "Ops", "a-b", "x" * 64, "x" * 65, "bad name", "", " work "])
HANDLES = st.sampled_from(["", "@hermes", "hermes", "work", "Scribe", "cos-bot", "ops", "@"])
CONNECTIONS = st.sampled_from(["mini", "box", "Mini", "cloud-1", "", "bad id"])
TITLES = st.sampled_from(["", "CoS Bot", "Hermes", "Scribe", "Ops Lead", "work", "  Night  Owl ", "Ünïcode Bot"])
ROW = st.fixed_dictionaries(
    {"profile": PROFILES, "connection_id": CONNECTIONS},
    optional={"handle": HANDLES, "title": TITLES, "connection_label": st.sampled_from(["", "Mac mini", "y" * 90]),
              "description": st.sampled_from(["", " two\n lines ", "z" * 170]),
              "online": st.sampled_from([True, False, None, "yes", 1])})
ROWS = st.lists(ROW | st.sampled_from([None, "row", 7]), max_size=6)
TAKEN = st.lists(st.sampled_from(["default", "hermes", "work", "scribe", "cos-bot", "ops-lead"]), max_size=3,
                 unique=True)
STAMP_BODY = st.sampled_from(["Message from 🤖 Chief (@hermes): hi", "Message from 🤖 A (@work): two\nlines",
                              "Message from 🤖 B (@bad handle): x", "no stamp here", "Message from 🤖 (@hermes): "])


def _target_forms(rows: list[Any]) -> list[str]:
    """Targets worth asking about: every bare form of every row, qualified ones, and a few that name nobody."""
    out = ["", "@", "nobody", "hermes@", "@hermes@mini", "work@nowhere"]
    for row in rows:
        if isinstance(row, dict):
            for form in (row.get("handle"), row.get("profile"), row.get("title")):
                if isinstance(form, str) and form:
                    out += [form, form.upper(), f"{form}@{row.get('connection_id')}"]
    return out


def _cases() -> list[list[Any]]:
    drawn: list[list[Any]] = []

    @settings(max_examples=250, database=None, suppress_health_check=list(HealthCheck))
    @given(ROWS, TAKEN, st.lists(st.tuples(STAMP_BODY, HANDLES, CONNECTIONS), max_size=4))
    def draw(rows: list[Any], taken: list[str], stamps: list[tuple[str, str, str]]) -> None:
        drawn.append([rows, _target_forms(rows), taken, [list(s) for s in stamps]])

    draw()
    # A title that slugs to another row's handle: the exact handle wins, not "ambiguous" (main resolve_remote_target).
    colliding = [{"profile": "ops", "handle": "ops", "connection_id": "mini"},
                 {"profile": "lead", "handle": "lead", "connection_id": "box", "title": "Ops"}]
    return [*drawn, [colliding, _target_forms(colliding), [], [["Message from 🤖 Ops (@ops): hi", "ops", "mini"]]]]


def _mine(case: list[Any], folder: Path) -> list[Any]:
    rows, targets, taken, stamps = case
    count = relay.write_roster(folder, rows, time.time())
    roster = relay.roster(folder)
    found: list[Any] = []
    for target in targets:
        match = relay.resolve(target, roster)
        found.append(match if match is None or match == "ambiguous" else [match.connection_id, match.profile])
    return [count, [row.json() for row in roster], found, relay.forms(roster, set(taken)),
            [relay.qualify_stamp(m, h, c, roster, set(taken)) for m, h, c in stamps]]


def test_roster_addressing_and_stamps_match_main(tmp_path: Path) -> None:
    cases = _cases()
    theirs = run_baseline(MAIN_ADDRESSING, cases)
    mismatched = []
    for index, (case, expected) in enumerate(zip(cases, theirs, strict=True)):
        folder = tmp_path / str(index)
        mine = _mine(case, folder)
        if mine != expected:
            mismatched.append((case, mine, expected))
    assert mismatched == []


MAIN_DRAIN = """
import json, sys
from pathlib import Path
from bots.relay import claim_pending_envelopes
folder = json.load(sys.stdin)
out = [e["id"] for e in claim_pending_envelopes(folder)]
replies = {p.stem: [json.loads(p.read_text())[k] for k in ("reply", "error", "reason")]
           for p in sorted((Path(folder) / "bot_relay" / "replies").glob("*.json"))}
again = [e["id"] for e in claim_pending_envelopes(folder)]
print(json.dumps([out, replies, again, sorted(p.name for p in (Path(folder) / "bot_relay" / "claimed").iterdir())]))
"""


def _envelope(ident: int, created: float) -> dict[str, Any]:
    return {"id": f"{ident:032x}", "created_at": int(created), "canonical_delivery_v1": True, "from_profile": "work",
            "from_handle": "work", "target_connection": "mini", "target_profile": "scribe", "target_handle": "scribe",
            "message": f"message {ident}"}


def _drain_folder(root: Path, now: float) -> None:
    """An outbox as a desktop that was away finds it: fresh, expired and unreadable envelopes queued out of order,
    claimed ones with and without their reply, and one claimed so long ago its sender stopped waiting."""
    base = root / "bot_relay"
    for sub in ("outbox", "claimed", "replies"):
        (base / sub).mkdir(parents=True)
    queued = [(1, now - 30, now - 5), (2, now - 10, now - 50), (3, now - relay.ENVELOPE_TTL - 60, now - 20),
              (4, now - 20, now - 20)]
    for ident, created, mtime in queued:
        path = base / "outbox" / f"{ident:032x}.json"
        path.write_text(json.dumps(_envelope(ident, created)))
        os.utime(path, (mtime, mtime))
    (base / "outbox" / "broken.json").write_text("{not json")
    claimed = [(5, now - 100, now - 90, None), (6, now - 100, now - 95, "done"),
               (7, now - relay.REPLY_WAIT - 100, now - relay.REPLY_WAIT - 100, None)]
    for ident, created, mtime, reply in claimed:
        path = base / "claimed" / f"{ident:032x}.json"
        path.write_text(json.dumps(_envelope(ident, created)))
        os.utime(path, (mtime, mtime))
        if reply is not None:
            (base / "replies" / f"{ident:032x}.json").write_text(json.dumps(
                {"id": f"{ident:032x}", "at": int(now), "reply": reply, "error": "", "reason": ""}))


def test_drain_hands_out_and_expires_as_main(tmp_path: Path) -> None:
    now = time.time()
    _drain_folder(tmp_path / "theirs", now)
    shutil.copytree(tmp_path / "theirs", tmp_path / "mine", copy_function=shutil.copy2)
    expected = run_baseline(MAIN_DRAIN, str(tmp_path / "theirs"))
    mine = tmp_path / "mine"
    out = [e.id for e in relay.drain(mine, time.time())]
    replies = {p.stem: [json.loads(p.read_text())[k] for k in ("reply", "error", "reason")]
               for p in sorted((mine / "bot_relay" / "replies").glob("*.json"))}
    again = [e.id for e in relay.drain(mine, time.time())]
    claimed = sorted(p.name for p in (mine / "bot_relay" / "claimed").iterdir())
    assert [out, replies, again, claimed] == expected
