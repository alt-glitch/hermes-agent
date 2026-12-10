----------------------------- MODULE GenerationGcOld -----------------------------
(***************************************************************************)
(* Python environment generations and their collection as the ORIGINAL    *)
(* code behaves (baseline 770108ef16). Two generations: g1 is selected,   *)
(* an installer builds g2 and selects it (or is killed mid-build).         *)
(*                                                                         *)
(* Kind = "venv": the app's dependency generations,                        *)
(*   installs/<key>/environments/<uuid>. The selection is facts.json       *)
(*   packages.venv (pm/install.py sync_venv); builds and collection run    *)
(*   under installs/<key>/locks/install.lock (runtime_lock); a process     *)
(*   leases its generation at boot (pm/environments.py:                    *)
(*   activate_dependencies), with the lock or, when the 10 s wait expires, *)
(*   by read -> lease -> re-read until stable; hermes_cli/runtime_state.py:*)
(*   collect_generations removes unselected, unleased generations older    *)
(*   than 24 h.                                                            *)
(* Kind = "side": side environments (`hermes pm environment <name>`, the  *)
(*   test environment), <root>/gen-<uuid> selected by active.json          *)
(*   (pm/operations.py:_ensure_generation). No collector visits them:      *)
(*   pm gc (pm/cli.py:cmd_gc) sweeps the store, venv and PM runtime        *)
(*   generations only.                                                     *)
(***************************************************************************)
EXTENDS Naturals

CONSTANT Kind   \* "venv" | "side"

VARIABLES
    exists,    \* [Gens -> BOOLEAN]: the generation's directory is on disk
    ptr,       \* the selected generation (facts.json / active.json)
    graced,    \* [Gens -> BOOLEAN]: older than collect_generations' 24 h min age
    upc,       \* installer: "idle" | "building" | "done" | "dead"
    lock,      \* install lock holder: "none" | "installer"
    rpc,       \* booting process: "idle" | "read" | "leased" | "running" | "exited"
    seen,      \* the selection it read (unlocked path)
    rlease,    \* the generation its kernel lease pins, or "none"
    stale      \* generations the last gc pass left although nothing used them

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

(* Venv.apply / _ensure_generation: mkdir the new generation (with         *)
(* .lease-managed) and build into it, holding the install lock.            *)
InstallerStartsBuild ==
    /\ upc = "idle" /\ lock = "none"
    /\ upc' = "building" /\ lock' = "installer"
    /\ exists' = [exists EXCEPT !["g2"] = TRUE]
    /\ UNCHANGED <<ptr, graced, rpc, seen, rlease, stale>>

(* os.sync(), then the selection record is written atomically (COMMIT). *)
InstallerSelects ==
    /\ upc = "building"
    /\ ptr' = "g2" /\ upc' = "done" /\ lock' = "none"
    /\ UNCHANGED <<exists, graced, rpc, seen, rlease, stale>>

(* SIGKILL mid-build: the kernel drops the lock; the partial tree stays. *)
InstallerIsKilled ==
    /\ upc = "building"
    /\ upc' = "dead" /\ lock' = "none"
    /\ UNCHANGED <<exists, ptr, graced, rpc, seen, rlease, stale>>

(* A day passes for generation g (its .lease-managed mtime ages). *)
GraceElapses(g) ==
    /\ exists[g] /\ ~graced[g]
    /\ graced' = [graced EXCEPT ![g] = TRUE]
    /\ UNCHANGED <<exists, ptr, upc, lock, rpc, seen, rlease, stale>>

(* activate_dependencies with runtime_lock held: read and lease in one hold. *)
ProcessBootsLocked ==
    /\ rpc \in {"idle", "exited"} /\ lock = "none"
    /\ rpc' = "running" /\ seen' = ptr
    /\ rlease' = IF Kind = "venv" THEN ptr ELSE "none"   \* side environments are never leased
    /\ UNCHANGED <<exists, ptr, graced, upc, lock, stale>>

(* The 10 s wait expired: committed_venv() read without the lock. *)
ProcessReadsUnlocked ==
    /\ rpc \in {"idle", "exited"} /\ lock # "none" /\ Kind = "venv"
    /\ rpc' = "read" /\ seen' = ptr
    /\ UNCHANGED <<exists, ptr, graced, upc, lock, rlease, stale>>

(* lease_generation(seen): no .lease-managed (tree gone) -> no lease. *)
ProcessLeases ==
    /\ rpc = "read"
    /\ rpc' = "leased" /\ rlease' = IF exists[seen] THEN seen ELSE "none"
    /\ UNCHANGED <<exists, ptr, graced, upc, lock, seen, stale>>

(* while committed_venv() != environment: release, lease the new one. *)
ProcessRereads ==
    /\ rpc = "leased"
    /\ IF ptr = seen
       THEN rpc' = "running" /\ UNCHANGED <<seen, rlease>>
       ELSE rpc' = "read" /\ seen' = ptr /\ rlease' = "none"
    /\ UNCHANGED <<exists, ptr, graced, upc, lock, stale>>

(* Exit (or os._exit): the kernel drops the lease. *)
ProcessExits ==
    /\ rpc = "running"
    /\ rpc' = "exited" /\ rlease' = "none"
    /\ UNCHANGED <<exists, ptr, graced, upc, lock, seen, stale>>

(* `hermes pm gc` / boot maintenance, under the install lock (skipped when *)
(* held). venv: collect_generations; side: nothing visits the root.        *)
GcRuns ==
    /\ lock = "none"
    /\ LET removable(g) == Kind = "venv" /\ exists[g] /\ g # ptr /\ g # rlease /\ graced[g]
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

(* GC never removes the selected generation, the one a running process     *)
(* runs from, or the one being built.                                      *)
GcKeepsInUse ==
    /\ exists[ptr]
    /\ rpc = "running" => exists[seen]
    /\ upc = "building" => exists["g2"]

(* A gc pass leaves nothing behind that nothing uses (past the grace). *)
GcReclaimsUnused == stale = {}

==================================================================================
