----------------------------- MODULE RepairNew -----------------------------
(***************************************************************************)
(* The repair budget under the new rule: an attempt is claimed durably     *)
(* BEFORE the surgery it pays for, and the claim is written so it cannot   *)
(* tear: hermes_core.fs.atomic_write (temp + fsync + rename), or one row   *)
(* in a small SQLite ops table committed in its own transaction. A ledger  *)
(* that cannot be read counts as exhausted (fail closed). Same damaged     *)
(* file, same crash points and the same invariant as RepairOld.            *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS K, MaxCrashes, CrashPoints

VARIABLES pc, ledger, count, attempts, crashes

vars == <<pc, ledger, count, attempts, crashes>>

\* Unreadable is not "never tried": it reads as exhausted.
Recorded == CASE ledger = "valid"  -> count
              [] ledger = "absent" -> 0
              [] ledger = "torn"   -> K

TypeOK ==
    /\ pc \in {"down", "checking", "claimed", "surgery", "refused"}
    /\ ledger \in {"absent", "valid", "torn"}
    /\ count \in 0..K
    /\ attempts \in Nat
    /\ crashes \in 0..MaxCrashes

RepairAttemptsBounded == attempts <= K

Init ==
    /\ pc = "down"
    /\ ledger = "absent" /\ count = 0
    /\ attempts = 0
    /\ crashes = 0

ProcessOpensDamagedStore ==
    /\ pc = "down"
    /\ pc' = "checking"
    /\ UNCHANGED <<ledger, count, attempts, crashes>>

LedgerSaysExhausted ==
    /\ pc = "checking"
    /\ Recorded >= K
    /\ pc' = "refused"
    /\ UNCHANGED <<ledger, count, attempts, crashes>>

\* atomic_write of failed_attempts = recorded + 1, before any backup or scratch copy.
AttemptClaimed ==
    /\ pc = "checking"
    /\ Recorded < K
    /\ ledger' = "valid"
    /\ count' = Recorded + 1
    /\ pc' = "claimed"
    /\ UNCHANGED <<attempts, crashes>>

RepairStarts ==
    /\ pc = "claimed"
    /\ pc' = "surgery"
    /\ attempts' = attempts + 1
    /\ UNCHANGED <<ledger, count, crashes>>

\* The claim already paid for this pass; a failure records nothing more.
StrategiesFail ==
    /\ pc = "surgery"
    /\ pc' = "down"
    /\ UNCHANGED <<ledger, count, attempts, crashes>>

CrashDuringSurgery ==
    /\ pc = "surgery"
    /\ "surgery" \in CrashPoints
    /\ crashes < MaxCrashes
    /\ crashes' = crashes + 1
    /\ pc' = "down"
    /\ UNCHANGED <<ledger, count, attempts>>

\* Death during the claim's atomic_write: the rename never ran, the old ledger stands,
\* and no surgery started.
CrashMidLedgerWrite ==
    /\ pc = "checking"
    /\ Recorded < K
    /\ "ledger" \in CrashPoints
    /\ crashes < MaxCrashes
    /\ crashes' = crashes + 1
    /\ pc' = "down"
    /\ UNCHANGED <<ledger, count, attempts>>

StaysRefused ==
    /\ pc = "refused"
    /\ UNCHANGED vars

Next ==
    \/ ProcessOpensDamagedStore
    \/ LedgerSaysExhausted
    \/ AttemptClaimed
    \/ RepairStarts
    \/ StrategiesFail
    \/ CrashDuringSurgery
    \/ CrashMidLedgerWrite
    \/ StaysRefused

Bound == attempts <= K + 1

Spec == Init /\ [][Next]_vars
=============================================================================
