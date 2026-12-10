----------------------------- MODULE AppQuitOld -----------------------------
(***************************************************************************)
(* Quit of the Electron desktop app as the ORIGINAL main process does it   *)
(* (baseline 770108ef16, apps/desktop/electron/).                          *)
(*                                                                         *)
(* One profile, one backend dial, one quit. A dial runs `hermes gateway    *)
(* ensure` as a child (local-gateway.ts:runGatewayEnsure, a raw spawn that *)
(* never enters localBackendLifecycle.children). The client starts the     *)
(* detached gateway (which outlives the app on purpose) and answers.       *)
(*                                                                         *)
(* Quit is the before-quit handler (main.ts:17340): heldQuitForActiveWork  *)
(* asks first when a renderer reports a live turn; otherwise the handler   *)
(* sets appQuitting/quitInProgress and hands backendShutdown to the        *)
(* quitTeardown coordinator, which holds the quit only while a connection  *)
(* is pending, then calls app.quit() again (quit-teardown.ts:91). That     *)
(* re-entry runs heldQuitForActiveWork again, and a held re-entry resets   *)
(* the quit flags (main.ts:17343-17349) although the teardown already ran. *)
(***************************************************************************)
EXTENDS Naturals

VARIABLES
    phase,     \* "running" | "quitting" | "quit": appQuitting/quitInProgress, then the process exit
    torn,      \* backendShutdown.run() has begun: lifecycle signal aborted, caches dropped, SSH sealed
    teardown,  \* quitTeardown coordinator: "idle" | "waiting" (begin() held the quit) | "done"
    prompt,    \* the "still working" quit confirmation is on screen (quitPromptOpen)
    confirmed, \* quitConfirmedWithActiveWork
    work,      \* merged active-work report (activeWorkByWebContents + lastActiveWorkSeen): 0 or 1
    pending,   \* backendConnectionState holds a pending connection promise (a dial awaits ensure)
    ens,       \* the `hermes gateway ensure` client process: "none" | "running" | "exited"
    reg,       \* the client is in the child registry quit drains; runGatewayEnsure never registers it
    gw,        \* the profile gateway: "absent" | "ready" (detached; outliving the app is by design)
    late       \* history: the app spawned a child after the teardown began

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

(* The before-quit handler (main.ts:17340-17477) as one step. `conf` is quitConfirmedWithActiveWork
   and `open` is quitPromptOpen at entry.
   - heldQuitForActiveWork (17231-17288) holds the quit while the prompt is open or a turn is
     reported; the handler then sets appQuitting = quitInProgress = false (17343-17349) and does
     not look at whether backendShutdown already ran.
   - a finished coordinator (begin() returns false) lets Electron exit; a waiting one holds it.
   - the first proceeding quit starts backendShutdown through quitTeardown.begin (17411); it holds
     the quit only when backendQuitNeedsWait (17394-17398): here, a pending connection. *)
BeforeQuit(conf, open) ==
    IF open \/ (work > 0 /\ ~conf)
    THEN /\ prompt' = TRUE /\ phase' = "running"
         /\ UNCHANGED <<torn, teardown, pending>>
    ELSE IF teardown = "done"
    THEN /\ phase' = "quit" /\ prompt' = FALSE
         /\ UNCHANGED <<torn, teardown, pending>>
    ELSE IF teardown = "waiting"
    THEN /\ phase' = "quitting" /\ prompt' = FALSE
         /\ UNCHANGED <<torn, teardown, pending>>
    ELSE /\ torn' = TRUE /\ prompt' = FALSE
         /\ pending' = FALSE   \* teardownPrimaryBackendAndWait -> backendConnectionState.invalidate()
         /\ IF pending
            THEN teardown' = "waiting" /\ phase' = "quitting"
            ELSE teardown' = "done" /\ phase' = "quit"

(* A window open, reconnect or profile switch dials the profile: startHermes / dialPoolBackend
   -> preflightGateway.prepare -> ensureLocalGateway -> runGatewayEnsure (local-gateway.ts:15),
   a raw child_process.spawn: never localBackendLifecycle.spawn (no production caller), so the
   client is in no registry (reg stays FALSE). Refused once the lifecycle signal is aborted:
   throwIfPreflightAborted (default-plugins-preflight.ts:613), localBackendLifecycle.assertCanStart
   (main.ts:11056, 4921). *)
DialSpawnsEnsure ==
    /\ phase # "quit" /\ ~torn /\ ens = "none"
    /\ ens' = "running" /\ pending' = TRUE
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, reg, gw, late>>

(* hermes_cli/gateway_runtime.py:ensure_gateway_runtime: no owner, so spawn_unmanaged_gateway.
   The client keeps going whether or not its parent is still alive. *)
EnsureStartsGateway ==
    /\ ens = "running" /\ gw = "absent"
    /\ gw' = "ready"
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, pending, ens, reg, late>>

(* The client prints its verdict and exits; the dial's promise settles (or is discarded as a
   superseded attempt after the teardown invalidated it). *)
EnsureAnswers ==
    /\ ens = "running" /\ gw = "ready"
    /\ ens' = "exited" /\ pending' = FALSE
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, work, reg, gw, late>>

(* hermes:active-work (main.ts:15752): a renderer reports its turns in flight (a turn starts or
   ends, a reloaded renderer re-reports on mount). *)
RendererReportsWork ==
    /\ phase # "quit"
    /\ work' = 1 - work
    /\ UNCHANGED <<phase, torn, teardown, prompt, confirmed, pending, ens, reg, gw, late>>

(* Quit from the menu, Cmd+Q, the tray or the last window: app.quit() -> before-quit. *)
UserQuits ==
    /\ phase = "running" /\ ~prompt
    /\ BeforeQuit(confirmed, FALSE)
    /\ UNCHANGED <<confirmed, work, ens, reg, gw, late>>

(* "Keep Running": the prompt closes; the app stays as the held handler left it. *)
UserKeepsRunning ==
    /\ prompt
    /\ prompt' = FALSE
    /\ UNCHANGED <<phase, torn, teardown, confirmed, work, pending, ens, reg, gw, late>>

(* "Quit Anyway": quitPromptOpen = false, quitConfirmedWithActiveWork = true, app.quit(). *)
UserQuitsAnyway ==
    /\ prompt
    /\ confirmed' = TRUE
    /\ BeforeQuit(TRUE, FALSE)
    /\ UNCHANGED <<work, ens, reg, gw, late>>

(* backendShutdown settles: localBackendLifecycle.shutdown waits on its own starts and children
   (none: the ensure client is not one), the primary stop has no process, the pool clear is
   synchronous, all bounded at 7 s (main.ts:10920-10940). The coordinator marks itself finished and
   calls app.quit() (quit-teardown.ts:91-94): before-quit runs again, guard first. *)
TeardownEndsQuitReenters ==
    /\ teardown = "waiting"
    /\ teardown' = "done"
    /\ IF prompt \/ (work > 0 /\ ~confirmed)
       THEN prompt' = TRUE /\ phase' = "running"
       ELSE phase' = "quit" /\ UNCHANGED prompt
    /\ UNCHANGED <<torn, confirmed, work, pending, ens, reg, gw, late>>

(* The app process is gone; an orphaned client may still step above. *)
AppGone ==
    /\ phase = "quit" /\ ens # "running"
    /\ UNCHANGED vars

Next ==
    \/ DialSpawnsEnsure \/ EnsureStartsGateway \/ EnsureAnswers
    \/ RendererReportsWork
    \/ UserQuits \/ UserKeepsRunning \/ UserQuitsAnyway
    \/ TeardownEndsQuitReenters
    \/ AppGone

Spec == Init /\ [][Next]_vars

(* T20/T19: when the app has quit, no child it spawned is still running. *)
QuitStopsEveryChild == phase = "quit" => ens # "running"

(* T19: quit is one-way: once the backend teardown has begun, the app is never running again. *)
QuitIsOneWay == torn => phase # "running"

(* T19/T20: nothing is spawned after the teardown began. *)
NoSpawnAfterQuit == ~late
=============================================================================
