----------------------------- MODULE GenerationGcNew -----------------------------
(***************************************************************************)
(* Every generation family under one collector and one reference rule.     *)
(*                                                                         *)
(* App dependency venvs, side environments and code trees are all          *)
(* `Generation`s of a family root: <root>/<generation id> plus one          *)
(* selection record (atomic_write). A generation is in use exactly when    *)
(* the selection names it or someone holds a kernel lease on it: a booting *)
(* process leases the generation it will run from (shared flock, read ->   *)
(* lease -> re-read until stable, as the old venv path does), and the      *)
(* builder holds the family's install lock while it builds. `pm gc` walks  *)
(* every registered family root under that lock and removes each           *)
(* generation that is unselected, unleased and past the grace. No family   *)
(* is special-cased, so a new kind of generation cannot be forgotten.      *)
(* Same environment as GenerationGcOld; Kind no longer changes behaviour.  *)
(***************************************************************************)
EXTENDS Naturals

CONSTANT Kind   \* "venv" | "side": both are families of the one collector

VARIABLES exists, ptr, graced, upc, lock, rpc, seen, rlease, stale

vars == <<exists, ptr, graced, upc, lock, rpc, seen, rlease, stale>>

Gens == {"g1", "g2"}

TypeOK ==
    /\ exists \in [Gens -> BOOLEAN]
    /\ ptr \in Gens
    /\ graced \in [Gens -> BOOLEAN]
    /\ upc \in {"idle", "building", "done", "dead"}
    /\ lock \in {"none", "installer"}
    /\ rpc \in {"idle", "read", "leased", "running", "exited"}
    /\ seen \in Gens
    /\ rlease \in Gens \cup {"none"}
    /\ stale \subseteq Gens

Init ==
    /\ exists = [g \in Gens |-> g = "g1"] /\ ptr = "g1"
    /\ graced = [g \in Gens |-> FALSE]
    /\ upc = "idle" /\ lock = "none"
    /\ rpc = "idle" /\ seen = "g1" /\ rlease = "none" /\ stale = {}

InUse(g) == g = ptr \/ g = rlease \/ (g = "g2" /\ upc = "building")

InstallerStartsBuild ==
    /\ upc = "idle" /\ lock = "none"
    /\ upc' = "building" /\ lock' = "installer"
    /\ exists' = [exists EXCEPT !["g2"] = TRUE]
    /\ UNCHANGED <<ptr, graced, rpc, seen, rlease, stale>>

InstallerSelects ==
    /\ upc = "building"
    /\ ptr' = "g2" /\ upc' = "done" /\ lock' = "none"
    /\ UNCHANGED <<exists, graced, rpc, seen, rlease, stale>>

InstallerIsKilled ==
    /\ upc = "building"
    /\ upc' = "dead" /\ lock' = "none"
    /\ UNCHANGED <<exists, ptr, graced, rpc, seen, rlease, stale>>

GraceElapses(g) ==
    /\ exists[g] /\ ~graced[g]
    /\ graced' = [graced EXCEPT ![g] = TRUE]
    /\ UNCHANGED <<exists, ptr, upc, lock, rpc, seen, rlease, stale>>

(* Generation.lease(): read and lease in one hold of the family lock. *)
ProcessBootsLocked ==
    /\ rpc \in {"idle", "exited"} /\ lock = "none"
    /\ rpc' = "running" /\ seen' = ptr /\ rlease' = ptr
    /\ UNCHANGED <<exists, ptr, graced, upc, lock, stale>>

(* The lock is busy (a build runs): read the selection without it ... *)
ProcessReadsUnlocked ==
    /\ rpc \in {"idle", "exited"} /\ lock # "none"
    /\ rpc' = "read" /\ seen' = ptr
    /\ UNCHANGED <<exists, ptr, graced, upc, lock, rlease, stale>>

(* ... lease what it read (no lease if the generation is already gone) ... *)
ProcessLeases ==
    /\ rpc = "read"
    /\ rpc' = "leased" /\ rlease' = IF exists[seen] THEN seen ELSE "none"
    /\ UNCHANGED <<exists, ptr, graced, upc, lock, seen, stale>>

(* ... and run only once the selection still names what it leased. *)
ProcessRereads ==
    /\ rpc = "leased"
    /\ IF ptr = seen /\ rlease = seen
       THEN rpc' = "running" /\ UNCHANGED <<seen, rlease>>
       ELSE rpc' = "read" /\ seen' = ptr /\ rlease' = "none"
    /\ UNCHANGED <<exists, ptr, graced, upc, lock, stale>>

ProcessExits ==
    /\ rpc = "running"
    /\ rpc' = "exited" /\ rlease' = "none"
    /\ UNCHANGED <<exists, ptr, graced, upc, lock, seen, stale>>

(* `pm gc` under the family lock: one rule for every family. *)
GcRuns ==
    /\ lock = "none"
    /\ LET removable(g) == exists[g] /\ g # ptr /\ g # rlease /\ graced[g]
           after == [g \in Gens |-> exists[g] /\ ~removable(g)]
       IN /\ exists' = after
          /\ stale' = {g \in Gens: after[g] /\ ~InUse(g) /\ graced[g]}
    /\ UNCHANGED <<ptr, graced, upc, lock, rpc, seen, rlease>>

Next ==
    \/ InstallerStartsBuild \/ InstallerSelects \/ InstallerIsKilled
    \/ \E g \in Gens: GraceElapses(g)
    \/ ProcessBootsLocked \/ ProcessReadsUnlocked \/ ProcessLeases \/ ProcessRereads
    \/ ProcessExits \/ GcRuns

Spec == Init /\ [][Next]_vars

GcKeepsInUse ==
    /\ exists[ptr]
    /\ rpc = "running" => exists[seen]
    /\ upc = "building" => exists["g2"]

GcReclaimsUnused == stale = {}

==================================================================================
