------------------------------ MODULE HeldQueue ------------------------------
(***************************************************************************)
(* One conversation's queue of typed inputs across a person's Stop, a      *)
(* Resume, removals, crashes and restarts, in the rewrite's nouns          *)
(* (hermes.rpc.live.sessions.Live over hermes.store.admissions).           *)
(*                                                                         *)
(* Memory: `inbox[i]` is "q" (queued), "h" (held by a Stop), "t" (a steer  *)
(* the running turn took at a tool boundary, not yet landed) or "-".       *)
(* `running` is the input whose turn runs (0: none).                       *)
(* Durable: `ledger[i]` is the admission row (none, queued, started,       *)
(* finished, unknown) and `stored` the held request ids (`Admissions.hold`)*)
(* Booting reads them back (`Live.orphans`): a started row's outcome is    *)
(* unknown and it never runs again; a queued row waits in `orphans` until  *)
(* adopted (a resend or `Live.recover`), held when `holds` names it.       *)
(*                                                                         *)
(* The person's intent (harness item 33, main's #159085): after a Stop,    *)
(* nothing they had typed starts a turn by itself; it waits, listed, until *)
(* they resume or remove it. The ghost `stopHeld` is what a Stop held and  *)
(* no Resume or removal has released since.                                *)
(*                                                                         *)
(* Designs (constants):                                                    *)
(*  HoldOnStop = FALSE: main's terminal UI and classic CLI (a Stop holds   *)
(*    nothing; the FIFO runs the next row).                                *)
(*  HoldsStored = FALSE: main's desktop (gateway/session_queue_hold.py,    *)
(*    "the hold is in memory: a gateway restart releases it").             *)
(*  SplitRecover = TRUE: a host that serves input between `orphans` and    *)
(*    `recover` (the messaging gateway replays its own ledger first).      *)
(*  KeepOrphanHolds: a holds write keeps the holds of inputs not adopted   *)
(*    yet. HoldTaken: a Stop also holds the steers its turn took.          *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS Inputs,          \* request ids, in arrival order (1 arrives before 2)
          Steers,          \* the inputs sent as steers
          MaxCrashes,
          HoldOnStop, HoldsStored, SplitRecover, KeepOrphanHolds, HoldTaken

VARIABLES inbox, running, stopping, ledger, stored, cache, orphans, phase, crashes, stopHeld, runs
vars == <<inbox, running, stopping, ledger, stored, cache, orphans, phase, crashes, stopHeld, runs>>

Queued == {i \in Inputs : inbox[i] = "q"}
Held == {i \in Inputs : inbox[i] = "h"}
Taken == {i \in Inputs : inbox[i] = "t"}
\* `SessionLive.runnable`: the oldest input no Stop holds
Runnable == IF Queued = {} THEN 0 ELSE CHOOSE i \in Queued : \A j \in Queued : i <= j
Serving == phase \in {"up", "orphans"}

TypeOK ==
  /\ inbox \in [Inputs -> {"-", "q", "h", "t"}]
  /\ running \in Inputs \cup {0}
  /\ ledger \in [Inputs -> {"none", "queued", "started", "finished", "unknown"}]
  /\ stored \subseteq Inputs /\ cache \subseteq Inputs /\ orphans \subseteq Inputs
  /\ phase \in {"up", "down", "orphans"}
  /\ stopHeld \subseteq Inputs
  /\ runs \in [Inputs -> 0..3]

Init ==
  /\ inbox = [i \in Inputs |-> "-"] /\ running = 0 /\ stopping = FALSE
  /\ ledger = [i \in Inputs |-> "none"] /\ stored = {} /\ cache = {} /\ orphans = {}
  /\ phase = "up" /\ crashes = 0 /\ stopHeld = {} /\ runs = [i \in Inputs |-> 0]

\* `_holds_changed_locked`: store which inputs are held (and remember what was stored): those in the inbox,
\* with HoldTaken the steers a stopped turn took, with KeepOrphanHolds those of inputs not adopted yet.
WriteHolds(held, taken) ==
  LET kept == IF KeepOrphanHolds THEN cache \cap orphans ELSE {}
      w == held \cup kept \cup (IF HoldTaken THEN taken ELSE {})
  IN /\ cache' = w
     /\ stored' = IF HoldsStored THEN w ELSE stored

Begin(i) == /\ running' = i /\ stopping' = FALSE
            /\ ledger' = [ledger EXCEPT ![i] = "started"] /\ runs' = [runs EXCEPT ![i] = @ + 1]

\* A person sends input i (`Live.send`): it starts when nothing runs or waits, else it is queued.
Send(i) ==
  /\ Serving /\ ledger[i] = "none"
  /\ \A j \in Inputs : j < i => ledger[j] # "none"     \* inputs arrive in id order
  /\ IF running = 0 /\ Runnable = 0
     THEN /\ Begin(i) /\ UNCHANGED inbox
     ELSE /\ inbox' = [inbox EXCEPT ![i] = "q"] /\ ledger' = [ledger EXCEPT ![i] = "queued"]
          /\ UNCHANGED <<running, stopping, runs>>
  /\ UNCHANGED <<stored, cache, orphans, phase, crashes, stopHeld>>

\* `TurnHost.take_steer`: at a tool boundary the head, if it is a steer, joins the running turn.
TakeSteer ==
  /\ Serving /\ running # 0 /\ ~stopping /\ Runnable \in Steers
  /\ inbox' = [inbox EXCEPT ![Runnable] = "t"]
  /\ UNCHANGED <<running, stopping, ledger, stored, cache, orphans, phase, crashes, stopHeld, runs>>

\* `steer_landed`: stored in the running turn's transcript (also while that turn is stopping).
Land(i) ==
  /\ Serving /\ inbox[i] = "t"
  /\ inbox' = [inbox EXCEPT ![i] = "-"] /\ ledger' = [ledger EXCEPT ![i] = "finished"]
  /\ runs' = [runs EXCEPT ![i] = @ + 1]
  /\ stopHeld' = stopHeld \ {i}     \* it joined the turn the person stopped: no turn of its own
  /\ UNCHANGED <<running, stopping, stored, cache, orphans, phase, crashes>>

\* A person's Stop (`Live.interrupt(hold=...)`): the turn is told to stop; with a hold, every queued input is
\* held (a leftover steer always is). The ghost records what the person meant to keep from running.
Stop(hold) ==
  /\ Serving /\ running # 0
  /\ hold => phase = "up"   \* a Stop that holds the queue (and Resume) come over RPC, served once recovered
  /\ LET mine == {i \in Queued : hold \/ i \in Steers}
         newly == IF HoldOnStop THEN mine ELSE {}
         taken == IF HoldTaken THEN Taken ELSE {}
     IN /\ inbox' = [i \in Inputs |-> IF i \in newly THEN "h" ELSE inbox[i]]
        /\ IF newly \cup taken # {} THEN WriteHolds(Held \cup newly, Taken) ELSE UNCHANGED <<stored, cache>>
        /\ stopHeld' = stopHeld \cup mine \cup Taken
  /\ stopping' = TRUE
  /\ UNCHANGED <<running, ledger, orphans, phase, crashes, runs>>

\* The turn ends (`_finish`): its row finished; taken steers come back to the head (held after a Stop);
\* the oldest runnable input starts in the same locked step.
Finish ==
  /\ Serving /\ running # 0
  /\ LET back == Taken
         inbox1 == [i \in Inputs |-> IF i \in back THEN (IF stopping /\ HoldOnStop THEN "h" ELSE "q") ELSE inbox[i]]
         q1 == {i \in Inputs : inbox1[i] = "q"}
         nxt == IF q1 = {} THEN 0 ELSE CHOOSE i \in q1 : \A j \in q1 : i <= j
         ledger1 == [ledger EXCEPT ![running] = "finished"]
         held1 == {i \in Inputs : inbox1[i] = "h"}
     IN /\ IF stopping /\ HoldOnStop /\ back # {} THEN WriteHolds(held1, {}) ELSE UNCHANGED <<stored, cache>>
        /\ IF nxt = 0
           THEN /\ inbox' = inbox1 /\ running' = 0 /\ ledger' = ledger1 /\ UNCHANGED runs
           ELSE /\ inbox' = [inbox1 EXCEPT ![nxt] = "-"] /\ running' = nxt
                /\ ledger' = [ledger1 EXCEPT ![nxt] = "started"] /\ runs' = [runs EXCEPT ![nxt] = @ + 1]
  /\ stopping' = FALSE
  /\ UNCHANGED <<orphans, phase, crashes, stopHeld>>

\* `Live.resume`: what the Stop held rejoins the queue in arrival order; the oldest starts if the session is free.
Resume ==
  /\ phase = "up" /\ Held # {}
  /\ LET inbox1 == [i \in Inputs |-> IF inbox[i] = "h" THEN "q" ELSE inbox[i]]
         q1 == {i \in Inputs : inbox1[i] = "q"}
         nxt == IF running # 0 \/ q1 = {} THEN 0 ELSE CHOOSE i \in q1 : \A j \in q1 : i <= j
     IN IF nxt = 0
        THEN /\ inbox' = inbox1 /\ UNCHANGED <<running, stopping, ledger, runs>>
        ELSE /\ inbox' = [inbox1 EXCEPT ![nxt] = "-"] /\ Begin(nxt)
  /\ WriteHolds({}, IF stopping THEN Taken ELSE {})
  /\ stopHeld' = {}
  /\ UNCHANGED <<orphans, phase, crashes>>

\* `Live.unqueue`: the person removes a queued or held input; its row is finished (cancelled).
Remove(i) ==
  /\ Serving /\ inbox[i] \in {"q", "h"}
  /\ inbox' = [inbox EXCEPT ![i] = "-"] /\ ledger' = [ledger EXCEPT ![i] = "finished"]
  /\ IF inbox[i] = "h" THEN WriteHolds(Held \ {i}, IF stopping THEN Taken ELSE {}) ELSE UNCHANGED <<stored, cache>>
  /\ stopHeld' = stopHeld \ {i}
  /\ UNCHANGED <<running, stopping, orphans, phase, crashes, runs>>

\* The process dies (SIGKILL, power): memory is gone, the database stays.
Crash ==
  /\ phase # "down" /\ crashes < MaxCrashes
  /\ phase' = "down" /\ crashes' = crashes + 1
  /\ inbox' = [i \in Inputs |-> "-"] /\ running' = 0 /\ stopping' = FALSE /\ cache' = {} /\ orphans' = {}
  /\ UNCHANGED <<ledger, stored, stopHeld, runs>>

\* Adopt orphan i (`_adopt_locked`): held when the holds name it; started when the session is free.
AdoptOne(i, inb, run, led, rn) ==
  LET h == i \in cache
      free == run = 0 /\ ~(\E j \in Inputs : inb[j] = "q")
  IN IF ~h /\ free
     THEN [inbox |-> inb, running |-> i, ledger |-> [led EXCEPT ![i] = "started"], runs |-> [rn EXCEPT ![i] = @ + 1]]
     ELSE [inbox |-> [inb EXCEPT ![i] = IF h THEN "h" ELSE "q"], running |-> run, ledger |-> led, runs |-> rn]

\* `Live.orphans` at boot: started rows are abandoned (outcome unknown), queued rows wait to be adopted.
Boot ==
  /\ phase = "down"
  /\ LET led == [i \in Inputs |-> IF ledger[i] = "started" THEN "unknown" ELSE ledger[i]]
     IN /\ ledger' = led
        /\ orphans' = {i \in Inputs : led[i] = "queued"}
  /\ cache' = IF HoldsStored THEN stored ELSE {}
  /\ phase' = "orphans"
  /\ UNCHANGED <<inbox, running, stopping, stored, crashes, stopHeld, runs>>

\* A resend (the gateway's replay) adopts one orphan, or `Live.recover` adopts the oldest left.
Adopt(i) ==
  /\ phase = "orphans" /\ i \in orphans
  /\ (SplitRecover \/ \A j \in orphans : i <= j)
  /\ LET r == AdoptOne(i, inbox, running, ledger, runs)
     IN /\ inbox' = r.inbox /\ running' = r.running /\ ledger' = r.ledger /\ runs' = r.runs
        /\ stopping' = IF r.running # running THEN FALSE ELSE stopping
  /\ orphans' = orphans \ {i}
  /\ UNCHANGED <<stored, cache, phase, crashes, stopHeld>>

\* `recover` finished: the session serves as usual.
Recovered ==
  /\ phase = "orphans" /\ orphans = {}
  /\ phase' = "up"
  /\ UNCHANGED <<inbox, running, stopping, ledger, stored, cache, orphans, crashes, stopHeld, runs>>

\* Without SplitRecover nothing but adoption happens between `orphans` and the end of `recover`.
Next ==
  \/ \E i \in Inputs : Send(i) \/ Land(i) \/ Remove(i)
  \/ TakeSteer \/ Finish \/ Resume \/ Stop(TRUE) \/ Stop(FALSE)
  \/ Crash \/ Boot \/ \E i \in Inputs : Adopt(i) \/ Recovered

Spec == Init /\ [][Next /\ (phase = "orphans" /\ ~SplitRecover =>
                              (\E i \in Inputs : Adopt(i)) \/ Recovered \/ Crash)]_vars

(***************************************************************************)
(* Invariants                                                              *)
(***************************************************************************)
\* What a person's Stop held never starts a turn, joins one, or is lost, until they resume or remove it.
HeldNeverRuns == \A i \in stopHeld : ledger[i] = "queued" /\ running # i

\* An input runs at most once (as a turn, or landed as a steer), across any number of restarts.
RunsAtMostOnce == \A i \in Inputs : runs[i] <= 1

\* An input waiting in the database is visible in this process (queued, held, taken) or still to be adopted.
NothingLost ==
  phase # "down" => \A i \in Inputs : ledger[i] = "queued" => (inbox[i] # "-" \/ i \in orphans)

\* What the process shows as waiting is what the database says is waiting.
InboxIsLedger == \A i \in Inputs : inbox[i] # "-" => ledger[i] = "queued"
=============================================================================
