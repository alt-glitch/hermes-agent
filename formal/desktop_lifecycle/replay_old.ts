// Replays the desktop_lifecycle counterexamples on the REAL baseline code (770108ef16).
//
//   bun --no-install formal/desktop_lifecycle/replay_old.ts
//
// Electron cannot run here, so the replay drives the smallest real units that hold each decision:
//  - real modules imported from apps/desktop/electron/ (singleton-lock, stable-bundle-guard,
//    local-gateway, default-plugins-preflight, local-backend-lifecycle, backend-connection-state,
//    backend-ownership, quit-teardown, quit-guard, ssh-teardown);
//  - real source text of functions that live in modules that cannot load outside Electron
//    (bundle-launch-handoff.ts:acquirePrimaryOrSecondaryLock and the main.ts quit path), cut out of
//    the baseline file by unique start/end markers, type-stripped with Bun.Transpiler and evaluated
//    against named stubs for Electron (`app`, `ipcMain`, `BrowserWindow`, `dialog`) and for the
//    collaborators that only touch windows, logs or Windows; every other free name is a no-op.
// True externals: Chromium's ProcessSingleton (stubbed with the symlink + kill(pid, 0) behaviour
// singleton-lock.ts documents for #78101), the `hermes` CLI (a shell script that stands for
// `hermes gateway ensure`), and the SSH processes. Each interleaving is driven step by step in the
// order of the TLC trace: two real launch processes paused at hooks on the exact fs calls, and a
// real desktop process whose app exits for real while its child runs on.
// Scratch: $REPLAY_TMP, else /home/dev/workspaces/_refs/tmp/formal/desktop_lifecycle/replay-<pid>.
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const BASE = process.env.HERMES_BASELINE ?? '/home/dev/workspaces/_refs/hermes-baseline'
const E = `${BASE}/apps/desktop/electron`
const SELF = new URL(import.meta.url).pathname
const ORIG = {
  readlinkSync: fs.readlinkSync,
  readFileSync: fs.readFileSync,
  unlinkSync: fs.unlinkSync,
  symlinkSync: fs.symlinkSync,
}

// ---- shared helpers -----------------------------------------------------------------------
const sources = new Map<string, string>()
function piece(file: string, start: string, ...ends: string[]) {
  if (!sources.has(file)) sources.set(file, ORIG.readFileSync(file, 'utf8') as string)
  const text = sources.get(file)!
  const i = text.indexOf(start)
  if (i < 0 || text.indexOf(start, i + 1) >= 0) throw new Error(`marker missing or not unique: ${start}`)
  let j = i
  for (const mid of ends.slice(0, -1)) {
    j = text.indexOf(mid, j)
    if (j < 0) throw new Error(`marker missing: ${mid}`)
  }
  const last = ends[ends.length - 1]
  const k = text.indexOf(last, j)
  if (k < 0) throw new Error(`end marker missing after ${start}`)
  const code = text.slice(i, k + last.length)
  const from = text.slice(0, i).split('\n').length
  return { code, from, to: from + code.replace(/\n$/, '').split('\n').length - 1, file: path.relative(BASE, file) }
}

const UNIVERSAL: any = new Proxy(function () {}, {
  get: (_t, k) => (k === 'then' ? undefined : k === Symbol.toPrimitive ? () => '' : UNIVERSAL),
  apply: () => UNIVERSAL,
  construct: () => UNIVERSAL,
})

// A `with` scope: named stubs first, then any free name that is not a global becomes UNIVERSAL.
function scopeOf(named: Record<string, any>) {
  const store: Record<string, any> = { ...named }
  return new Proxy(store, {
    has: (_t, k) => typeof k === 'string' && (k in store || !(k in globalThis)),
    get: (_t, k) => (k === Symbol.unscopables ? undefined : k in store ? store[k as string] : UNIVERSAL),
    set: (_t, k, v) => {
      store[k as string] = v
      return true
    },
  })
}

function evaluate(pieces: ReturnType<typeof piece>[], named: Record<string, any>, ret: string) {
  const t = new Bun.Transpiler({ loader: 'ts' })
  const js = pieces.map((p) => t.transformSync(p.code.replace(/^export /, ''))).join('\n')
  return new Function('scope', `with (scope) {\n${js}\nreturn ${ret}\n}`)(scopeOf(named))
}

const read = (p: string) => {
  try {
    return ORIG.readFileSync(p, 'utf8') as string
  } catch {
    return ''
  }
}
const write = (p: string, s: string) => fs.writeFileSync(p, s)
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
async function until<T>(f: () => T | undefined | null | false, ms: number, what: string): Promise<T> {
  const end = Date.now() + ms
  for (;;) {
    const v = f()
    if (v) return v as T
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`)
    await sleep(5)
  }
}
const procState = (pid: number) => {
  const s = read(`/proc/${pid}/stat`)
  return s ? s.slice(s.lastIndexOf(')') + 2).split(' ')[0] : null
}
// The machine's hostname stays out of the printed trace.
const mask = (s: string) => s.split(`${os.hostname()}-`).join('<host>-')
const lines = (ps: { from: number; to: number }[]) => ps.map((p) => `main.ts:${p.from === p.to ? p.from : `${p.from}-${p.to}`}`).join(', ')
const alive = (pid: number) => {
  const st = procState(pid)
  return st !== null && st !== 'Z'
}

// ---- role: one desktop launch, paused at each step of acquirePrimaryOrSecondaryLock ---------
async function launch(name: string, dir: string) {
  const userData = `${dir}/userData`
  const lockPath = `${userData}/SingletonLock`
  let k = 0
  const hook = (action: string) => {
    k += 1
    write(`${dir}/at-${name}`, `${k} ${action}`)
    while (read(`${dir}/go-${name}`) !== String(k)) Bun.sleepSync(2)
  }
  const effect = (s: string) => write(`${dir}/eff-${name}`, `${k} ${s}`)

  const { removeStaleSingletonLock, parseProcStateField } = await import(`${E}/singleton-lock.ts`)
  const { isStableBundledDesktop } = await import(`${E}/stable-bundle-guard.ts`)

  // Hooks on the exact fs calls removeStaleSingletonLock makes (singleton-lock.ts:115, 81, 132).
  ;(fs as any).readlinkSync = (p: any, ...a: any[]) => {
    if (String(p) !== lockPath) return (ORIG.readlinkSync as any)(p, ...a)
    hook('ReadLock')
    const r = (ORIG.readlinkSync as any)(p, ...a)
    effect(`fs.readlinkSync(SingletonLock) -> ${r}`)
    return r
  }
  ;(fs as any).readFileSync = (p: any, ...a: any[]) => {
    if (!/^\/proc\/\d+\/stat$/.test(String(p))) return (ORIG.readFileSync as any)(p, ...a)
    hook('CheckOwner')
    const r = (ORIG.readFileSync as any)(p, ...a)
    effect(`readLinuxProcState: ${p} state ${parseProcStateField(String(r))} -> isStaleSingletonLockOwner`)
    return r
  }
  ;(fs as any).unlinkSync = (p: any, ...a: any[]) => {
    if (String(p) !== lockPath) return (ORIG.unlinkSync as any)(p, ...a)
    hook('UnlinkLock')
    let names = 'nothing'
    try {
      names = ORIG.readlinkSync(lockPath) as string
    } catch {}
    const r = (ORIG.unlinkSync as any)(p, ...a)
    effect(`fs.unlinkSync(SingletonLock) removed the link naming ${names}`)
    return r
  }

  // Chromium's ProcessSingleton (the external): symlink <host>-<pid>; on EEXIST refuse while the
  // owner answers kill(pid, 0), which a zombie does (#78101); a truly dead owner is replaced.
  let calls = 0
  const requestSingleInstanceLock = () => {
    calls += 1
    hook(calls === 1 ? 'ChromiumRequest' : 'ChromiumRetry')
    const content = `${os.hostname()}-${process.pid}`
    const take = () => {
      ORIG.symlinkSync(content, lockPath)
      effect(`requestSingleInstanceLock() -> true (SingletonLock -> ${content})`)
      return true
    }
    try {
      return take()
    } catch (e: any) {
      if (e.code !== 'EEXIST') throw e
    }
    const target = ORIG.readlinkSync(lockPath) as string
    const pid = Number(target.slice(target.lastIndexOf('-') + 1))
    try {
      process.kill(pid, 0)
    } catch {
      ORIG.unlinkSync(lockPath)
      return take()
    }
    effect(`requestSingleInstanceLock() -> false (SingletonLock -> ${target}, kill(${pid}, 0) succeeds)`)
    return false
  }

  let exitCalled = false
  const app = {
    requestSingleInstanceLock,
    getPath: () => userData,
    getVersion: () => '0.0.0',
    isPackaged: false,
    exit: () => {
      exitCalled = true
    },
  }
  const p = piece(`${E}/bundle-launch-handoff.ts`, 'export function acquirePrimaryOrSecondaryLock(', '\n}\n')
  const acquire = evaluate(
    [p],
    {
      removeStaleSingletonLock,
      isStableBundledDesktop,
      shouldAttemptSecondaryBundleHandoff: () => {
        throw new Error('not a Stable bundle: unreachable')
      },
    },
    'acquirePrimaryOrSecondaryLock',
  )
  const saved = console.error
  console.error = () => {}
  const result = acquire({ app, installStamp: null, env: {}, argv: [] })
  console.error = saved
  write(`${dir}/done-${name}`, JSON.stringify({ ...result, exitCalled, pid: process.pid, evaluated: `${p.file}:${p.from}-${p.to}` }))
  if (exitCalled) process.exit(0)
  while (!fs.existsSync(`${dir}/quit`)) Bun.sleepSync(10)
  process.exit(0)
}

// ---- conductor: OneAppInstance ------------------------------------------------------------
const INSTANCE_TRACE: [string, string][] = [
  ['A', 'ChromiumRequest'], ['B', 'ChromiumRequest'], ['A', 'ReadLock'], ['A', 'CheckOwner'],
  ['B', 'ReadLock'], ['B', 'CheckOwner'], ['A', 'UnlinkLock'], ['A', 'ChromiumRetry'],
  ['B', 'UnlinkLock'], ['B', 'ChromiumRetry'],
]

async function replayInstance(root: string): Promise<boolean> {
  const dir = `${root}/instance`
  fs.mkdirSync(`${dir}/userData`, { recursive: true })
  console.log('OneAppInstance (AppInstanceOld, chart-old-instance):')
  // A zombie: a child that exited and that its parent never reaps.
  const helper = spawn('python3', ['-I', '-c', 'import os,time\npid=os.fork()\nif pid==0: os._exit(0)\nprint(pid,flush=True)\ntime.sleep(60)'], {
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const kids: ReturnType<typeof spawn>[] = [helper]
  try {
    let out = ''
    helper.stdout!.on('data', (d) => (out += d))
    const zpid = Number(await until(() => out.trim(), 5000, 'the zombie helper'))
    await until(() => procState(zpid) === 'Z', 5000, 'the zombie')
    fs.symlinkSync(`${os.hostname()}-${zpid}`, `${dir}/userData/SingletonLock`)
    console.log(`  0. an earlier Hermes left SingletonLock -> <host>-${zpid}; /proc/${zpid}/stat state Z (unreaped)`)
    for (const n of ['A', 'B']) kids.push(spawn(process.execPath, ['--no-install', SELF, '--launch', n, dir], { stdio: 'inherit' }))
    const seen: Record<string, number> = { A: 0, B: 0 }
    let i = 0
    for (const [n, action] of INSTANCE_TRACE) {
      i += 1
      const k = seen[n] + 1
      await until(() => read(`${dir}/at-${n}`) === `${k} ${action}`, 15000, `${n} at ${action}`)
      write(`${dir}/go-${n}`, String(k))
      seen[n] = k
      const eff = await until(() => {
        const e = read(`${dir}/eff-${n}`)
        return e.startsWith(`${k} `) && e.slice(String(k).length + 1)
      }, 5000, `${n} ${action} effect`)
      console.log(`  ${i}. ${n} ${action}: ${mask(eff)}`)
    }
    const done = await Promise.all(['A', 'B'].map((n) => until(() => read(`${dir}/done-${n}`), 5000, `${n} result`).then(JSON.parse)))
    const [a, b] = done
    console.log(`     evaluated ${a.evaluated} verbatim with the real removeStaleSingletonLock and isStableBundledDesktop`)
    console.log(`     A (pid ${a.pid}): isPrimaryInstance=${a.isPrimaryInstance}, running=${alive(a.pid)}; B (pid ${b.pid}): isPrimaryInstance=${b.isPrimaryInstance}, running=${alive(b.pid)}`)
    console.log(`     SingletonLock now -> ${mask(String(ORIG.readlinkSync(`${dir}/userData/SingletonLock`)))}`)
    return a.isPrimaryInstance && b.isPrimaryInstance && alive(a.pid) && alive(b.pid)
  } finally {
    write(`${dir}/quit`, '1')
    await sleep(100)
    for (const c of kids) c.kill()
  }
}

// ---- role: the desktop main process for the quit replays ---------------------------------
async function desktop(scenario: string, dir: string) {
  const say = (s: string) => console.log(`  ${s}`)
  const { createBackendConnectionState } = await import(`${E}/backend-connection-state.ts`)
  const { createLocalBackendLifecycle, waitForTeardown } = await import(`${E}/local-backend-lifecycle.ts`)
  const { createBackendShutdownCoordinator } = await import(`${E}/backend-ownership.ts`)
  const { createQuitTeardownCoordinator, backendQuitNeedsWait, backendTeardownOptions } = await import(`${E}/quit-teardown.ts`)
  const { mergeActiveWork, normalizeActiveWork, quitPromptFor } = await import(`${E}/quit-guard.ts`)
  const { createSshTeardownTracker } = await import(`${E}/ssh-teardown.ts`)
  const { createPreflightGatewayRunner } = await import(`${E}/default-plugins-preflight.ts`)
  const { runGatewayEnsure, ensureLocalGateway } = await import(`${E}/local-gateway.ts`)

  const M = `${E}/main.ts`
  const pieces = [
    piece(M, 'const SKIP_QUIT_CONFIRM =', '\n'),
    piece(M, 'let isQuittingForHandoff = false', '\n'),
    piece(M, 'let quitPromptOpen = false', 'let quitConfirmedWithActiveWork = false', '\n'),
    piece(M, 'const backendConnectionState = createBackendConnectionState', '\n'),
    piece(M, 'const localBackendLifecycle = createLocalBackendLifecycle', '\n})\n'),
    piece(M, 'function resetHermesConnectionState(', 'async function teardownPrimaryBackendAndWait(', '\n}\n'),
    piece(M, 'async function stopAllPoolBackends()', '\n}\n'),
    piece(M, 'const backendShutdown = createBackendShutdownCoordinator(', '\n})\n'),
    piece(M, 'const quitTeardown = createQuitTeardownCoordinator(', '\n'),
    piece(M, 'async function teardownSshForQuit()', '\n}\n'),
    piece(M, 'let appQuitting = false', '\n'),
    piece(M, 'let quitInProgress = false', '\n'),
    piece(M, 'const activeWorkByWebContents = new Map', "ipcMain.on('hermes:active-work'", '\n})\n'),
    piece(M, 'function heldQuitForActiveWork(', '\n}\n'),
    piece(M, "app.on('before-quit', event => {", '\n})\n'),
  ]

  // Electron, as far as the quit path uses it.
  const handlers: Record<string, Function[]> = {}
  const ipc: Record<string, Function> = {}
  let exited = false
  let quits = 0
  const quitLog: string[] = []
  const app = {
    on: (n: string, fn: Function) => (handlers[n] ??= []).push(fn),
    getPath: () => dir,
    // app.quit(): emit before-quit; unless a handler prevents it, Electron exits (will-quit, quit).
    quit: () => {
      quits += 1
      const event = { defaultPrevented: false, preventDefault() { this.defaultPrevented = true } }
      for (const fn of handlers['before-quit'] ?? []) fn(event)
      quitLog.push(`app.quit() #${quits}: before-quit ${event.defaultPrevented ? 'prevented the quit' : 'let it proceed'}`)
      if (!event.defaultPrevented) onExit()
      return event.defaultPrevented
    },
  }
  const ipcMain = { on: (ch: string, fn: Function) => (ipc[ch] = fn), handle: (ch: string, fn: Function) => (ipc[ch] = fn) }
  const win = { isDestroyed: () => false, isVisible: () => true, webContents: {} }
  const BrowserWindow = { getFocusedWindow: () => win, getAllWindows: () => [win], fromWebContents: () => win }
  const dialogs: any[] = []
  let answer: (r: { response: number }) => void = () => {}
  const dialog = {
    showMessageBox: (_parent: unknown, opts: any) => {
      dialogs.push(opts)
      return new Promise((r) => (answer = r))
    },
  }
  const sshTeardowns = createSshTeardownTracker()
  const sshConnections = new Map<string, unknown>()
  let sshGone: () => void = () => {}
  const sshGonePromise = new Promise<void>((r) => (sshGone = r))
  const events: string[] = []

  const S = evaluate(pieces, {
    app, ipcMain, BrowserWindow, dialog,
    createBackendConnectionState, createLocalBackendLifecycle, waitForTeardown, createBackendShutdownCoordinator,
    createQuitTeardownCoordinator, backendQuitNeedsWait, backendTeardownOptions, mergeActiveWork, normalizeActiveWork, quitPromptFor,
    IS_WINDOWS: false, IS_MAC: false,
    backendPool: new Map(), sshConnections, sshTeardowns,
    managedConnectionUpdates: new Map(), managedConnectionRecoveries: new Map(),
    managedUpdateQuitWait: null, managedUpdateQuitWaitDone: false,
    sshBootstrapCoordinator: { shutdown: () => events.push('SSH coordinator sealed'), promises: () => [], forceCleanupAll: async () => {} },
    // The SSH processes (ControlMaster, remote serve) are the external: their teardown takes as long as the replay says.
    teardownSshConnection: () => sshTeardowns.track({ close: async () => {} }, () => sshGonePromise),
    minimizeToTray: { status: () => ({ available: false }), restore() {}, beginQuit() {} },
    quitStopsBackendWork: () => false, // the local gateway is attached, not owned (quit-guard.ts header)
    bootstrapAbortController: null, desktopLogFlushTimer: null, hudWindow: null, firstRunSetupGate: null,
    windowsSandboxFallbackSticky: true, linuxGpuFallbackSticky: true, writeSandboxMarker() {}, clearLinuxGpuBootMarker() {},
    terminalIpc: { disposeAllTerminalSessions: () => events.push('terminals disposed') },
    collectOwnedBackendChildren: () => [], windowsCloseStopOwnedBackends: () => null, reapInstallRootedStragglers() {},
    stopBackendChildImpl() {}, waitForBackendExit: async () => {}, forceKillProcessTree() {},
    createStreamThrottle: () => ({ update() {}, setVoiceActive() {} }), registerStreamWorkClock() {},
    linuxOzoneBackend: () => 'x11', applyKeepAwake() {}, rememberLog: (l: string) => events.push(l),
  }, '{ backendConnectionState, localBackendLifecycle, backendShutdown, quitTeardown, flags: () => ({ appQuitting, quitInProgress, quitPromptOpen, quitConfirmedWithActiveWork }) }')
  say(`(evaluated verbatim: ${lines(pieces)})`)

  let quitStart = 0
  let ensurePid = 0
  function onExit() {
    exited = true
    write(`${dir}/exit-ms`, String(Date.now()))
    if (scenario !== 'orphan') return
    say(`   ${quitLog.at(-1)} ${Date.now() - quitStart} ms later (the coordinator's final quit after backendShutdown settled)`)
    say(`   the app process exits (pid ${process.pid}); ensure client pid ${ensurePid} running=${alive(ensurePid)}, in no registry the quit drained`)
    process.exit(0)
  }

  // The `hermes` CLI stand-in: `gateway ensure` records its pid, takes 2 s to start the gateway,
  // then prints the protocol verdict ensureLocalGateway expects.
  const stub = `${dir}/hermes`
  write(stub, `#!/bin/sh
echo $$ > "$STUB_DIR/ensure.pid"
sleep 2
date +%s%3N > "$STUB_DIR/gateway-started"
sleep 0.3
printf '{"state":"ready","reason_code":"","client_code_sha":"x","endpoint":{"api_origin":"http://127.0.0.1:9/","runtime_protocol":1,"instance_id":"i","profile_id":"p","capabilities":["session-authority-v1"],"code_sha":"x"}}\\n'
`)
  fs.chmodSync(stub, 0o755)
  const preflight = createPreflightGatewayRunner({
    hermesHome: dir, resolveCwd: () => dir, buildSpawnEnv: (env: any) => env,
    buildParentEnv: () => ({ PATH: process.env.PATH, STUB_DIR: dir }),
    runEnsure: runGatewayEnsure, log: (l: string) => events.push(l), getSignal: () => S.localBackendLifecycle.signal,
    // The default-plugins preflight child is not on this path: report it settled.
    runPreflight: async () => ({ skipped: false, exitCode: 0, timedOut: false, aborted: false, elapsedMs: 0, payload: null, error: null, logLine: null }),
  })
  const backend = { command: stub, args: ['--profile', 'default', 'gateway', 'ensure', '--json'], env: {}, shell: false }
  const flags = () => {
    const f = S.flags()
    return `appQuitting=${f.appQuitting} quitInProgress=${f.quitInProgress} quitPromptOpen=${f.quitPromptOpen}`
  }

  if (scenario === 'orphan') {
    // 1. DialSpawnsEnsure: what startHermes does around its dial (main.ts:11109, 11239, 11351).
    const attempt = S.backendConnectionState.startAttempt()
    const dial = (async () => ensureLocalGateway(await preflight.prepare(backend, 'default')))()
    dial.catch(() => {})
    S.backendConnectionState.setPromise(attempt, dial)
    ensurePid = Number(await until(() => read(`${dir}/ensure.pid`).trim(), 5000, 'the ensure client'))
    say(`1. DialSpawnsEnsure: preflightGateway.prepare -> ensureLocalGateway -> runGatewayEnsure spawned \`hermes --profile default gateway ensure --json\` (pid ${ensurePid}); localBackendLifecycle.hasPending()=${S.localBackendLifecycle.hasPending()}, pending connection=${S.backendConnectionState.getPendingPromise() !== null}`)
    // 2. UserQuits: before-quit holds the quit for the pending connection, backendShutdown settles at once, the re-entry exits.
    quitStart = Date.now()
    app.quit()
    say(`2. UserQuits: ${quitLog[0]} (backendQuitNeedsWait: a connection is pending); ${flags()}; lifecycle signal aborted=${S.localBackendLifecycle.signal.aborted}`)
    await sleep(1000)
    throw new Error('the quit did not finish within 1 s')
  }

  // scenario === 'oneway'
  // 1. SshConnects: a profile routed to an SSH remote is up.
  sshConnections.set('ssh:dev@devbox', { ssh: { host: 'devbox' } })
  say('1. SshConnects: sshConnections holds ssh:dev@devbox (ControlMaster + remote serve)')
  // 2. UserQuits
  app.quit()
  say(`2. UserQuits: ${quitLog[0]} (an SSH teardown to wait for); ${flags()}; lifecycle signal aborted=${S.localBackendLifecycle.signal.aborted}; ${events.filter((e) => /sealed|disposed/.test(e)).join(', ')}`)
  // 3. RendererReportsWork
  ipc['hermes:active-work']({ sender: { id: 7, once() {}, off() {}, mainFrame: {} }, senderFrame: {} }, { count: 1, titles: ['Fix the flaky test'] })
  say("3. RendererReportsWork: hermes:active-work {count: 1, titles: ['Fix the flaky test']} from webContents 7")
  // 4. TeardownEndsQuitReenters
  sshGone()
  await until(() => quits >= 2, 10000, 'the coordinator to re-enter app.quit()')
  await sleep(10)
  const d = dialogs[0]
  say(`4. TeardownEndsQuitReenters: SSH teardown settled; quitTeardown called app.quit() again: ${quitLog[1]}`)
  say(`   heldQuitForActiveWork showed "${d?.message}" [${d?.buttons?.join(' | ')}]; ${flags()}; exited=${exited}`)
  // 5. UserKeepsRunning (past the end of the TLC trace: what the user is left with)
  answer({ response: 0 })
  await sleep(10)
  let assertMsg = 'no error'
  try {
    S.localBackendLifecycle.assertCanStart()
  } catch (e: any) {
    assertMsg = e.message
  }
  let dialMsg = 'started'
  try {
    await preflight.prepare(backend, 'default')
  } catch (e: any) {
    dialMsg = e.message
  }
  const later = S.quitTeardown.begin([{ run: () => {}, waitForCompletion: true }])
  say(`5. UserKeepsRunning: button 0 ("${d?.buttons?.[0]}"); ${flags()}; app still running=${!exited}`)
  say(`   a reconnect or new chat now: localBackendLifecycle.assertCanStart() -> "${assertMsg}"; preflightGateway.prepare() -> "${dialMsg}"; a later quit's quitTeardown.begin() -> ${later}`)
  const f = S.flags()
  const ok = !exited && f.appQuitting === false && f.quitInProgress === false && S.localBackendLifecycle.signal.aborted && dialMsg !== 'started'
  console.log(`RESULT ${ok ? 1 : 0}`)
  process.exit(0)
}

// ---- conductor: the quit replays ----------------------------------------------------------
function runDesktop(scenario: string, dir: string) {
  fs.mkdirSync(dir, { recursive: true })
  const r = spawnSync(process.execPath, ['--no-install', SELF, '--desktop', scenario, dir], { encoding: 'utf8', timeout: 30000 })
  return { out: `${r.stdout ?? ''}${r.stderr ? `\n  stderr: ${r.stderr.trim()}` : ''}`, status: r.status }
}

async function replayOrphan(root: string): Promise<boolean> {
  const dir = `${root}/orphan`
  console.log('QuitStopsEveryChild (AppQuitOld.cfg, chart-old):')
  const r = runDesktop('orphan', dir)
  process.stdout.write(r.out.endsWith('\n') ? r.out : `${r.out}\n`)
  const exitMs = Number(read(`${dir}/exit-ms`))
  const pid = Number(read(`${dir}/ensure.pid`))
  if (!exitMs || !pid) return false
  const after = Date.now()
  const running = alive(pid)
  console.log(`  3. (after the app process is gone, +${after - exitMs} ms) the ensure client pid ${pid} is ${running ? `still running, state ${procState(pid)}, parent ${read(`/proc/${pid}/stat`).split(') ')[1]?.split(' ')[1]}` : 'gone'}`)
  let started = 0
  try {
    started = Number(await until(() => read(`${dir}/gateway-started`).trim(), 5000, 'the gateway start'))
  } catch {}
  if (started) console.log(`     EnsureStartsGateway: the orphaned client starts the gateway ${started - exitMs} ms after the app exited`)
  if (alive(pid)) process.kill(pid, 'SIGKILL')
  return running && started > exitMs
}

async function replayOneWay(root: string): Promise<boolean> {
  console.log('QuitIsOneWay (AppQuitOld_OneWay.cfg, chart-old-oneway):')
  const r = runDesktop('oneway', `${root}/oneway`)
  const lines = r.out.split('\n')
  process.stdout.write(lines.filter((l) => !l.startsWith('RESULT')).join('\n').replace(/\n*$/, '\n'))
  return lines.some((l) => l === 'RESULT 1')
}

async function conductor() {
  const root = process.env.REPLAY_TMP ?? `/home/dev/workspaces/_refs/tmp/formal/desktop_lifecycle/replay-${process.pid}`
  fs.mkdirSync(root, { recursive: true })
  const results: [string, boolean, string][] = []
  const run = async (name: string, f: () => Promise<boolean>, yes: string, no: string) => {
    let ok = false
    try {
      ok = await f()
    } catch (e: any) {
      console.log(`  error: ${e.message}`)
    }
    results.push([name, ok, ok ? yes : no])
  }
  await run('OneAppInstance', () => replayInstance(root),
    'two launches racing over a zombie-held SingletonLock both come up primary on one user data dir',
    'the second launch did not become a second primary')
  await run('QuitStopsEveryChild', () => replayOrphan(root),
    'the app exited while its `hermes gateway ensure` child ran on and then started the gateway',
    'the ensure client did not outlive the app')
  await run('QuitIsOneWay', () => replayOneWay(root),
    'after the teardown ran, a held re-entered quit and Keep Running leave a running app that refuses every backend start',
    'the app did not return to running after the teardown')
  for (const [name, ok, why] of results) console.log(`${ok ? 'REPRODUCED' : 'NOT REPRODUCED'}: ${name}: ${why}`)
  process.exit(results.every(([, ok]) => ok) ? 0 : 1)
}

const [role, a, b] = process.argv.slice(2)
if (role === '--launch') await launch(a, b)
else if (role === '--desktop') await desktop(a, b)
else await conductor()
