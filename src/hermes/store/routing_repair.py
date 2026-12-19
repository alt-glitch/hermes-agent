"""Gateway conversations that lost their routing identity (`main`'s `GatewayRouting.orphaned_sessions` and
`adopt_orphan`, #82616).

A damaged write path in `main` left gateway session rows without `session_key` (and chat id, origin): such a row is
invisible to restart recovery, so the chat resumes an older session instead. An orphan is re-stamped from the keyed
session it continues, found by lineage (its parent carries the identity) or by contiguity (exactly one keyed
session of the same source and user fell quiet within the window around the orphan's start), and only when that
predecessor is unambiguous; the predecessor is then retired as superseded so recovery does not pick it again.
"""

import sqlite3
import time
from dataclasses import dataclass

from hermes.store.lineage import freshest

MAX_GAP = 900.0   # seconds between a keyed predecessor falling quiet and an orphan starting

_DONOR_COLUMNS = "d.id, d.session_key"
_PROFILE_FENCE = "AND (? IS NULL OR COALESCE(d.profile_name, ?) = ?)"
_ORPHANS = f"""
    SELECT o.id, o.source, o.user_id, o.started_at, o.parent_session_id, o.profile_name, {freshest("o")},
           (SELECT COUNT(*) FROM messages m WHERE m.session_id = o.id)
    FROM sessions o
    WHERE o.session_key IS NULL
      AND EXISTS (SELECT 1 FROM messages m WHERE m.session_id = o.id)
      AND COALESCE(o.source, '') != 'tool'
      AND json_extract(CASE WHEN json_valid(o.model_config) THEN o.model_config ELSE json_object() END,
                       '$._branched_from') IS NULL
      AND json_extract(CASE WHEN json_valid(o.model_config) THEN o.model_config ELSE json_object() END,
                       '$._delegate_from') IS NULL
    ORDER BY o.started_at ASC"""
_LINEAGE_DONOR = f"""
    SELECT {_DONOR_COLUMNS} FROM sessions d
    WHERE d.id = ? AND d.session_key IS NOT NULL AND COALESCE(d.source, '') = COALESCE(?, '') {_PROFILE_FENCE}"""
_CONTIGUOUS_DONORS = f"""
    SELECT {_DONOR_COLUMNS}, {freshest("d")} AS last_active FROM sessions d
    WHERE d.session_key IS NOT NULL AND d.id != ? AND COALESCE(d.source, '') = COALESCE(?, '')
      AND (COALESCE(d.user_id, '') = '' OR COALESCE(?, '') = '' OR d.user_id = ?)
      AND {freshest("d")} BETWEEN ? AND ? AND {freshest("d")} < ? {_PROFILE_FENCE}
    ORDER BY last_active DESC LIMIT 2"""


@dataclass(frozen=True, slots=True)
class Orphan:
    """A keyless gateway session and, when one is unambiguous, the keyed session it continues."""
    orphan_id: str
    source: str
    message_count: int
    donor_id: str | None
    session_key: str | None
    evidence: str      # "lineage" | "contiguity" | "" (no donor)
    adoptable: bool
    reason: str        # why it is not adoptable


def orphans(conn: sqlite3.Connection, owner: str | None, *, max_gap: float | None = None) -> list[Orphan]:
    """Every orphan of this store, oldest first. *owner* is the profile owning the store ("default" for the root
    home; None outside the profile tree): a donor must belong to the orphan's profile."""
    gap = MAX_GAP if max_gap is None else float(max_gap)
    found: list[Orphan] = []
    for oid, source, user, started, parent, profile, last_active, count in conn.execute(_ORPHANS).fetchall():
        donor, reason = None, ""
        orphan_owner = profile or owner
        if parent:
            evidence = "lineage"
            donor = conn.execute(_LINEAGE_DONOR, (parent, source, owner, owner, orphan_owner)).fetchone()
            if donor is None:
                reason = "parent session carries no gateway identity of this source"
        else:
            evidence = "contiguity"
            begun = started or 0
            candidates = conn.execute(_CONTIGUOUS_DONORS, (oid, source, user, user, begun - gap, begun + gap,
                                                           last_active, owner, owner, orphan_owner)).fetchall()
            if not candidates:
                reason = f"no keyed predecessor fell quiet within {gap:.0f}s of this session's start"
            elif len(candidates) > 1:
                reason = "ambiguous: more than one keyed predecessor matches this window"
            else:
                donor = candidates[0]
        found.append(Orphan(str(oid), str(source or ""), int(count), str(donor[0]) if donor else None,
                            str(donor[1]) if donor else None, evidence if donor else "", donor is not None, reason))
    # Two keyless successors claiming one predecessor: at most one continues that chat.
    claims = [o.donor_id for o in found if o.adoptable]
    contested = {d for d in claims if claims.count(d) > 1}
    return [Orphan(o.orphan_id, o.source, o.message_count, o.donor_id, o.session_key, o.evidence, False,
                   "ambiguous: more than one unkeyed session claims this predecessor")
            if o.donor_id in contested else o for o in found]


def adopt(conn: sqlite3.Connection, orphan_id: str, donor_id: str, owner: str | None) -> bool:
    """Stamp *donor_id*'s routing identity onto *orphan_id* and retire the donor as superseded; False when either
    row changed since it was reported (the orphan got a key, the donor lost its own, sources or profiles differ)."""
    if not orphan_id or not donor_id or orphan_id == donor_id:
        return False
    donor = conn.execute("SELECT session_key, chat_id, chat_type, thread_id, user_id, origin_json, display_name, "
                         "source, profile_name FROM sessions WHERE id = ?", (donor_id,)).fetchone()
    orphan = conn.execute("SELECT session_key, source, profile_name FROM sessions WHERE id = ?",
                          (orphan_id,)).fetchone()
    if donor is None or orphan is None or not donor[0] or orphan[0] or (donor[7] or "") != (orphan[1] or ""):
        return False
    if owner is not None and (donor[8] or owner) != (orphan[2] or owner):
        return False
    conn.execute("UPDATE sessions SET session_key = ?, chat_id = COALESCE(chat_id, ?),"
                 " chat_type = COALESCE(chat_type, ?), thread_id = COALESCE(thread_id, ?),"
                 " user_id = COALESCE(user_id, ?),"
                 " origin_json = COALESCE(origin_json, ?), display_name = COALESCE(display_name, ?),"
                 " parent_session_id = COALESCE(parent_session_id, ?) WHERE id = ? AND session_key IS NULL",
                 (*donor[:7], donor_id, orphan_id))
    # A reason recovery does not treat as resumable, or the orphan could lose the chat again.
    conn.execute("UPDATE sessions SET ended_at = COALESCE(ended_at, ?), end_reason = 'superseded_by_repair' "
                 "WHERE id = ?", (time.time(), donor_id))
    return True
