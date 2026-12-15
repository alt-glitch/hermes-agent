--------------------------- MODULE BackgroundProcess ---------------------------
(***************************************************************************)
(* One background process as a value (hermes.core.background.Process),     *)
(* across the program that started it dying and the next one taking it    *)
(* over (hermes.tools.exec.processes: Processes, claim, recover).          *)
(*                                                                         *)
(* The OS process `os` runs, ends by itself ("ended"), and its pid may     *)
(* then name another process ("reused"). Program A started it and is its   *)
(* parent (only A can collect its exit status); program B is the next      *)
(* owner of the conversation, booted after A or beside it. Each program    *)
(* that tracks it has one `Completion` cell (`cell`), set by whichever     *)
(* observer sees the end first: the reader or a poll (`Observe`), a kill   *)
(* (`Kill`), the conversation closing. The cell's subscriber (`Record`)    *)
(* writes the receipt (logs/process-results/<id>.json), drops the row from *)
(* processes.json and tells surfaces and the model. `row` is the           *)
(* processes.json entry's owner ("-": none). `recover` settles a row whose *)
(* owner and process are both gone as Lost(owner_died) unless a receipt    *)
(* exists; `claim` makes a row whose owner is gone and whose process still *)
(* runs (same incarnation) its own, and the program adopts it.             *)
(*                                                                         *)
(* Ends: "exited" (status collected by the parent), "signalled" (Hermes    *)
(* killed it and proved it gone), "unseen" (Lost(exit_unseen): a           *)
(* reattached process ended where nobody could collect it), "ownerDied"    *)
(* (Lost(owner_died), from recover).                                       *)
(*                                                                         *)
(* OldOverwrite: main before b730652c3b, a later observer rewrote the      *)
(* result the first had published. OldInventExit: main before 7550800d8b,  *)
(* a failed start-time check on a reattached pid was taken as an exit.     *)
(* OldSilentRecover: main's recover_from_checkpoint dropped a dead owner's *)
(* row whose pid was gone and recorded nothing ("not found" for a poll).   *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS MaxCrashes, OldOverwrite, OldInventExit, OldSilentRecover

Progs == {"A", "B"}
Ends == {"exited", "signalled", "unseen", "ownerDied"}

VARIABLES os, alive, tracks, cell, recorded, row, receipt, told, crashes
vars == <<os, alive, tracks, cell, recorded, row, receipt, told, crashes>>

TypeOK ==
  /\ os \in {"running", "ended", "reused"}
  /\ alive \in [Progs -> BOOLEAN] /\ tracks \in [Progs -> BOOLEAN]
  /\ cell \in [Progs -> Ends \cup {"none"}] /\ recorded \in [Progs -> BOOLEAN]
  /\ row \in Progs \cup {"-"} /\ receipt \in Ends \cup {"none"}
  /\ told \subseteq Ends

\* A started it, tracks it, and its processes.json row names A (start and first checkpoint as one step).
Init ==
  /\ os = "running" /\ alive = [p \in Progs |-> p = "A"] /\ tracks = [p \in Progs |-> p = "A"]
  /\ cell = [p \in Progs |-> "none"] /\ recorded = [p \in Progs |-> FALSE]
  /\ row = "A" /\ receipt = "none" /\ told = {} /\ crashes = 0

Owning(p) == alive[p] /\ tracks[p]

\* `Completion.set_once` (or, OldOverwrite, a plain assignment): the first end wins.
Publish(p, e) ==
  IF cell[p] = "none" THEN cell' = [cell EXCEPT ![p] = e]
  ELSE IF OldOverwrite THEN cell' = [cell EXCEPT ![p] = e]
  ELSE UNCHANGED cell

\* The OS process ends by itself; later its pid may be reused (once no live parent holds it as a zombie).
ProcEnds == /\ os = "running" /\ os' = "ended"
            /\ UNCHANGED <<alive, tracks, cell, recorded, row, receipt, told, crashes>>
PidReused == /\ os = "ended" /\ (~alive["A"] \/ cell["A"] # "none")
             /\ os' = "reused"
             /\ UNCHANGED <<alive, tracks, cell, recorded, row, receipt, told, crashes>>

\* `settle` (reader, poll, wait, the monitor): the parent collects the exit status; a reattached process is checked
\* by identity (`still_running(leader)`): gone -> Lost(exit_unseen). `unreadable`: the start time could not be read.
Observe(p, unreadable) ==
  /\ Owning(p) /\ (cell[p] = "none" \/ OldOverwrite)
  /\ \/ /\ os # "running"
        /\ Publish(p, IF p = "A" THEN "exited" ELSE "unseen")
     \/ /\ os = "running" /\ p = "B" /\ unreadable /\ OldInventExit
        /\ Publish(p, "exited")      \* main before 7550800d8b: a failed start-time check read as an exit
  /\ UNCHANGED <<os, alive, tracks, recorded, row, receipt, told, crashes>>

\* `kill`: settle first (an end already there wins), else signal the tree and publish Signalled once proven gone.
\* The parent signals its own child; an adopter signals only the incarnation it recorded (`ReattachedJob` checks the
\* leader's identity), so a gone or reused pid is observed as ended, never signalled.
Kill(p) ==
  /\ Owning(p) /\ (cell[p] = "none" \/ OldOverwrite)
  /\ IF os = "running"
     THEN /\ os' = "ended" /\ Publish(p, "signalled")
     ELSE /\ Publish(p, IF p = "A" THEN "exited" ELSE "unseen") /\ UNCHANGED os
  /\ UNCHANGED <<alive, tracks, recorded, row, receipt, told, crashes>>

\* The cell's subscriber (`Processes._finished`): receipt, then the processes.json row, then the value and notice.
Record(p) ==
  /\ alive[p] /\ cell[p] # "none" /\ (~recorded[p] \/ OldOverwrite)
  /\ receipt' = cell[p]
  /\ row' = IF row = p THEN "-" ELSE row
  /\ told' = told \cup {cell[p]}
  /\ recorded' = [recorded EXCEPT ![p] = TRUE]
  /\ UNCHANGED <<os, alive, tracks, cell, crashes>>

\* A program dies (killed, power): its memory goes; the OS process does not die with it (own session).
Crash(p) ==
  /\ alive[p] /\ crashes < MaxCrashes
  /\ alive' = [alive EXCEPT ![p] = FALSE] /\ tracks' = [tracks EXCEPT ![p] = FALSE]
  /\ cell' = [cell EXCEPT ![p] = "none"] /\ recorded' = [recorded EXCEPT ![p] = FALSE]
  /\ crashes' = crashes + 1
  /\ UNCHANGED <<os, row, receipt, told>>

BootB == /\ ~alive["B"] /\ crashes < MaxCrashes + 1
         /\ alive' = [alive EXCEPT !["B"] = TRUE]
         /\ UNCHANGED <<os, tracks, cell, recorded, row, receipt, told, crashes>>

\* `recover` (one locked update of processes.json): a row whose owner is gone and whose process is gone leaves
\* the file, with Lost(owner_died) unless a receipt already says how it ended.
Recover ==
  /\ alive["B"] /\ row \in Progs /\ ~alive[row] /\ os # "running"
  /\ row' = "-"
  /\ IF receipt = "none" /\ ~OldSilentRecover THEN receipt' = "ownerDied" /\ told' = told \cup {"ownerDied"}
     ELSE UNCHANGED <<receipt, told>>
  /\ UNCHANGED <<os, alive, tracks, cell, recorded, crashes>>

\* `claim` then `adopt` (one locked update): a row whose owner is gone and whose process still runs, the same
\* incarnation, becomes B's.
Claim ==
  /\ alive["B"] /\ ~tracks["B"] /\ row \in Progs /\ ~alive[row] /\ os = "running"
  /\ row' = "B" /\ tracks' = [tracks EXCEPT !["B"] = TRUE]
  /\ UNCHANGED <<os, alive, cell, recorded, receipt, told, crashes>>

Next ==
  \/ ProcEnds \/ PidReused \/ BootB \/ Recover \/ Claim
  \/ \E p \in Progs : \/ Observe(p, TRUE) \/ Observe(p, FALSE) \/ Kill(p) \/ Record(p) \/ Crash(p)

Spec == Init /\ [][Next]_vars

(***************************************************************************)
(* Invariants                                                              *)
(***************************************************************************)
\* Everyone ever told how it ended (surfaces, the model, the receipt) was told the same end (TS14).
OneEnd == Cardinality(told) <= 1

\* A value that says the process ended is never shown while it still runs.
EndedMeansGone == \A p \in Progs : cell[p] # "none" => os # "running"

\* At most one live program owns it.
OneOwner == ~(Owning("A") /\ Owning("B"))

\* A process still running is never forgotten: a live program tracks it or its row lets the next one take it.
NeverForgotten == os = "running" => (\E p \in Progs : Owning(p)) \/ row \in Progs

\* A process that ended with no live owner and no row left has its end recorded (a poll finds it).
EndAlwaysRecorded == (os # "running" /\ ~(\E p \in Progs : Owning(p)) /\ row = "-") => receipt # "none"

\* The receipt is the end that was told (once written, the files agree with what everyone saw).
ReceiptIsTold == receipt # "none" => told = {receipt}
=============================================================================
