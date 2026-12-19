--------------------------- MODULE TurnPairingNew ---------------------------
(***************************************************************************)
(* The NEW design (ARCHITECTURE.md layer 3): `Transcript` is the only     *)
(* owner of the pairing rule.                                             *)
(*  - Transcript.append refuses an illegal successor: while a call of the *)
(*    open round is pending only that round's results may follow, each   *)
(*    call at most once; nothing else may be appended.                    *)
(*  - The turn is a Phase state machine; every step yields an Outcome     *)
(*    (Continue | Restart | End). Every End goes through ONE scope exit,  *)
(*    which closes each pending call with a synthetic result exactly once *)
(*    ("not run" if its tool never started, "outcome unknown" if it did). *)
(*  - A real result that arrives after its call was closed replaces       *)
(*    nothing: append refuses it.                                         *)
(*  - Compression replaces whole closed rounds only; the summary rides on *)
(*    the head user turn; it never cuts into, or appends after, an open   *)
(*    round. It may run at any point, including while a call is pending.  *)
(* Same faults, bounds, rows and invariants as TurnPairingOld.            *)
(*  - Segmented: a round of three calls runs in the planner's segments    *)
(*    (`hermes.tools.registry.rounds.plan`): the first two together, the  *)
(*    third only after both are answered; a stop between or inside        *)
(*    segments still leaves exactly one result per call.                  *)
(*  - Deadline: the concurrent segment's deadline may pass (harness 36,   *)
(*    `main`'s timeouts.tools.concurrent_batch). Every call of it still   *)
(*    without a result is answered "timed out" at once; a running one is *)
(*    left to finish and its late result is refused; one not started     *)
(*    never starts. The turn goes on.                                     *)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS MaxRounds,   \* tool rounds in the turn (1 or 2)
          Concurrent,  \* TRUE: a round's parallel-safe calls run as a concurrent batch
          Segmented,   \* TRUE: three calls a round, a concurrent segment of two then one alone
          Deadline,    \* TRUE: the concurrent segment's deadline may pass (DeadlinePasses)
          LateAppends  \* mutant: a late result is appended after its call was answered "timed out"

ASSUME MaxRounds \in 1..2 /\ Concurrent \in BOOLEAN /\ Segmented \in BOOLEAN /\ Deadline \in BOOLEAN
ASSUME LateAppends \in BOOLEAN

K == IF Segmented THEN 3 ELSE 2          \* calls per round
Calls == 1..(K * MaxRounds)
CallsOf(r) == (K * (r - 1) + 1)..(K * r)
Pos(c) == c - K * ((c - 1) \div K)      \* 1..K: the call's place in its round
Kinds == {"U", "A", "C", "R", "S", "Q"}
Verdicts == {"none", "real", "error", "notRun", "unknown", "timedOut"}
Row == [k : Kinds, c : 0..(K * MaxRounds), v : Verdicts]
MaxLen == 3 + (K + 2) * MaxRounds

UserRow == [k |-> "U", c |-> 0, v |-> "none"]
TextRow == [k |-> "A", c |-> 0, v |-> "none"]
SummaryRow == [k |-> "S", c |-> 0, v |-> "none"]   \* head user turn carrying the summary
CallRow(r) == [k |-> "C", c |-> r, v |-> "none"]
ResultRow(c, v) == [k |-> "R", c |-> c, v |-> v]

VARIABLES phase,        \* Phase: "Ready" | "Request" | "Tools" | "Exited"
          outcome,      \* Outcome of the last step: "Continue" | "Restart" | "End"
          t,            \* Transcript rows
          round,        \* tool rounds issued so far
          conc,         \* current round runs as a concurrent batch
          ex,           \* per call: "idle" | "running" | "done" (what the tool really did)
          used          \* faults already injected (each at most once)

vars == <<phase, outcome, t, round, conc, ex, used>>

-----------------------------------------------------------------------------
\* Two calls of one round may run at once: the whole round in a plain concurrent batch; only the first
\* segment (places 1 and 2) when segmented.
Together(c, d) == conc /\ (~Segmented \/ (Pos(c) <= 2 /\ Pos(d) <= 2))
HasResult(c) == \E i \in 1..Len(t) : t[i].k = "R" /\ t[i].c = c
RoundCalls == IF round = 0 THEN {} ELSE CallsOf(round)
Pending == {c \in RoundCalls : ~HasResult(c)}
LastCall == IF \E i \in 1..Len(t) : t[i].k = "C"
              THEN CHOOSE i \in 1..Len(t) : t[i].k = "C" /\ \A j \in (i + 1)..Len(t) : t[j].k # "C"
              ELSE 0

\* Transcript.append: the one place the pairing rule lives.
Legal(row) ==
  IF Pending # {}
    THEN row.k = "R" /\ row.c \in Pending
    ELSE row.k # "R"
Append1(row) == Append(t, row)

\* The turn scope's exit: one synthetic result per pending call, in call order.
Synthetic(c) == IF ex[c] = "idle" THEN "notRun" ELSE "unknown"
Ordered(S) == [i \in 1..Cardinality(S) |-> CHOOSE c \in S : Cardinality({d \in S : d < c}) = i - 1]
CloseRound(r) == LET open == Ordered(Pending) IN [i \in 1..Len(open) |-> ResultRow(open[i], Synthetic(open[i]))]
\* A tool-result tail gets the closing assistant row, so the next user row alternates.
Closed(s) == IF Len(s) > 0 /\ s[Len(s)].k = "R" THEN Append(s, TextRow) ELSE s

InTurn == phase \in {"Request", "Tools"} /\ outcome # "End"

-----------------------------------------------------------------------------
Init == /\ phase = "Ready"
        /\ outcome = "Continue"
        /\ t = <<>>
        /\ round = 0
        /\ conc = FALSE
        /\ ex = [c \in Calls |-> "idle"]
        /\ used = {}

UserSends ==
  /\ phase = "Ready"
  /\ phase' = "Request" /\ outcome' = "Continue"
  /\ t' = <<UserRow>>
  /\ UNCHANGED <<round, conc, ex, used>>

ProviderReturnsText ==
  /\ phase = "Request" /\ InTurn /\ Legal(TextRow)
  /\ t' = Append1(TextRow)
  /\ outcome' = "End"
  /\ UNCHANGED <<phase, round, conc, ex, used>>

ProviderReturnsToolCalls(par, bad) ==
  /\ phase = "Request" /\ InTurn /\ round < MaxRounds
  /\ bad => "invalidName" \notin used
  /\ LET r == round + 1 IN
       /\ Legal(CallRow(r))
       /\ round' = r
       \* an unknown tool name is answered through append like any result
       /\ t' = IF bad THEN t \o <<CallRow(r), ResultRow(K * r, "error")>> ELSE Append1(CallRow(r))
  /\ conc' = (par /\ ~bad /\ Concurrent)
  /\ used' = IF bad THEN used \cup {"invalidName"} ELSE used
  /\ phase' = "Tools" /\ outcome' = "Continue"
  /\ UNCHANGED ex

\* A tool call cut mid-stream never reaches the Transcript: retry or end.
StreamTruncatesToolCall ==
  /\ phase = "Request" /\ InTurn /\ "truncate" \notin used
  /\ used' = used \cup {"truncate"}
  /\ outcome' \in {"Restart", "End"}
  /\ UNCHANGED <<phase, t, round, conc, ex>>

ApiErrorEndsTurn ==
  /\ phase = "Request" /\ InTurn /\ "apiError" \notin used
  /\ used' = used \cup {"apiError"}
  /\ outcome' = "End"
  /\ UNCHANGED <<phase, t, round, conc, ex>>

\* Stop ends the turn at once, in any phase; running tools are not waited for.
UserInterrupts ==
  /\ InTurn /\ "interrupt" \notin used
  /\ used' = used \cup {"interrupt"}
  /\ outcome' = "End"
  /\ UNCHANGED <<phase, t, round, conc, ex>>

ToolStarts(c) ==
  /\ phase = "Tools" /\ InTurn
  /\ c \in Pending /\ ex[c] = "idle"
  /\ \A d \in RoundCalls : (d < c /\ ~Together(c, d)) => HasResult(d)
  /\ ex' = [ex EXCEPT ![c] = "running"]
  /\ UNCHANGED <<phase, outcome, t, round, conc, used>>

\* The executor offers the result to the Transcript; if the call was already closed the
\* append is refused and nothing is replaced.
TimedOut(c) == \E i \in 1..Len(t) : t[i] = ResultRow(c, "timedOut")
ToolReturns(c, v) ==
  /\ ex[c] = "running"
  /\ v = "error" => "toolRaises" \notin used
  /\ ex' = [ex EXCEPT ![c] = "done"]
  /\ used' = IF v = "error" THEN used \cup {"toolRaises"} ELSE used
  /\ t' = IF phase # "Exited" /\ (Legal(ResultRow(c, v)) \/ (LateAppends /\ TimedOut(c)))
           THEN Append1(ResultRow(c, v)) ELSE t
  /\ UNCHANGED <<phase, outcome, round, conc>>

\* The concurrent segment's deadline passes while one of its calls runs: each of its calls still without a result
\* is answered "timed out", in call order (`agent/turn.py` `_run_together`). Nothing waits for the running ones.
SegmentCalls == {c \in Pending : ~Segmented \/ Pos(c) <= 2}
DeadlinePasses ==
  /\ Deadline /\ phase = "Tools" /\ InTurn /\ conc /\ "deadline" \notin used
  /\ \E c \in SegmentCalls : ex[c] = "running"
  /\ LET late == Ordered(SegmentCalls) IN t' = t \o [i \in 1..Len(late) |-> ResultRow(late[i], "timedOut")]
  /\ used' = used \cup {"deadline"}
  /\ UNCHANGED <<phase, outcome, round, conc, ex>>

RoundCompletes ==
  /\ phase = "Tools" /\ InTurn /\ round > 0 /\ Pending = {}
  /\ phase' = "Request" /\ outcome' = "Continue"
  /\ UNCHANGED <<t, round, conc, ex, used>>

PersistFails ==
  /\ phase = "Tools" /\ InTurn /\ "persistFail" \notin used
  /\ \A c \in RoundCalls : ex[c] = "idle"
  /\ used' = used \cup {"persistFail"}
  /\ outcome' = "End"
  /\ UNCHANGED <<phase, t, round, conc, ex>>

\* Whole closed rounds go into the head turn's summary; the newest round stays verbatim,
\* open or not, and nothing is appended after it.
CompressorRuns ==
  /\ InTurn /\ "compress" \notin used
  /\ LastCall > 2
  /\ t' = <<SummaryRow>> \o SubSeq(t, LastCall, Len(t))
  /\ used' = used \cup {"compress"}
  /\ UNCHANGED <<phase, outcome, round, conc, ex>>

\* The one exit every End passes through.
TurnScopeExits ==
  /\ phase \in {"Request", "Tools"} /\ outcome = "End"
  /\ t' = Closed(IF round > 0 THEN t \o CloseRound(round) ELSE t)
  /\ phase' = "Exited"
  /\ UNCHANGED <<outcome, round, conc, ex, used>>

TurnOver ==
  /\ phase = "Exited"
  /\ UNCHANGED vars

Next ==
  \/ UserSends
  \/ ProviderReturnsText
  \/ \E par, bad \in BOOLEAN : ProviderReturnsToolCalls(par, bad)
  \/ StreamTruncatesToolCall
  \/ ApiErrorEndsTurn
  \/ \E c \in Calls : ToolStarts(c)
  \/ \E c \in Calls, v \in {"real", "error"} : ToolReturns(c, v)
  \/ UserInterrupts
  \/ DeadlinePasses
  \/ RoundCompletes
  \/ PersistFails
  \/ CompressorRuns
  \/ TurnScopeExits
  \/ TurnOver

Spec == Init /\ [][Next]_vars

\* Chart budget only (TurnPairingNewChart.cfg): explore stop, compression, a failed save and
\* an API failure; TurnPairingNew.cfg explores every fault.
ChartBound == used \subseteq {"interrupt", "compress", "persistFail", "apiError"}

-----------------------------------------------------------------------------
TypeOK ==
  /\ phase \in {"Ready", "Request", "Tools", "Exited"}
  /\ outcome \in {"Continue", "Restart", "End"}
  /\ Len(t) <= MaxLen /\ \A i \in 1..Len(t) : t[i] \in Row
  /\ round \in 0..MaxRounds
  /\ conc \in BOOLEAN
  /\ ex \in [Calls -> {"idle", "running", "done"}]
  /\ used \subseteq {"interrupt", "apiError", "truncate", "invalidName", "toolRaises", "persistFail", "compress",
                    "deadline"}

RunAfter(s, i) == {j \in (i + 1)..Len(s) : \A m \in (i + 1)..j : s[m].k = "R"}
InOwnRun(s, j) == \E i \in 1..(j - 1) : s[i].k = "C" /\ s[j].c \in CallsOf(s[i].c) /\ j \in RunAfter(s, i)
Paired(s) == \A i \in 1..Len(s) : s[i].k = "C" =>
               \A c \in CallsOf(s[i].c) : \E j \in RunAfter(s, i) : s[j].c = c

EveryCallAnsweredOnce ==
  /\ \A c \in Calls : Cardinality({j \in 1..Len(t) : t[j].k = "R" /\ t[j].c = c}) <= 1
  /\ \A j \in 1..Len(t) : t[j].k = "R" => InOwnRun(t, j)
  /\ \A j \in 1..Len(t) : (t[j].k = "R" /\ t[j].v = "notRun") => ex[t[j].c] = "idle"

ValidPrefixAtExit == phase = "Exited" => Paired(t)

\* Harness item 3: a call that started never overtook an earlier call it does not share a segment with (that
\* call had its result first), so a read after a write sees the write.
NoCallOvertakes == \A c \in RoundCalls : ex[c] # "idle" =>
                     \A d \in RoundCalls : (d < c /\ ~Together(c, d)) => HasResult(d)
=============================================================================
