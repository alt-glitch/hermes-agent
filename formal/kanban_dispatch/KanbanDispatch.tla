--------------------------- MODULE KanbanDispatch ---------------------------
(***************************************************************************)
(* One kanban board shared by two dispatchers and three agents, with a      *)
(* clock. A dispatcher claims a ready task for an agent: the claim opens a   *)
(* run (a lease: holder, fencing token, expiry). The holder heartbeats,      *)
(* completes or blocks with its token; a silent holder's claim expires and   *)
(* the next sweep ends the run and lands the task again. People link and     *)
(* unlink tasks. A parent finishing promotes its children.                   *)
(*                                                                           *)
(* The flags select a design: the NEW one (hermes.store kanban_writes) has   *)
(* Atomic = TRUE (the claim is one CAS), CheckExpiry = TRUE (a write with an *)
(* expired claim is refused), CheckCycle = TRUE, Eager = TRUE (promotion in  *)
(* the same transaction as the write that finished the parent). `main` has   *)
(* Atomic, CheckCycle, but not CheckExpiry (heartbeat_claim checks only the  *)
(* lock, complete_task only current_run_id) and not Eager (complete_task's   *)
(* and unlink_tasks' recompute_ready runs in a transaction of its own).      *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS Tasks, Agents, Dispatchers, TTL, MaxTime, MaxClaims,
          Atomic, CheckExpiry, CheckCycle, Eager

VARIABLES
    status,     \* [Tasks -> {"todo","ready","running","blocked","done"}]
    parents,    \* [Tasks -> SUBSET Tasks]: task_links, child -> its parents
    runs,       \* [Tasks -> set of open runs [agent, token, expires]]
    holds,      \* [Agents -> set of <<task, token>>] what each agent believes it holds
    seen,       \* [Dispatchers -> Tasks \cup {"none"}]: a non-atomic claim's read
    now, claims,
    completions,  \* [Tasks -> Nat]: completions the board accepted
    late          \* ghost: a write carrying an expired claim was accepted

vars == <<status, parents, runs, holds, seen, now, claims, completions, late>>

RECURSIVE Above(_, _)
Above(t, n) == IF n = 0 THEN {} ELSE parents[t] \cup UNION {Above(p, n - 1) : p \in parents[t]}
Ancestors(t) == Above(t, Cardinality(Tasks))
Children(t) == {c \in Tasks : t \in parents[c]}
ParentsDone(t) == \A p \in parents[t] : status[p] = "done"
Landing(t) == IF ParentsDone(t) THEN "ready" ELSE "todo"

\* Every task waiting on parents lands where its parents say (Eager), else unchanged.
Settle(st) == [t \in Tasks |-> IF st[t] \in {"todo", "ready"}
                                 THEN IF \A p \in parents[t] : st[p] = "done" THEN "ready" ELSE "todo"
                                 ELSE st[t]]
AfterWrite(st) == IF Eager THEN Settle(st) ELSE st

Run(a, k, e) == [agent |-> a, token |-> k, expires |-> e]
Valid(t, k) == \E r \in runs[t] : r.token = k /\ (~CheckExpiry \/ now < r.expires)
Expired(t, k) == \E r \in runs[t] : r.token = k /\ now >= r.expires

TypeOK ==
    /\ status \in [Tasks -> {"todo", "ready", "running", "blocked", "done"}]
    /\ parents \in [Tasks -> SUBSET Tasks]
    /\ now \in 0..MaxTime /\ claims \in 0..MaxClaims
    /\ late \in BOOLEAN

Init ==
    /\ status \in [Tasks -> {"todo", "ready"}] /\ \A t \in Tasks : status[t] = "ready"
    /\ parents = [t \in Tasks |-> {}]
    /\ runs = [t \in Tasks |-> {}]
    /\ holds = [a \in Agents |-> {}]
    /\ seen = [d \in Dispatchers |-> "none"]
    /\ now = 0 /\ claims = 0
    /\ completions = [t \in Tasks |-> 0]
    /\ late = FALSE

Grant(t, a) ==
    /\ claims < MaxClaims
    /\ status' = [status EXCEPT ![t] = "running"]
    /\ runs' = [runs EXCEPT ![t] = @ \cup {Run(a, claims + 1, now + TTL)}]
    /\ holds' = [holds EXCEPT ![a] = @ \cup {<<t, claims + 1>>}]
    /\ claims' = claims + 1

\* The claim CAS: ready (with every parent done) -> running, opening one run.
Claim(d, t, a) ==
    /\ Atomic
    /\ status[t] = "ready" /\ ParentsDone(t)
    /\ Grant(t, a)
    /\ UNCHANGED <<parents, seen, now, completions, late>>

\* A non-atomic claim: read the task as ready, write later without re-checking.
ClaimRead(d, t) ==
    /\ ~Atomic /\ seen[d] = "none" /\ status[t] = "ready"
    /\ seen' = [seen EXCEPT ![d] = t]
    /\ UNCHANGED <<status, parents, runs, holds, now, claims, completions, late>>
ClaimWrite(d, a) ==
    /\ ~Atomic /\ seen[d] /= "none"
    /\ Grant(seen[d], a)
    /\ seen' = [seen EXCEPT ![d] = "none"]
    /\ UNCHANGED <<parents, now, completions, late>>

Heartbeat(a, t, k) ==
    /\ <<t, k>> \in holds[a] /\ Valid(t, k)
    /\ late' = (late \/ Expired(t, k))
    /\ runs' = [runs EXCEPT ![t] = {IF r.token = k THEN Run(r.agent, k, now + TTL) ELSE r : r \in @}]
    /\ UNCHANGED <<status, parents, holds, seen, now, claims, completions>>

\* The dispatcher sees the holder alive on its host and extends before expiry (main #23025).
Extend(d, t) ==
    /\ \E r \in runs[t] : now < r.expires /\ now + TTL > r.expires
    /\ runs' = [runs EXCEPT ![t] = {Run(r.agent, r.token, now + TTL) : r \in @}]
    /\ UNCHANGED <<status, parents, holds, seen, now, claims, completions, late>>

Finish(a, t, k, to) ==
    /\ <<t, k>> \in holds[a] /\ Valid(t, k) /\ status[t] = "running"
    /\ late' = (late \/ Expired(t, k))
    /\ runs' = [runs EXCEPT ![t] = {r \in @ : r.token /= k}]
    /\ holds' = [holds EXCEPT ![a] = @ \ {<<t, k>>}]
    /\ status' = AfterWrite([status EXCEPT ![t] = to])
    /\ completions' = [completions EXCEPT ![t] = @ + IF to = "done" THEN 1 ELSE 0]
    /\ UNCHANGED <<parents, seen, now, claims>>

Complete(a, t, k) == Finish(a, t, k, "done")
Block(a, t, k) == Finish(a, t, k, "blocked")

\* The holder dies or goes silent: it stops writing; its run stays open until it expires.
Crash(a) ==
    /\ holds[a] /= {}
    /\ holds' = [holds EXCEPT ![a] = {}]
    /\ UNCHANGED <<status, parents, runs, seen, now, claims, completions, late>>

\* The sweep: an expired run ends; the task lands again. The old holder keeps its belief.
Expire(d, t) ==
    /\ status[t] = "running"
    /\ \E r \in runs[t] : r.expires <= now
    /\ runs' = [runs EXCEPT ![t] = {r \in @ : r.expires > now}]
    /\ status' = AfterWrite([status EXCEPT ![t] = IF runs'[t] = {} THEN Landing(t) ELSE "running"])
    /\ UNCHANGED <<parents, holds, seen, now, claims, completions, late>>

Unblock(t) ==
    /\ status[t] = "blocked"
    /\ status' = AfterWrite([status EXCEPT ![t] = Landing(t)])
    /\ UNCHANGED <<parents, runs, holds, seen, now, claims, completions, late>>

Link(p, c) ==
    /\ p /= c /\ p \notin parents[c] /\ status[c] /= "running"
    /\ (~CheckCycle \/ c \notin Ancestors(p))
    /\ parents' = [parents EXCEPT ![c] = @ \cup {p}]
    /\ status' = IF status[c] = "ready" /\ status[p] /= "done"
                 THEN [status EXCEPT ![c] = "todo"] ELSE status
    /\ UNCHANGED <<runs, holds, seen, now, claims, completions, late>>

Unlink(p, c) ==
    /\ p \in parents[c]
    /\ parents' = [parents EXCEPT ![c] = @ \ {p}]
    /\ status' = IF Eager THEN [t \in Tasks |-> IF t = c /\ status[c] = "todo"
                                                     /\ \A q \in parents'[c] : status[q] = "done"
                                                  THEN "ready" ELSE status[t]]
                 ELSE status
    /\ UNCHANGED <<runs, holds, seen, now, claims, completions, late>>

\* `main`'s separate recompute_ready transaction (and `kanban list`'s).
Recompute ==
    /\ ~Eager
    /\ status' = Settle(status) /\ status' /= status
    /\ UNCHANGED <<parents, runs, holds, seen, now, claims, completions, late>>

Tick ==
    /\ now < MaxTime /\ now' = now + 1
    /\ UNCHANGED <<status, parents, runs, holds, seen, claims, completions, late>>

Next ==
    \/ \E d \in Dispatchers, t \in Tasks, a \in Agents : Claim(d, t, a)
    \/ \E d \in Dispatchers, t \in Tasks : ClaimRead(d, t) \/ Expire(d, t) \/ Extend(d, t)
    \/ \E d \in Dispatchers, a \in Agents : ClaimWrite(d, a)
    \/ \E a \in Agents, t \in Tasks, k \in 1..MaxClaims :
          Heartbeat(a, t, k) \/ Complete(a, t, k) \/ Block(a, t, k)
    \/ \E a \in Agents : Crash(a)
    \/ \E t \in Tasks : Unblock(t)
    \/ \E p, c \in Tasks : Link(p, c) \/ Unlink(p, c)
    \/ Recompute
    \/ Tick

Spec == Init /\ [][Next]_vars

(* --- invariants --- *)
OneOpenRunPerTask == \A t \in Tasks : Cardinality(runs[t]) <= 1 /\ (status[t] = "running" <=> runs[t] /= {})
NeverRunTwice == \A t \in Tasks : completions[t] <= 1
ExpiredClaimNeverHonoured == ~late
NoCycle == \A t \in Tasks : t \notin Ancestors(t)
ReadyOnlyWhenParentsDone == \A t \in Tasks : status[t] = "ready" => ParentsDone(t)
\* A parent finishing promotes exactly the children whose parents are now all done, at once.
PromotionExact == \A t \in Tasks : status[t] \in {"todo", "ready"} => (status[t] = "ready" <=> ParentsDone(t))
=============================================================================
