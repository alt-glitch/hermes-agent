----------------------------- MODULE AppQuitNew -----------------------------
(***************************************************************************)
(* Quit of the desktop app in the NEW design (ARCHITECTURE.md layer 5 with *)
(* hermes.core.proc); same variables and invariants as AppQuitOld.        *)
(*                                                                         *)
(*  - Quit is one value, `phase`, that only moves running -> quitting ->   *)
(*    quit. The active-work confirmation is asked only while running,      *)
(*    before the phase moves; the end of the teardown never asks again.    *)
(*  - Every spawn site (ensure client, preflight, restart client, SSH,     *)
(*    PTY, timed git) goes through one ChildRegistry.spawn, which refuses  *)
(*    unless phase = "running" and records the child before it returns.    *)
(*  - Quit drains the registry (SIGTERM, SIGKILL after a grace, wait for   *)
(*    exit) and the process exits only when it is empty.                  *)
(* The gateway is not a child: it holds its own Lease on its profile and   *)
(* outlives the app, as in the old design.                                 *)
(***************************************************************************)
EXTENDS Naturals

VARIABLES phase, torn, teardown, prompt, confirmed, work, ssh, ens, reg, gw, late

vars == <<phase, torn, teardown, prompt, confirmed, work, ssh, ens, reg, gw, late>>

TypeOK ==
    /\ phase \in {"running", "quitting", "quit"}
    /\ torn \in BOOLEAN
    /\ teardown \in {"idle", "waiting", "done"}
    /\ prompt \in BOOLEAN
    /\ confirmed \in BOOLEAN
    /\ work \in 0..1
    /\ ssh \in {"none", "up", "closed"}
    /\ ens \in {"none", "running", "exited"}
    /\ reg \in BOOLEAN
    /\ gw \in {"absent", "ready"}
    /\ late \in BOOLEAN

Init ==
    /\ phase = "running" /\ torn = FALSE /\ teardown = "idle"
    /\ prompt = FALSE /\ confirmed = FALSE /\ work = 0
    /\ ssh = "none" /\ ens = "none" /\ reg = FALSE /\ gw = "absent" /\ late = FALSE

(* The single move out of running: the teardown starts and the registry starts draining. *)
StartQuit ==
    /\ phase' = "quitting" /\ torn' = TRUE /\ teardown' = "waiting" /\ prompt' = FALSE

(* ensure(profile) is one in-flight promise per ProfileId; its client is spawned through
   ChildRegistry.spawn, which checks phase = "running" and registers the child atomically. *)
DialSpawnsEnsure ==
    /\ phase = "running" /\ ens = "none"
    /\ ens' = "running" /\ reg' = TRUE
    /\ late' = (late \/ torn)
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, ssh, gw>>

(* The SSH backend's processes are registry children too. *)
SshConnects ==
    /\ phase = "running" /\ ssh = "none"
    /\ ssh' = "up"
    /\ late' = (late \/ torn)
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, ens, reg, gw>>

EnsureStartsGateway ==
    /\ ens = "running" /\ gw = "absent"
    /\ gw' = "ready"
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, ssh, ens, reg, late>>

(* The client answers and exits; the registry drops it on exit. *)
EnsureAnswers ==
    /\ ens = "running" /\ gw = "ready"
    /\ ens' = "exited" /\ reg' = FALSE
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, ssh, gw, late>>

RendererReportsWork ==
    /\ phase # "quit"
    /\ work' = 1 - work
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, ssh, ens, reg, gw, late>>

(* The quit request is decided only while running. *)
UserQuits ==
    /\ phase = "running" /\ ~prompt
    /\ IF work > 0 /\ ~confirmed
       THEN prompt' = TRUE /\ UNCHANGED <<phase, torn, teardown>>
       ELSE StartQuit
    /\ UNCHANGED <<confirmed, work, ssh, ens, reg, gw, late>>

UserKeepsRunning ==
    /\ prompt
    /\ prompt' = FALSE
    /\ UNCHANGED <<phase, torn, teardown, confirmed, work, ssh, ens, reg, gw, late>>

UserQuitsAnyway ==
    /\ prompt
    /\ confirmed' = TRUE
    /\ StartQuit
    /\ UNCHANGED <<work, ssh, ens, reg, gw, late>>

(* ChildRegistry.drain stops the ensure client and waits for its exit. *)
QuitStopsEnsure ==
    /\ phase = "quitting" /\ reg /\ ens = "running"
    /\ ens' = "exited" /\ reg' = FALSE
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, ssh, gw, late>>

(* ChildRegistry.drain closes the SSH backend (remote kill, then the ControlMaster). *)
QuitClosesSsh ==
    /\ phase = "quitting" /\ ssh = "up"
    /\ ssh' = "closed"
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, ens, reg, gw, late>>

(* The registry is empty: the process exits without consulting the work guard again. *)
AppExits ==
    /\ phase = "quitting" /\ ~reg /\ ssh # "up"
    /\ phase' = "quit" /\ teardown' = "done"
    /\ UNCHANGED <<torn, prompt, confirmed, work, ssh, ens, reg, gw, late>>

AppGone ==
    /\ phase = "quit" /\ ens # "running"
    /\ UNCHANGED vars

Next ==
    \/ DialSpawnsEnsure \/ SshConnects \/ EnsureStartsGateway \/ EnsureAnswers
    \/ RendererReportsWork
    \/ UserQuits \/ UserKeepsRunning \/ UserQuitsAnyway
    \/ QuitStopsEnsure \/ QuitClosesSsh \/ AppExits
    \/ AppGone

Spec == Init /\ [][Next]_vars

QuitStopsEveryChild == phase = "quit" => (ens # "running" /\ ssh # "up")

QuitIsOneWay == torn => phase # "running"

NoSpawnAfterQuit == ~late
=============================================================================
