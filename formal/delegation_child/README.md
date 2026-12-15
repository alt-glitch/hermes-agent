# delegation_child: a delegated child ends once, a stop before it starts wins, the result reaches the parent once

`DelegationChild.tla` models one background `delegate_task` unit (`hermes.agent.delegation.calls.Delegations`) and
its children from dispatch to the parent reading the result: the tree is published with every child Queued, the
worker registers the children (`_start`, under the registry lock), each child starts and ends (Succeeded, Failed,
or Interrupted by a person, its parent or the conversation closing), the worker records the unit
(`ledger.complete`, compare-and-set over a running row), the owning process may die, the next one recovers the row
as `unknown`, and a host claims the result between turns (compare-and-set).

Invariants: `EndsOnce` (a finished child stays as it ended: `Tree._set`), `InterruptedSaysWho` (the first stop names
who stopped it: `Child.stop`), `StoppedBeforeStartNeverRuns` (a child stopped while queued ends interrupted without
working), `DeliveredOnce` (at most once, only a settled result). Liveness `EveryResultDelivered` (weak fairness on
the worker, the pool, boot, recovery and delivery; at most `MaxCrashes` crashes).

| Config | Design | Verdict |
|---|---|---|
| `DelegationChild.cfg` | the rewrite: a stop reaches only a registered child; a stop that finds none is refused (the surface says so) | pass |
| `DelegationChildOld_LostStop.cfg` | `main` before 92ede4c93e: a stop landing before the child registered was accepted, found nothing to stop, and the child ran | fail: `StoppedBeforeStartNeverRuns` |
| `DelegationChildNoCas.cfg` | model only: a claim without the ledger's compare-and-set (two hosts on one profile) | fail: `DeliveredOnce` |
| `DelegationChildNoRecover.cfg` | model only: no boot recovery of a dead owner's unit | fail: `EveryResultDelivered` (`fail:property`) |

Not modelled: synchronous delegation (the call joins its children inside the parent's turn), steering, `continue`,
the parent waiting on a person (a result waits for the next turn), a child that ignores its Cancel (the unit records
it interrupted while its thread may still run: `_collect` fabricates the entry and does not wait for it).

The same rules on the real code: `tests/property/test_agent_delegation_delivery.py` (delivery exactly once over the
real ledger with racing claimers on two connections), `tests/integration/test_agent_delegation_control.py` (list,
steer and stop answer as `main`).
