----------------------------- MODULE RepairOld -----------------------------
(***************************************************************************)
(* The cross-restart repair budget of state.db as the baseline keeps it    *)
(* (persistence/sqlite/_state/repair.py). One damaged file the repair      *)
(* strategies cannot heal (b-tree page damage), so its fingerprint never   *)
(* changes and every pass fails. Each process start that finds it runs    *)
(* repair_state_db_schema (:933): read the JSON sidecar ledger            *)
(* <db>.repair-attempts.json; refuse when it records K failures (:961);    *)
(* otherwise back up, copy to a scratch file and run the strategies        *)
(* (:1050-1124); record the outcome afterwards with Path.write_text        *)
(* (:440), which truncates the file before it writes. A ledger that does  *)
(* not parse reads as {} (:379-383), i.e. zero failures.                   *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS
    K,              \* _MAX_PERSISTENT_REPAIR_ATTEMPTS (repair.py:59)
    MaxCrashes,     \* process deaths the environment may inflict
    CrashPoints     \* where a death may land: subset of {"surgery", "ledger"}

VARIABLES
    pc,             \* the current process: "down" | "checking" | "surgery" | "recording" | "refused"
    ledger,         \* sidecar bytes: "absent" | "valid" | "torn"
    count,          \* failed_attempts in a valid ledger
    attempts,       \* surgeries actually run on this damaged file (what the budget bounds)
    crashes

vars == <<pc, ledger, count, attempts, crashes>>

\* _read_repair_ledger: missing or unparsable -> {} -> failed_attempts 0.
Recorded == IF ledger = "valid" THEN count ELSE 0

TypeOK ==
    /\ pc \in {"down", "checking", "surgery", "recording", "refused"}
    /\ ledger \in {"absent", "valid", "torn"}
    /\ count \in 0..K
    /\ attempts \in Nat
    /\ crashes \in 0..MaxCrashes

\* Automatic repair of one damaged file runs at most K times, across restarts and crashes.
RepairAttemptsBounded == attempts <= K

Init ==
    /\ pc = "down"
    /\ ledger = "absent" /\ count = 0
    /\ attempts = 0
    /\ crashes = 0

\* A Hermes process starts (CLI, gateway, desktop backend) and its open finds the file malformed.
ProcessOpensDamagedStore ==
    /\ pc = "down"
    /\ pc' = "checking"
    /\ UNCHANGED <<ledger, count, attempts, crashes>>

\* _persistent_repair_attempts_exhausted: the ledger records K failures on this fingerprint.
LedgerSaysExhausted ==
    /\ pc = "checking"
    /\ Recorded >= K
    /\ pc' = "refused"
    /\ UNCHANGED <<ledger, count, attempts, crashes>>

\* Budget left: backup, scratch copy, strategies start (_repair_state_db_schema_locked).
RepairStarts ==
    /\ pc = "checking"
    /\ Recorded < K
    /\ pc' = "surgery"
    /\ attempts' = attempts + 1
    /\ UNCHANGED <<ledger, count, crashes>>

\* Every strategy fails on the scratch copy; the live file is untouched.
StrategiesFail ==
    /\ pc = "surgery"
    /\ pc' = "recording"
    /\ UNCHANGED <<ledger, count, attempts, crashes>>

\* _record_repair_outcome completes: failed_attempts = recorded + 1 on the same fingerprint.
LedgerWritten ==
    /\ pc = "recording"
    /\ ledger' = "valid"
    /\ count' = IF Recorded < K THEN Recorded + 1 ELSE K
    /\ pc' = "down"
    /\ UNCHANGED <<attempts, crashes>>

\* The process dies mid-surgery (watchdog, OOM in VACUUM, SIGKILL): nothing was recorded.
CrashDuringSurgery ==
    /\ pc = "surgery"
    /\ "surgery" \in CrashPoints
    /\ crashes < MaxCrashes
    /\ crashes' = crashes + 1
    /\ pc' = "down"
    /\ UNCHANGED <<ledger, count, attempts>>

\* The process dies (or the disk fills) after write_text truncated the ledger and
\* before its last byte: the sidecar holds a prefix that does not parse.
CrashMidLedgerWrite ==
    /\ pc = "recording"
    /\ "ledger" \in CrashPoints
    /\ crashes < MaxCrashes
    /\ crashes' = crashes + 1
    /\ ledger' = "torn"
    /\ pc' = "down"
    /\ UNCHANGED <<count, attempts>>

\* The refusal is terminal until a person intervenes.
StaysRefused ==
    /\ pc = "refused"
    /\ UNCHANGED vars

Next ==
    \/ ProcessOpensDamagedStore
    \/ LedgerSaysExhausted
    \/ RepairStarts
    \/ StrategiesFail
    \/ LedgerWritten
    \/ CrashDuringSurgery
    \/ CrashMidLedgerWrite
    \/ StaysRefused

\* TLC explores past the first break; stop one attempt beyond it.
Bound == attempts <= K + 1

Spec == Init /\ [][Next]_vars
=============================================================================
