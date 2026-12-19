# gateway_restart: a restart that waits for idle never cuts off running work

`GatewayRestart.tla` models `main`'s restart when idle (`gateway/restart_when_idle.py`, 579565e0e1), which the
rewrite has as `hermes.gateway.process.serve._when_idle`: SIGUSR1, `/restart`, `hermes gateway restart` and
`hermes update` ask for it; the gateway keeps serving, waits until the work it counts is done, closes admission in
the tick that sees idle (3fed600eba), then stops (exit 75) and its successor starts. Work comes from four sources:
`chat` (a platform message's turn, an API server run), `rpc` (a desktop or terminal UI on the gateway's own app
server), `cron` (the scheduler runs a job), `deleg` (a background delegation a turn dispatched; it outlives the
turn). `Counted` is what the idle check counts, `Gated` the sources whose new work waits for the next process once
admission is closed. Invariant `NothingCutOff`: when the process stops for the restart nothing is running.

| Config | Design | Verdict |
|---|---|---|
| `GatewayRestart.cfg` | `main` (its wait counts turns, API runs, cron runs, delegations, process notices: `_awaitable_work_count`, `background_units`) with admission closed at the verdict for every source | pass |
| `GatewayRestartOld_LateClose.cfg` | `main` before 3fed600eba: admission closed one step after the idle verdict; a turn admitted in between was interrupted | fail |
| `GatewayRestartGap_Counted.cfg` | the rewrite at 87288d4c0f: `Runtime.work` counts Live's sessions only (chat and rpc turns), not a running cron job or a background delegation | fail |
| `GatewayRestartGap_Rpc.cfg` | the rewrite at 87288d4c0f with everything counted: `Runtime.closing` gates platform messages only; an rpc send between the verdict and `Live.close` (the shutdown's `notify_stopping` awaits) starts a turn the stop then interrupts | fail |
| `GatewayRestartGap_Next5.cfg` | the gateway workstream's rw/gateway-v1-next5 (7a6612746b, f1a3d0688c): a running cron job is counted and cron claims close at the verdict; a background delegation is not counted and an rpc send is not gated | fail |

`GatewayRestartGap_Counted` reproduced on the real gateway: a job due now runs its turn against the fake model, SIGUSR1
arrives, and the gateway exits at once instead of draining (`_refs/tmp/proofs/restart-cron-repro.diff`, a case for
`tests/integration/test_gateway_restart_when_idle.py`: "the gateway did not wait for the running cron job"). The
next process then settles the run `unknown` and never runs it again. Handed to the gateway workstream with the fix
sketch (plans/gateway-v1.md, "From proofs").

The same rules on the real code: `tests/integration/test_gateway_restart_when_idle.py` (a real `hermes gateway run`:
SIGUSR1 waits for a running chat turn while still serving; `hermes gateway restart` starts the replacement).
