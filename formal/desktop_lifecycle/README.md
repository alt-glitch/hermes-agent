# desktop_lifecycle: one app instance per user data dir, and a quit that is total and one-way

Bug classes: T19 (Electron quit/close/tray/relaunch ordering) and T20 (spawned children outlive
their owner), `notes/bugclasses/desktop-tui-state.md`. The single-instance part is the T19 sub-family
of 1177cfef4c ("clear a stale Linux SingletonLock instead of silently exiting").

Two spec pairs: `AppInstance{Old,New}` (the single-instance lock) and `AppQuit{Old,New}` (quit,
its children and the active-work prompt).

## Invariant

- `OneAppInstance`: at most one live launch is the primary instance that owns the user data dir;
  every other launch hands over to it and exits.
- `QuitStopsEveryChild`: when the app process has quit, no child process it spawned is still
  running (here the `hermes gateway ensure` client and an SSH backend).
- `QuitIsOneWay`: once the quit teardown has begun (backend lifecycle aborted, caches dropped, SSH
  sealed), the app is never back in the running state.
- `NoSpawnAfterQuit`: no child is spawned after the teardown has begun.

## Harm

- `OneAppInstance`: a double click (or the launcher plus autostart) after an earlier Hermes left a
  zombie owner opens two primary apps on one user data dir: both pass all six `isPrimaryInstance`
  guards (`main.ts:844,979,1083,1285,11050,16929`), both write the single-preference files and crash
  markers and dial backends; the user sees two windows of one app fighting over one set of files.
- `QuitStopsEveryChild`: after the app is gone, its `hermes gateway ensure` client keeps running (up
  to the ensure deadline, 60 s or longer while the start progresses) and brings up a gateway the user
  just quit away from; nothing in the app will ever reap it.
- `QuitIsOneWay`: an SSH user quits, a turn starts during the SSH teardown, the re-entered quit asks
  "Hermes is still working on 1 chat." and the user picks Cancel: the window stays open but every
  reconnect, REST call and new chat fails with "Hermes Desktop is quitting." until the user quits
  and relaunches; terminals, HUD and the SSH coordinator are already gone.
- `NoSpawnAfterQuit`: a child started after the teardown would outlive the app the same way; the old
  code already refuses that (it holds).

## Old code ↔ actions

| TLA+ action | Old code | What it does |
|---|---|---|
| `ChromiumRequest` / `ChromiumRetry` | `apps/desktop/electron/bundle-launch-handoff.ts:acquirePrimaryOrSecondaryLock` (207, 216) | `app.requestSingleInstanceLock()`: Chromium symlinks `SingletonLock` -> `<host>-<pid>`, refuses while that pid answers `kill(pid, 0)`, which a zombie does (#78101, `singleton-lock.ts:57-66`) |
| `ReadLock` | `singleton-lock.ts:removeStaleSingletonLock` (109) | `fs.readlinkSync(SingletonLock)`; no link returns null and the launch exits |
| `CheckOwner` | `removeStaleSingletonLock` (115-123), `readLinuxProcState` (77) | parses the pid, reads `/proc/<pid>/stat`: state Z or no entry is stale, anything else is a live owner |
| `UnlinkLock` | `removeStaleSingletonLock` (126) | `fs.unlinkSync(SingletonLock)` by path: removes whatever link is there now |
| `PrimaryCrashes` | (environment) | a primary dies unreaped; its link stays |
| `DialSpawnsEnsure` | `main.ts:startHermes` (11239), `dialPoolBackend` (10775) -> `default-plugins-preflight.ts:createPreflightGatewayRunner.prepare` (612-616) -> `local-gateway.ts:runGatewayEnsure` (26) | raw `spawn` of `hermes gateway ensure`; never `localBackendLifecycle.spawn` (no production caller); refused once the lifecycle signal is aborted (613) |
| `SshConnects` | `main.ts` `sshConnections`, sealed at 17392 | an SSH backend (ControlMaster, remote serve) for a profile routed to SSH |
| `EnsureStartsGateway` / `EnsureAnswers` | `hermes_cli/gateway_runtime.py:ensure_gateway_runtime` (472-610) | no owner: `spawn_unmanaged_gateway`, wait, print the verdict |
| `RendererReportsWork` | `main.ts` `hermes:active-work` (15752-15783) | sets `activeWorkByWebContents[id]` and the global `lastActiveWorkSeen` |
| `UserQuits`, `UserQuitsAnyway` (`BeforeQuit`) | `main.ts` before-quit (17340-17477), `heldQuitForActiveWork` (17231-17290) | guard first; held: `appQuitting = quitInProgress = false` (17343-17349); else teardown via `quitTeardown.begin` (17411) |
| `UserKeepsRunning` | `heldQuitForActiveWork` dialog `.then` (17274-17280) | button 0 closes the prompt, nothing else |
| `TeardownEndsQuitReenters` | `quit-teardown.ts:createQuitTeardownCoordinator` (63-97), `main.ts:teardownSshForQuit` (10952-10962), `backendShutdown` (10920-10940) | when the waited tasks settle: `finished = true`, `app.quit()` again, which runs the guard again |

## Bounds

Two launches and one zombie owner; one profile, one dial, one SSH backend, one quit. No
constants, no constraint. `formal/run.sh desktop_lifecycle`:
`AppQuitOld=fail:QuitStopsEveryChild (88 states); AppQuitOld_OneWay=fail:QuitIsOneWay (76 states);
AppQuitOld_NoSpawn=pass (88 states); AppQuitNew=pass (116 states); AppInstanceOld=fail:OneAppInstance
(89 states); AppInstanceNew=pass (43 states)`, 3 s. End states have labeled no-ops (`AppGone`,
`AllSettled`), so deadlock checking stays on.

## Left out

- Invariant (c), ensure idempotence, holds in the old code and is not modeled: the gateway owner
  takes a kernel `flock` on `gateway.lock` (`gateway/runtime_ownership.py:175-210`), so two racing
  `gateway ensure` clients leave one owner (`hermes_cli/gateway_runtime.py:584`); Electron coalesces
  the primary dial (`main.ts:11089-11093`) and sets the pool entry with no await between get and
  set (`main.ts:9879-9899`). A cached descriptor can name a dead gateway, but the first ticket mint
  on it forgets it and re-ensures once (`local-gateway.ts:292-307`).
- Invariant (d), onboarding at most once: checked, no counterexample found. The first-run gate keeps
  one waiter (`first-run-setup-gate.ts:74-101`), `onboarding.start` runs under
  `_onboarding_start_lock` (`tui_gateway/methods_onboarding.py:178, 227`), and `_claim_before_run`
  writes `onboarding.run: true` before the claim so a crash reopens onboarding. Suspected, not
  verified: `dialPoolBackend` calls `ensureRuntime` (`main.ts:10776`) without the first-run gate, so
  a pool dial on a machine with no runtime could start the installer while the primary waits.
- The managed-update quit wait (17368-17385): a held re-entry there resets the flags too, but only
  the tray mode and lag watchdog were stopped before it. Windows-only teardown (`collectOwnedBackendChildren`,
  the straggler reap), `exitAfterBackendShutdown` relaunches (same `backendShutdown`, same orphan),
  window close and `window-all-closed` paths, the deep-link queue.
- A PTY spawned after quit: `hermes:terminal:start` awaits an SSH target (`terminal-ipc.ts:369-401`,
  `connection-apply.ts:49-63`) and spawns after `disposeAllTerminalSessions` if that dial resolves
  first; narrow, not modeled.
- Per-window active work: one merged value; T19's suspected `lastActiveWorkSeen` overwrite
  (`main.ts:15713, 15776`) is not modeled. Chromium's own lock internals (socket, cookie).

## Old design counterexample

TLC: `Invariant OneAppInstance is violated` (10 steps), `Invariant QuitStopsEveryChild is violated`
(2 steps), `Invariant QuitIsOneWay is violated` (4 steps). Shortest paths from
`chart-old-instance/report.md`, `chart-old/report.md`, `chart-old-oneway/report.md`:

OneAppInstance (`SingletonLock` names zombie Z):
1. A: `requestSingleInstanceLock()` is refused (Z answers `kill(pid, 0)`).
2. B: refused the same way.
3. A: `removeStaleSingletonLock` reads the link: Z.
4. A: `/proc/Z/stat` says Z: stale.
5. B: reads the link: Z.
6. B: stale.
7. A: unlinks `SingletonLock`.
8. A: retries `requestSingleInstanceLock()`: creates `SingletonLock -> A`; A is primary.
9. B: unlinks `SingletonLock`, which now names A.
10. B: retries: creates `SingletonLock -> B`; B is primary too.

QuitStopsEveryChild:
1. A dial spawns `hermes gateway ensure` (not in any registry).
2. The user quits: `begin()` holds the quit for the pending connection, `backendShutdown` settles at
   once (it waits on no process), the coordinator calls `app.quit()` again and the app exits while
   the client runs.

QuitIsOneWay:
1. An SSH backend connects.
2. The user quits: `backendShutdown` runs, `begin()` holds the quit for the SSH teardown.
3. A renderer reports a live turn (`hermes:active-work {count: 1}`).
4. The SSH teardown settles; the re-entered `app.quit()` meets `heldQuitForActiveWork`, which shows
   the prompt, and the handler sets `appQuitting = quitInProgress = false`: running again, torn down.

## Replay on the real old code

```
bun --no-install formal/desktop_lifecycle/replay_old.ts
```

Scratch goes to `$REPLAY_TMP` (default `/home/dev/workspaces/_refs/tmp/formal/desktop_lifecycle/replay-<pid>`).
Real modules from `apps/desktop/electron/`: `singleton-lock`, `stable-bundle-guard`, `local-gateway`,
`default-plugins-preflight`, `local-backend-lifecycle`, `backend-connection-state`,
`backend-ownership`, `quit-teardown`, `quit-guard`, `ssh-teardown`. Code that lives in modules that
cannot load outside Electron is cut out of the baseline file by unique markers and evaluated verbatim
(type-stripped): `bundle-launch-handoff.ts:198-257` and `main.ts` 1374, 3620, 3625-3626, 1839,
1841-1853, 9647-9688, 10874-10876, 10920-10940, 10942, 10952-10962, 11858, 11860, 15704-15783,
17231-17290, 17340-17477. Stubbed: Electron's `app`/`ipcMain`/`BrowserWindow`/`dialog`; Chromium's
ProcessSingleton (symlink plus `kill(pid, 0)`, the behaviour `singleton-lock.ts` documents); the
`hermes` CLI (a shell script that records its pid, starts "the gateway" after 2 s, prints a `ready`
verdict); the SSH processes; the default-plugins preflight (reported settled); helpers that only
touch windows, logs or Windows are no-ops. Interleavings: two real launch processes paused by hooks
on the exact `fs.readlinkSync`/`/proc` read/`fs.unlinkSync` calls and on each lock request, stepped
in the TLC order; a real zombie (an unreaped child of a helper process); a real desktop process
whose app exits for real while its child runs on. Output (hostname masked):

```
OneAppInstance (AppInstanceOld, chart-old-instance):
  0. an earlier Hermes left SingletonLock -> <host>-2133617; /proc/2133617/stat state Z (unreaped)
  1. A ChromiumRequest: requestSingleInstanceLock() -> false (SingletonLock -> <host>-2133617, kill(2133617, 0) succeeds)
  2. B ChromiumRequest: requestSingleInstanceLock() -> false (SingletonLock -> <host>-2133617, kill(2133617, 0) succeeds)
  3. A ReadLock: fs.readlinkSync(SingletonLock) -> <host>-2133617
  4. A CheckOwner: readLinuxProcState: /proc/2133617/stat state Z -> isStaleSingletonLockOwner
  5. B ReadLock: fs.readlinkSync(SingletonLock) -> <host>-2133617
  6. B CheckOwner: readLinuxProcState: /proc/2133617/stat state Z -> isStaleSingletonLockOwner
  7. A UnlinkLock: fs.unlinkSync(SingletonLock) removed the link naming <host>-2133617
  8. A ChromiumRetry: requestSingleInstanceLock() -> true (SingletonLock -> <host>-2133638)
  9. B UnlinkLock: fs.unlinkSync(SingletonLock) removed the link naming <host>-2133638
  10. B ChromiumRetry: requestSingleInstanceLock() -> true (SingletonLock -> <host>-2133639)
     A (pid 2133638): isPrimaryInstance=true, running=true; B (pid 2133639): isPrimaryInstance=true, running=true
QuitStopsEveryChild (AppQuitOld.cfg, chart-old):
  1. DialSpawnsEnsure: preflightGateway.prepare -> ensureLocalGateway -> runGatewayEnsure spawned `hermes --profile default gateway ensure --json` (pid 2133674); localBackendLifecycle.hasPending()=false, pending connection=true
  2. UserQuits: app.quit() #1: before-quit prevented the quit (backendQuitNeedsWait: a connection is pending); appQuitting=true quitInProgress=true quitPromptOpen=false; lifecycle signal aborted=true
     app.quit() #2: before-quit let it proceed 1 ms later (the coordinator's final quit after backendShutdown settled)
     the app process exits (pid 2133666); ensure client pid 2133674 running=true, in no registry the quit drained
  3. (after the app process is gone, +6 ms) the ensure client pid 2133674 is still running, state S, parent 257
     EnsureStartsGateway: the orphaned client starts the gateway 1996 ms after the app exited
QuitIsOneWay (AppQuitOld_OneWay.cfg, chart-old-oneway):
  1. SshConnects: sshConnections holds ssh:dev@devbox (ControlMaster + remote serve)
  2. UserQuits: app.quit() #1: before-quit prevented the quit (an SSH teardown to wait for); appQuitting=true quitInProgress=true quitPromptOpen=false; lifecycle signal aborted=true; SSH coordinator sealed, terminals disposed
  3. RendererReportsWork: hermes:active-work {count: 1, titles: ['Fix the flaky test']} from webContents 7
  4. TeardownEndsQuitReenters: SSH teardown settled; quitTeardown called app.quit() again: app.quit() #2: before-quit prevented the quit
     heldQuitForActiveWork showed "Hermes is still working on 1 chat." [Cancel | Quit]; appQuitting=false quitInProgress=false quitPromptOpen=true; exited=false
  5. UserKeepsRunning: button 0 ("Cancel"); appQuitting=false quitInProgress=false quitPromptOpen=false; app still running=true
     a reconnect or new chat now: localBackendLifecycle.assertCanStart() -> "Hermes Desktop is quitting."; preflightGateway.prepare() -> "Hermes Desktop is quitting."; a later quit's quitTeardown.begin() -> false
REPRODUCED: OneAppInstance: two launches racing over a zombie-held SingletonLock both come up primary on one user data dir
REPRODUCED: QuitStopsEveryChild: the app exited while its `hermes gateway ensure` child ran on and then started the gateway
REPRODUCED: QuitIsOneWay: after the teardown ran, a held re-entered quit and Keep Running leave a running app that refuses every backend start
```

Verdict: all three reproduced on the real code (about 2.5 s). Reach: `OneAppInstance` needs a
zombie-held lock (the #78101 case the stale break exists for) and two launches inside the
read-to-unlink window; `QuitIsOneWay` needs an SSH backend (the only teardown that takes long
enough for a renderer message to land; bd54e94d97's message names the same held re-entry) and a turn
that starts during it. Step 5 of `QuitIsOneWay` goes past the TLC trace to show what the user is
left with. The Chromium stub is the documented behaviour, not Chromium itself.

## Design rule

- One instance: the primary holds a kernel-released exclusive lock for its whole life, taken before
  anything else, and the stale `SingletonLock` break runs only while holding it. The kernel drops
  such a lock when the holder's last descriptor closes, and a process closes every descriptor
  before it becomes a zombie, so no liveness judgment is ever needed. `AppInstanceNew.tla` adds
  `flock` and `TakeInstanceLock` (the loser is a secondary and hands over its argv); `PrimaryCrashes`
  frees it. This is ARCHITECTURE.md's `hermes.core.fs.FileLock` semantics; Node has no `flock`, so
  the Electron side gets the same semantics from an abstract-namespace Unix socket bound by the
  primary (Linux, the only platform with the stale break), which doubles as the second-instance
  channel.
- Quit: one `AppPhase` value that only moves `running -> quitting -> quit`; the active-work prompt is
  asked only in `running`, and the end of the teardown never asks again. Every spawn site goes
  through one `ChildRegistry.spawn` that refuses unless `running` and records the child before it
  returns; quit drains the registry (SIGTERM, SIGKILL after a grace, wait) and exits only when it is
  empty. `AppQuitNew.tla` encodes this as `StartQuit` (the only move out of running),
  `DialSpawnsEnsure`/`SshConnects` guarded by `phase = "running"` and setting `reg`,
  `QuitStopsEnsure`/`QuitClosesSsh`, and `AppExits` guarded by an empty registry.
- The gateway is not a child: it keeps its own lock on its profile (the `gateway.lock` flock already
  is the `Lease` shape: held by the backend itself, released by the kernel) and outlives the app;
  the app's ensure is one in-flight promise per `ProfileId`.
- ARCHITECTURE.md must add, for layer 5: `apps/desktop` `app/lifecycle.ts` owning the one-way
  `AppPhase` and the `ChildRegistry` (the TypeScript counterpart of `hermes.core.proc`), and the
  instance lock above; the desktop survey's §9 `AppPhase` (`quit-held` after `tearing-down`) must
  not allow returning to `running` once teardown starts.

## New design chart

`chart/chart.mmd` (`AppQuitNew.cfg`, 116 states):

```mermaid
---
title: "Desktop app lifecycle: quit and its children, one instance per user data dir"
---
stateDiagram-v2
  direction LR
  state "At the same time" as all {
    state "App" as r0 {
      s0: Running
      s1: Quitting: teardown runs, quit held
      s2: Quit: the app process is gone
      s3: Asking: keep running or quit
      [*] --> s0
      s0 --> s1: you quit: teardown starts [when Renderer is No turn reported]
      s1 --> s2: the registry is empty: the app exits [when Ensure client is one of Ensure client exited, No ensure client and SSH is not SSH backend up]
      s0 --> s3: you quit, a turn is live: the app asks [when Renderer is A turn is reported]
      s3 --> s0: you choose Keep Running
      s3 --> s1: you choose Quit Anyway: teardown starts
    }
    --
    state "Ensure client" as r1 {
      s4: No ensure client
      s5: registered ensure client starting the gateway
      s6: registered ensure client running, gateway up
      s7: Ensure client exited
      [*] --> s4
      s4 --> s5: a dial spawns #96;hermes gateway ensure#96; [when App is one of Asking: keep running or quit, Running and SSH is not SSH backend closed]
      s5 --> s6: the client starts the gateway
      s5 --> s7: quit stops the registered client [when App is Quitting: teardown runs, quit held]
      s6 --> s7: the client answers and exits
      s6 --> s7: quit stops the registered client [when App is Quitting: teardown runs, quit held]
    }
    --
    state "SSH" as r2 {
      s8: No SSH backend
      s9: SSH backend up
      s10: SSH backend closed
      [*] --> s8
      s8 --> s9: an SSH backend connects [when App is one of Asking: keep running or quit, Running]
      s9 --> s10: quit closes the SSH backend [when App is Quitting: teardown runs, quit held]
    }
    --
    state "Renderer" as r3 {
      s11: No turn reported
      s12: A turn is reported
      [*] --> s11
      s11 --> s12: a renderer reports a live turn [when App is not Quit: the app process is gone]
      s12 --> s11: the turn ends [when App is not Quit: the app process is gone]
    }
  }
```

`chart-instance/chart.mmd` (`AppInstanceNew.cfg`, 43 states, 20 arrows) draws the two launches and
the lock: a launch either takes the FileLock and breaks the stale link alone, or finds it held and
hands over; after a primary crashes the other launch takes over. The view hides only the end-state
no-ops (`AppGone`, `AllSettled`); reading the lock's owner stays inside "refused: owner answers
kill(pid, 0)" in the instance charts.

## Property test

- T19/T20, fast-check `fc.commands` against the rewrite's `app/lifecycle.ts` with a fake spawner:
  commands `dial(profile)`, `sshConnect`, `reportWork(window, n)`, `quit`, `answer(keep | quit)`,
  `teardownSettles`, `childExits(id)`, `childIgnoresSigterm(id)`. After every command: once the
  phase left `running` it never returns; a spawn while not `running` is refused; on `quit` every
  spawned fake child received exactly one stop and none is alive.
- T19, a Linux-only integration test (bun): leave a
  `SingletonLock` naming a real zombie, start N copies of the instance-lock entry point at once,
  assert exactly one reports primary and the rest hand over their argv to it.

## Coverage

Baseline 770108ef16: `apps/desktop/electron/singleton-lock.ts:removeStaleSingletonLock`,
`readLinuxProcState`; `bundle-launch-handoff.ts:acquirePrimaryOrSecondaryLock`;
`main.ts`: before-quit (17340-17477), `heldQuitForActiveWork`, `hermes:active-work`,
`backendShutdown`, `quitTeardown`, `teardownSshForQuit`, `teardownPrimaryBackendAndWait`,
`resetHermesConnectionState`, `stopAllPoolBackends`, `startHermes` (dial and guards),
`dialPoolBackend`; `quit-teardown.ts`; `local-backend-lifecycle.ts`; `backend-connection-state.ts`;
`backend-ownership.ts:createBackendShutdownCoordinator`; `quit-guard.ts`; `ssh-teardown.ts`;
`local-gateway.ts:runGatewayEnsure`, `ensureLocalGateway`; `default-plugins-preflight.ts:createPreflightGatewayRunner`;
`hermes_cli/gateway_runtime.py:ensure_gateway_runtime`; `gateway/runtime_ownership.py:ProfileOwnership.reserve`.

Regenerate (from this directory, `JAVA` and `TLA2TOOLS` as in `formal/run.sh`):

```
../run.sh desktop_lifecycle
rm -rf chart chart-old chart-old-oneway chart-instance chart-old-instance
statechart AppQuitNew.tla --config AppQuitNew.cfg --view view.mjs --out chart
statechart AppQuitOld.tla --config AppQuitOld.cfg --view view.mjs --out chart-old
statechart AppQuitOld.tla --config AppQuitOld_OneWay.cfg --view view.mjs --out chart-old-oneway
statechart AppInstanceNew.tla --config AppInstanceNew.cfg --view view.mjs --out chart-instance
statechart AppInstanceOld.tla --config AppInstanceOld.cfg --view view.mjs --out chart-old-instance
bun --no-install replay_old.ts
```
