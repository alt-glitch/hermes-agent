--------------------------- MODULE TurnPairingOld ---------------------------
(***************************************************************************)
(* The ORIGINAL hermes-agent turn loop (baseline 770108ef16) as it pairs  *)
(* tool calls with results. One user turn, up to MaxRounds tool rounds of *)
(* two calls each, every fault at most once.                              *)
(*                                                                         *)
(* Old design facts encoded here (see README for path:line):              *)
(*  - results go straight into a plain list (`messages`); nothing refuses *)
(*    an illegal successor;                                               *)
(*  - a concurrent batch keeps results in `batch.results` and appends     *)
(*    them in call order when the batch settles; on an interrupt it waits *)
(*    a few seconds, then abandons running workers and writes             *)
(*    "[Tool execution cancelled - X was skipped]" for every slot without *)
(*    a result, started or not; a late real result is dropped;            *)
(*  - every turn exit closes only a trailing TOOL row                     *)
(*    (close_interrupted_tool_sequence); none answers an open call;       *)
(*  - a persistence failure before execution ends the turn with the       *)
(*    tool-call row unanswered (the send path stubs it next request);     *)
(*  - compress() keeps the newest round verbatim, summarises the rest and *)
(*    re-appends the in-flight user task (cron single-prompt shape).      *)
(*    The loop only calls it when every call is answered; MidRoundCompress *)
(*    = TRUE adds a caller that fires while a call is running (none     *)
(*    exists in the loop: function-level reach only).                     *)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS MaxRounds,        \* tool rounds in the turn (1 or 2)
          Concurrent,       \* TRUE: a round of two parallel-safe calls runs as a concurrent batch
          MidRoundCompress  \* TRUE: compress() may run while a call is running

ASSUME MaxRounds \in 1..2 /\ Concurrent \in BOOLEAN /\ MidRoundCompress \in BOOLEAN

Calls == 1..(2 * MaxRounds)
CallsOf(r) == {2 * r - 1, 2 * r}
Kinds == {"U", "A", "C", "R", "S", "Q"}   \* user, assistant text, assistant tool-call row,
                                         \* tool result, summary row, in-flight task replay row
Verdicts == {"none", "real", "error", "notRun", "unknown"}
Row == [k : Kinds, c : 0..(2 * MaxRounds), v : Verdicts]
MaxLen == 3 + 4 * MaxRounds

UserRow == [k |-> "U", c |-> 0, v |-> "none"]
TextRow == [k |-> "A", c |-> 0, v |-> "none"]
SummaryRow == [k |-> "S", c |-> 0, v |-> "none"]
ReplayRow == [k |-> "Q", c |-> 0, v |-> "none"]
CallRow(r) == [k |-> "C", c |-> r, v |-> "none"]
ResultRow(c, v) == [k |-> "R", c |-> c, v |-> v]

VARIABLES phase,        \* "Ready" | "Request" | "Tools" | "Exited"
          t,            \* the stored transcript (agent `messages`)
          round,        \* tool rounds issued so far
          conc,         \* current round runs as a concurrent batch
          ex,           \* per call: "idle" | "running" | "done" (what the tool really did)
          inHand,       \* concurrent batch slot: "none" | "real" | "error"
          settled,      \* concurrent batch has appended its results
          interrupted,  \* the user pressed stop
          used          \* faults already injected (each at most once)

vars == <<phase, t, round, conc, ex, inHand, settled, interrupted, used>>

-----------------------------------------------------------------------------
HasResult(c) == \E i \in 1..Len(t) : t[i].k = "R" /\ t[i].c = c
Unanswered(c) == ~HasResult(c)
RoundCalls == IF round = 0 THEN {} ELSE CallsOf(round)
RoundAnswered == \A c \in RoundCalls : HasResult(c)
LastCall == IF \E i \in 1..Len(t) : t[i].k = "C"
              THEN CHOOSE i \in 1..Len(t) : t[i].k = "C" /\ \A j \in (i + 1)..Len(t) : t[j].k # "C"
              ELSE 0

\* Results for the unanswered calls of round r, in call order; kind(c) picks each verdict.
Fill(r, kind(_)) ==
  LET a == 2 * r - 1
      b == 2 * r
  IN (IF Unanswered(a) THEN <<ResultRow(a, kind(a))>> ELSE <<>>)
     \o (IF Unanswered(b) THEN <<ResultRow(b, kind(b))>> ELSE <<>>)

\* close_interrupted_tool_sequence: append an assistant row only after a trailing tool row.
CloseToolTail(s) == IF Len(s) > 0 /\ s[Len(s)].k = "R" THEN Append(s, TextRow) ELSE s
\* _close_durable_failed_turn: an assistant boundary after a user or tool tail.
CloseFailedTurn(s) == IF Len(s) > 0 /\ s[Len(s)].k \in {"U", "R", "Q"} THEN Append(s, TextRow) ELSE s

-----------------------------------------------------------------------------
Init == /\ phase = "Ready"
        /\ t = <<>>
        /\ round = 0
        /\ conc = FALSE
        /\ ex = [c \in Calls |-> "idle"]
        /\ inHand = [c \in Calls |-> "none"]
        /\ settled = FALSE
        /\ interrupted = FALSE
        /\ used = {}

UserSends ==
  /\ phase = "Ready"
  /\ phase' = "Request"
  /\ t' = <<UserRow>>
  /\ UNCHANGED <<round, conc, ex, inHand, settled, interrupted, used>>

ProviderReturnsText ==
  /\ phase = "Request" /\ ~interrupted
  /\ t' = Append(t, TextRow)
  /\ phase' = "Exited"
  /\ UNCHANGED <<round, conc, ex, inHand, settled, interrupted, used>>

\* par: both calls are parallel-safe (concurrent batch). bad: the second call names an
\* unknown tool; it is answered with an error row right after the call row and the lone
\* valid call runs sequentially (turn_tool_round.py mixed-batch path).
ProviderReturnsToolCalls(par, bad) ==
  /\ phase = "Request" /\ ~interrupted /\ round < MaxRounds
  /\ bad => "invalidName" \notin used
  /\ LET r == round + 1 IN
       /\ round' = r
       /\ t' = IF bad THEN t \o <<CallRow(r), ResultRow(2 * r, "error")>> ELSE Append(t, CallRow(r))
  /\ conc' = (par /\ ~bad /\ Concurrent)
  /\ settled' = FALSE
  /\ used' = IF bad THEN used \cup {"invalidName"} ELSE used
  /\ phase' = "Tools"
  /\ UNCHANGED <<ex, inHand, interrupted>>

\* A streamed tool call cut by length: never appended; retried with a bigger cap, or the
\* turn ends closing a trailing tool row (turn_truncation.py).
StreamTruncatesToolCall ==
  /\ phase = "Request" /\ ~interrupted /\ "truncate" \notin used
  /\ used' = used \cup {"truncate"}
  /\ \/ UNCHANGED <<phase, t>>
     \/ /\ t' = CloseToolTail(t)
        /\ phase' = "Exited"
  /\ UNCHANGED <<round, conc, ex, inHand, settled, interrupted>>

ApiErrorEndsTurn ==
  /\ phase = "Request" /\ "apiError" \notin used
  /\ used' = used \cup {"apiError"}
  /\ t' = CloseFailedTurn(t)
  /\ phase' = "Exited"
  /\ UNCHANGED <<round, conc, ex, inHand, settled, interrupted>>

UserInterrupts ==
  /\ phase \in {"Request", "Tools"} /\ ~interrupted
  /\ interrupted' = TRUE
  /\ used' = used \cup {"interrupt"}
  /\ UNCHANGED <<phase, t, round, conc, ex, inHand, settled>>

\* begin_iteration sees the interrupt; the finalizer (or abort_turn_on_interrupt) closes
\* a trailing tool row.
TurnEndsOnInterrupt ==
  /\ phase = "Request" /\ interrupted
  /\ t' = CloseToolTail(t)
  /\ phase' = "Exited"
  /\ UNCHANGED <<round, conc, ex, inHand, settled, interrupted, used>>

\* Sequential: one after another, and the executor checks the stop before each call.
\* Concurrent: every worker is submitted up front; one that gets a thread starts even after
\* the stop, until the batch is abandoned.
ToolStarts(c) ==
  /\ phase = "Tools" /\ ~settled
  /\ c \in RoundCalls /\ ex[c] = "idle" /\ Unanswered(c)
  /\ conc \/ (~interrupted /\ \A d \in RoundCalls : d < c => HasResult(d))
  /\ ex' = [ex EXCEPT ![c] = "running"]
  /\ UNCHANGED <<phase, t, round, conc, inHand, settled, interrupted, used>>

\* v = "error" is a tool exception (caught per call, its own result).
\* A worker abandoned by its batch can still finish later; its result goes nowhere.
ToolReturns(c, v) ==
  /\ ex[c] = "running"
  /\ v = "error" => "toolRaises" \notin used
  /\ ex' = [ex EXCEPT ![c] = "done"]
  /\ used' = IF v = "error" THEN used \cup {"toolRaises"} ELSE used
  /\ IF phase = "Tools" /\ c \in RoundCalls /\ ~settled /\ Unanswered(c)
       THEN IF conc
              THEN /\ inHand' = [inHand EXCEPT ![c] = v]
                   /\ UNCHANGED t
              ELSE /\ t' = Append(t, ResultRow(c, v))
                   /\ UNCHANGED inHand
       ELSE UNCHANGED <<t, inHand>>
  /\ UNCHANGED <<phase, round, conc, settled, interrupted>>

\* _append_batch_results after await_completion: every slot in call order; a slot with no
\* result gets the cancelled text when interrupted, whether or not its worker started.
ConcurrentBatchSettles ==
  /\ phase = "Tools" /\ conc /\ ~settled
  /\ \/ \A c \in RoundCalls : Unanswered(c) => inHand[c] # "none"
     \/ interrupted
  /\ t' = t \o Fill(round, LAMBDA c : IF inHand[c] # "none" THEN inHand[c] ELSE "notRun")
  /\ settled' = TRUE
  /\ UNCHANGED <<phase, round, conc, ex, inHand, interrupted, used>>

\* Sequential executor: on interrupt, one "skipped" row per call not yet started.
SequentialSkipsRest ==
  /\ phase = "Tools" /\ ~conc /\ interrupted
  /\ \A c \in RoundCalls : ex[c] # "running"
  /\ ~RoundAnswered
  /\ t' = t \o Fill(round, LAMBDA c : "notRun")
  /\ UNCHANGED <<phase, round, conc, ex, inHand, settled, interrupted, used>>

RoundCompletes ==
  /\ phase = "Tools" /\ RoundAnswered
  /\ phase' = "Request"
  /\ UNCHANGED <<t, round, conc, ex, inHand, settled, interrupted, used>>

\* The tool-call row's flush fails before execution: break, nothing answers the calls.
PersistFails ==
  /\ phase = "Tools" /\ "persistFail" \notin used
  /\ \A c \in RoundCalls : ex[c] = "idle"
  /\ ~settled
  /\ used' = used \cup {"persistFail"}
  /\ phase' = "Exited"
  /\ UNCHANGED <<t, round, conc, ex, inHand, settled, interrupted>>

\* Preflight gate, overflow recovery, post-tool compaction (every call answered), and,
\* with MidRoundCompress, a caller that fires while the executor is running a call of the
\* newest round (the case the #79278 in-flight exemption was written for).
CompressorRuns ==
  /\ phase \in {"Request", "Tools"} /\ "compress" \notin used
  /\ LastCall > 2
  /\ phase = "Tools" => (RoundAnswered \/ (MidRoundCompress /\ \E c \in RoundCalls : ex[c] = "running"))
  /\ t' = <<SummaryRow>> \o SubSeq(t, LastCall, Len(t)) \o <<ReplayRow>>
  /\ used' = used \cup {"compress"}
  /\ UNCHANGED <<phase, round, conc, ex, inHand, settled, interrupted>>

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
  \/ TurnEndsOnInterrupt
  \/ ConcurrentBatchSettles
  \/ SequentialSkipsRest
  \/ RoundCompletes
  \/ PersistFails
  \/ CompressorRuns
  \/ TurnOver

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
TypeOK ==
  /\ phase \in {"Ready", "Request", "Tools", "Exited"}
  /\ Len(t) <= MaxLen /\ \A i \in 1..Len(t) : t[i] \in Row
  /\ round \in 0..MaxRounds
  /\ conc \in BOOLEAN /\ settled \in BOOLEAN /\ interrupted \in BOOLEAN
  /\ ex \in [Calls -> {"idle", "running", "done"}]
  /\ inHand \in [Calls -> {"none", "real", "error"}]
  /\ used \subseteq {"interrupt", "apiError", "truncate", "invalidName", "toolRaises", "persistFail", "compress"}

\* Indices of the tool run right after row i.
RunAfter(s, i) == {j \in (i + 1)..Len(s) : \A m \in (i + 1)..j : s[m].k = "R"}
InOwnRun(s, j) == \E i \in 1..(j - 1) : s[i].k = "C" /\ s[j].c \in CallsOf(s[i].c) /\ j \in RunAfter(s, i)
Paired(s) == \A i \in 1..Len(s) : s[i].k = "C" =>
               \A c \in CallsOf(s[i].c) : \E j \in RunAfter(s, i) : s[j].c = c

\* Every call gets exactly one result, its own, in the run right after it; a synthetic result
\* never stands in for a real one: no duplicate, no stored result left where the sender drops
\* it and stubs its call, and "not run" only for a tool that never started.
EveryCallAnsweredOnce ==
  /\ \A c \in Calls : Cardinality({j \in 1..Len(t) : t[j].k = "R" /\ t[j].c = c}) <= 1
  /\ \A j \in 1..Len(t) : t[j].k = "R" => InOwnRun(t, j)
  /\ \A j \in 1..Len(t) : (t[j].k = "R" /\ t[j].v = "notRun") => ex[t[j].c] = "idle"

\* At every turn exit the stored transcript is a valid prefix for the next request as it
\* stands: every call answered in the run right after it, no repair needed.
ValidPrefixAtExit == phase = "Exited" => Paired(t)
=============================================================================
