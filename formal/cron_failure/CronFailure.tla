------------------------------ MODULE CronFailure ------------------------------
(***************************************************************************)
(* What happens to a failed cron run, in the rewrite's nouns.              *)
(*                                                                         *)
(* A recurring job's run fails, now and again, for one of two kinds of     *)
(* reason: the model was unreachable (zero calls completed), or anything   *)
(* else. Each failure ends in exactly one verdict (hermes.cron.failure):   *)
(*  - "retried": a silent re-run recorded at now + Delay[attempt], only    *)
(*    for an unreachable model, at most Rungs times in a row, and only     *)
(*    while that is before the schedule's own next occurrence;             *)
(*  - "delivered": the notice reached the user; the incident is alerted;   *)
(*  - "told": withheld because the incident was told within Window, or    *)
(*    the user acknowledged it (closed);                                   *)
(*  - "untold": the notice could not be sent; the incident stays           *)
(*    un-alerted, so the next failure is told.                             *)
(* A good run resolves the incident and clears the ladder.                 *)
(*                                                                         *)
(* OldWillRetry models main's defect fixed in a31e3a6b94: the notice was   *)
(* withheld whenever the failure was "retryable", even when no re-run was  *)
(* recorded because the next occurrence came first.                        *)
(***************************************************************************)
EXTENDS Naturals, Sequences

CONSTANTS Period,      \* schedule period (clock units)
          Window,      \* cron.failure_repeat_alert_hours, in clock units
          MaxNow,
          OldWillRetry \* TRUE: main before a31e3a6b94

Delays == <<1, 2, 3>>   \* the ladder (5, 15, 30 minutes, scaled to clock units)
Rungs == Len(Delays)
NextSlot(t) == ((t \div Period) + 1) * Period

VARIABLES now, attempt, rungAt, incident, alertedAt, verdict, pending
vars == <<now, attempt, rungAt, incident, alertedAt, verdict, pending>>

Init == /\ now = 0 /\ attempt = 0 /\ rungAt = 0 /\ incident = "none" /\ alertedAt = 0
        /\ verdict = "none" /\ pending = FALSE

Withheld == \/ incident = "closed"
            \/ incident = "alerted" /\ now - alertedAt < Window

Tell(sent) ==
  IF sent
  THEN /\ verdict' = "delivered" /\ incident' = "alerted" /\ alertedAt' = now
  ELSE /\ verdict' = "untold" /\ UNCHANGED alertedAt
       /\ incident' = IF incident \in {"none", "resolved"} THEN "detected" ELSE incident

Fail(unreachable, sent) ==
  /\ now < MaxNow
  /\ LET a == attempt + 1
         at == IF a <= Rungs THEN now + Delays[a] ELSE 0
         canRetry == unreachable /\ a <= Rungs /\ at < NextSlot(now)
     IN IF canRetry
        THEN /\ verdict' = "retried" /\ attempt' = a /\ rungAt' = at /\ pending' = TRUE
             /\ UNCHANGED <<incident, alertedAt>>
        ELSE IF OldWillRetry /\ unreachable /\ a <= Rungs
        THEN \* main's will_retry: the notice held, but nothing recorded
             /\ verdict' = "held" /\ UNCHANGED <<attempt, rungAt, incident, alertedAt>> /\ pending' = FALSE
        ELSE /\ attempt' = 0 /\ rungAt' = 0 /\ pending' = FALSE
             /\ IF Withheld /\ incident \in {"alerted", "closed"}
                THEN /\ verdict' = "told" /\ UNCHANGED <<incident, alertedAt>>
                ELSE Tell(sent)
  /\ UNCHANGED now

Succeed == /\ attempt' = 0 /\ rungAt' = 0 /\ pending' = FALSE /\ verdict' = "none"
           /\ incident' = IF incident \in {"detected", "alerted"} THEN "resolved" ELSE incident
           /\ UNCHANGED <<now, alertedAt>>

Ack == /\ incident \in {"detected", "alerted", "resolved"} /\ incident' = "closed" /\ verdict' = "none"
       /\ UNCHANGED <<now, attempt, rungAt, alertedAt, pending>>

\* `verdict` is what the last failure was decided as, observed right after the decision.
Tick == /\ now < MaxNow /\ now' = now + 1 /\ verdict' = "none"
        /\ UNCHANGED <<attempt, rungAt, incident, alertedAt, pending>>

Next == \/ \E u, s \in BOOLEAN : Fail(u, s)
        \/ Succeed \/ Ack \/ Tick

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
\* Every failure ends in exactly one of the four verdicts.
EveryFailureAccounted == verdict \in {"none", "retried", "delivered", "told", "untold"}

\* A re-run is recorded in the future, before the next occurrence, within the ladder.
RetryRecorded == verdict = "retried" => /\ pending /\ rungAt > now /\ rungAt < NextSlot(now) /\ attempt <= Rungs

\* Withheld only because the user was told within the window, or acknowledged it.
NeverSilent == verdict = "told" => (incident = "closed" \/ (incident = "alerted" /\ now - alertedAt < Window))

\* A notice that was not sent never marks the incident told.
UntoldStaysUntold == verdict = "untold" => incident # "alerted" \/ alertedAt < now \/ alertedAt = 0
=============================================================================
