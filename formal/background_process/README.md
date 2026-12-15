# background_process: one end per background process, across its owner dying

`BackgroundProcess.tla` models one background process (`hermes.core.background.Process`, run by
`hermes.tools.exec.processes.Processes`) from the program that started it (A, its parent) to the next program that
opens the conversation (B): the OS process ends by itself or is killed, its pid may be reused, a program dies with
the process still running, `recover` settles rows of dead owners whose process is gone, `claim` + `adopt` take over
rows whose process still runs (same incarnation). Each program has one `Completion` cell per process, set by the
first observer to see the end (reader or poll, kill); its subscriber (`Processes._finished`) writes the receipt,
drops the `processes.json` row, then tells surfaces and the model.

States of the value: Running, then exactly one of Exited (status collected by the parent), Signalled (Hermes
killed it and proved it gone), Lost(exit_unseen) (reattached, ended where nobody could collect it),
Lost(owner_died) (from `recover`).

Invariants: `OneEnd` (everyone told, the receipt included, was told the same end), `EndedMeansGone` (no value says
ended while the process runs), `OneOwner`, `NeverForgotten` (a running process is tracked by a live program or
listed for the next), `EndAlwaysRecorded` (an end with no owner and no row left has a receipt), `ReceiptIsTold`.

| Config | Design | Verdict |
|---|---|---|
| `BackgroundProcess.cfg` | the rewrite (`Completion.set_once`, identity-checked reattach, `recover` writes Lost(owner_died)) | pass |
| `BackgroundProcessOld_Overwrite.cfg` | `main` before b730652c3b: a later observer rewrote the published result (a kill's Signalled became exited 0) | fail: `OneEnd` |
| `BackgroundProcessOld_InventExit.cfg` | `main` before 7550800d8b: a failed start-time check on a re-adopted pid was taken as a collected exit | fail: `EndedMeansGone` |
| `BackgroundProcessOld_SilentRecover.cfg` | `main`'s `recover_from_checkpoint`: a dead owner's row with a gone pid dropped, nothing recorded | fail: `EndAlwaysRecorded` |

Assumptions: start and the first `processes.json` write are one step (a program killed between `backend.start`
and its first checkpoint leaves a process nobody lists, in `main` too); `processes.json` updates are atomic
(`fs.update_json` under its lock). Not modelled: a remote backend that stops answering (`Lost(backend_gone)`),
several processes per program (each row is rewritten by its own owner's checkpoint), a value read on another thread
between `set_once` and the receipt write.

The same rules on the real code: `tests/property/test_tools_exec_completion.py` (observers racing on one
`Completion`), `tests/property/test_tools_exec_owner_death.py` (`recover` over real dead and live pids),
`tests/property/test_core_background_value.py` (receipt fields round-trip), `tests/e2e/test_rpc_process_restart.py`
(a process outlives a backend crash: listed again, said so, stoppable).
