# room_authority: a group chat's replica never goes back, and one gateway hosts each epoch

`RoomAuthority.tla` models a group chat's authority across gateways as `main` built it (e730deedd1, "Group Chats
survive the authority gateway dying": log replication and fenced takeover) and as the rewrite keeps it
(`src/hermes/store/room_replicas.py`; wire `groups.page`, `groups.replicate`, `groups.replicaState`,
`groups.promote`, `groups.demote`). A host commits events; any page of its log may reach a replica now, late or
again; a replica the user confirms a takeover on is promoted at epoch + 1 (`authority.claimed`); a returning host
shown a newer epoch is demoted (`authority.lost`) and adopts that lineage.

Invariants: `EpochMonotone` (a replica that stored epoch e never goes back to an older lineage),
`SnapshotNeverRewinds` (its roster snapshot is the newest seen at its epoch), `NoTwoHostsAtOneEpoch` (given one
confirmed takeover at a time), `DemotedHostsDoNotCommit`.

| Config | Design | Verdict |
|---|---|---|
| `RoomAuthority.cfg` | `main` and the rewrite: an older-epoch page is refused, a late page keeps the stored snapshot | pass |
| `RoomAuthorityOld_EpochRegression.cfg` | ingest without the epoch-regression refusal: a stale host's late page re-points a replica that saw the takeover | fail |
| `RoomAuthorityOld_RewoundSnapshot.cfg` | `main` before 5802a9b454: a retried page rewinds the replica's roster snapshot | fail |
| `RoomAuthorityGap_TwoPromoters.cfg` | `main` and the rewrite when the user confirms a takeover on two replicas of the same lineage | fail |

`NoTwoHostsAtOneEpoch` is not a property of the protocol: epoch fencing alone cannot stop two replicas of one
lineage from each claiming epoch + 1 (the Gap config's trace). `main` and the rewrite rely on the user, whose
`groups.promote` needs `confirm` and names the host they know is gone; the pass holds only for one promoter.
A returning host is then demoted by either claimant, and the two claimants see each other's equal epoch as
`replica_epoch_regression`, never as a silent merge (the differential's `already_authority`/`room_conflict` rows).

The same rules on the real code: `tests/differential/test_room_replicas_vs_main.py` (seeded page sequences with
late, retried, gapped and older-epoch pages, promotions and demotions: the rewrite's answers and rows equal `main`'s),
and `tests/e2e/test_room_member_grants_gateway.py` (two real gateways: copy, promote, demote).
