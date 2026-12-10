----------------------------- MODULE AppQuitNew -----------------------------
(***************************************************************************)
(* Quit of the desktop app in the NEW design (ARCHITECTURE.md layer 5 with *)
(* hermes_core.proc), same variables and invariants as AppQuitOld.        *)
(*                                                                         *)
(*  - Quit is one value, `phase`, that only moves running -> quitting ->   *)
(*    quit. The active-work confirmation is asked only while running,      *)
(*    before the phase moves; the teardown's final quit never asks again.  *)
(*  - Every spawn site (ensure client, preflight, restart client, PTY,     *)
(*    timed git) goes through one ChildRegistry.spawn, which refuses       *)
(*    unless phase = "running" and records the child before it returns.    *)
(*  - Quit drains the registry (SIGTERM, SIGKILL after a grace, wait for   *)
(*    exit) and the process exits only when it is empty.                  *)
(* The gateway itself is not a child: it holds its own Lease and outlives  *)
(* the app, as in the old design.                                          *)
(***************************************************************************)
EXTENDS Naturals

VARIABLES phase, torn, teardown, prompt, confirmed, work, pending, ens, reg, gw, late

vars == <<phase, torn, teardown, prompt, confirmed, work, pending, ens, reg, gw, late>>

TypeOK ==
    /\ phase \in {"running", "quitting", "quit"}
    /\ torn \in BOOLEAN
    /\ teardown \in {"idle", "waiting", "done"}
    /\ prompt \in BOOLEAN
    /\ confirmed \in BOOLEAN
    /\ work \in 0..1
    /\ pending \in BOOLEAN
    /\ ens \in {"none", "running", "exited"}
    /\ reg \in BOOLEAN
    /\ gw \in {"absent", "ready"}
    /\ late \in BOOLEAN

Init ==
    /\ phase = "running" /\ torn = FALSE /\ teardown = "idle"
    /\ prompt = FALSE /\ confirmed = FALSE /\ work = 0
    /\ pending = FALSE /\ ens = "none" /\ reg = FALSE /\ gw = "absent" /\ late = FALSE

(* The single move out of running: the teardown starts and the registry starts draining. *)
StartQuit ==
    /\ phase' = "quitting" /\ torn' = TRUE /\ teardown' = "waiting"
    /\ pending' = FALSE /\ prompt' = FALSE

(* ensure(profile) is one in-flight promise per ProfileId; its client is spawned through
   ChildRegistry.spawn, which checks phase = "running" and registers the child atomically. *)
DialSpawnsEnsure ==
    /\ phase = "running" /\ ens = "none"
    /\ ens' = "running" /\ reg' = TRUE /\ pending' = TRUE
    /\ late' = (late \/ torn)
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, gw>>

EnsureStartsGateway ==
    /\ ens = "running" /\ gw = "absent"
    /\ gw' = "ready"
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, pending, ens, reg, late>>

(* The client answers and exits; the registry drops it on exit. *)
EnsureAnswers ==
    /\ ens = "running" /\ gw = "ready"
    /\ ens' = "exited" /\ reg' = FALSE /\ pending' = FALSE
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, gw, late>>

RendererReportsWork ==
    /\ phase # "quit"
    /\ work' = 1 - work
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, pending, ens, reg, gw, late>>

(* The quit request is decided only while running. *)
UserQuits ==
    /\ phase = "running" /\ ~prompt
    /\ IF work > 0 /\ ~confirmed
       THEN /\ prompt' = TRUE
            /\ UNCHANGED <<phase, torn, teardown, pending>>
       ELSE StartQuit
    /\ UNCHANGED <<confirmed, work, ens, reg, gw, late>>

UserKeepsRunning ==
    /\ prompt
    /\ prompt' = FALSE
    /\ UNCHANGED <<phase, torn, teardown, confirmed, work, pending, ens, reg, gw, late>>

UserQuitsAnyway ==
    /\ prompt
    /\ confirmed' = TRUE
    /\ StartQuit
    /\ UNCHANGED <<work, ens, reg, gw, late>>

(* ChildRegistry.drain: stop every registered child and wait for its exit. *)
QuitStopsChild ==
    /\ phase = "quitting" /\ reg /\ ens = "running"
    /\ ens' = "exited" /\ reg' = FALSE
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, pending, gw, late>>

(* The drain is over: the process exits without consulting the work guard again. *)
AppExits ==
    /\ phase = "quitting" /\ ~reg
    /\ phase' = "quit" /\ teardown' = "done"
    /\ UNCHANGED <<torn, prompt, confirmed, work, pending, ens, reg, gw, late>>

AppGone ==
    /\ phase = "quit" /\ ens # "running"
    /\ UNCHANGED vars

Next ==
    \/ DialSpawnsEnsure \/ EnsureStartsGateway \/ EnsureAnswers
    \/ RendererReportsWork
    \/ UserQuits \/ UserKeepsRunning \/ UserQuitsAnyway
    \/ QuitStopsChild \/ AppExits
    \/ AppGone

Spec == Init /\ [][Next]_vars

QuitStopsEveryChild == phase = "quit" => ens # "running"

QuitIsOneWay == torn => phase # "running"

NoSpawnAfterQuit == ~late
=============================================================================
