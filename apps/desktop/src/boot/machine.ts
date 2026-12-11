/**
 * The window's boot lifecycle, from the first paint to a usable app: connecting to the backend,
 * installing Hermes when it is not there, the failure screen when it would not start. A pure
 * transition function; the driver (`driver.ts`) feeds it main's pushes and the results of the
 * effects it asks for, and runs those effects.
 *
 * Rules that hold by construction:
 * - `ready` is final: once the app was usable, nothing here takes the window back to a boot
 *   screen (a dropped socket later is the shell's business, as in main).
 * - One connect at a time: each carries an attempt number and only the current one's result
 *   is applied.
 * - `not-installed` never reaches the failure screen; it offers the install.
 * - An install's end is whatever main says it is: the pushes and `runtime.install`'s own result
 *   are the same event, so a missed push cannot leave the screen stuck.
 */

import type {
  BackendFailure,
  BackendStatus,
  BackendStep,
  InstallLine,
  InstallStatus,
} from '@hermes/desktop-ipc'

/** The installer's output kept on screen; older lines are dropped first. */
export const MAX_LINES = 2000

/** When this window saw a stage start and end (ms since the epoch), for its elapsed time. */
export interface StageTime {
  readonly started: number
  readonly ended: number | null
}

export interface InstallView {
  readonly status: InstallStatus
  readonly lines: readonly InstallLine[]
  readonly times: Readonly<Record<string, StageTime>>
  readonly cancelling: boolean
}

export type BootState<S> =
  /** `retrying` is the failure on screen while a Retry runs (its button spins). */
  | {
      readonly phase: 'connecting'
      readonly attempt: number
      readonly step: BackendStep | null
      readonly retrying: BackendFailure | null
      /** An update holds the install: main waits before starting the backend (the hold screen). */
      readonly hold: Hold | null
    }
  | { readonly phase: 'not-installed'; readonly attempt: number; readonly failure: BackendFailure }
  | { readonly phase: 'installing'; readonly attempt: number; readonly install: InstallView }
  /** The install failed or was cancelled; the screen keeps its stages and output. */
  | { readonly phase: 'install-ended'; readonly attempt: number; readonly install: InstallView }
  | { readonly phase: 'failed'; readonly attempt: number; readonly failure: BackendFailure }
  | { readonly phase: 'ready'; readonly value: S }

export type Hold = Extract<BackendStatus, { state: 'held' }>['hold']

export type ConnectOutcome<S> =
  | { readonly ok: true; readonly value: S }
  | { readonly ok: false; readonly failure: BackendFailure }

export type BootEvent<S> =
  | { readonly type: 'connect.result'; readonly attempt: number; readonly outcome: ConnectOutcome<S> }
  | { readonly type: 'backend.changed'; readonly status: BackendStatus }
  | { readonly type: 'runtime.changed'; readonly status: InstallStatus; readonly at: number }
  | { readonly type: 'runtime.line'; readonly line: InstallLine }
  | { readonly type: 'install.requested' }
  | { readonly type: 'install.cancel' }
  | { readonly type: 'install.dismissed' }
  | { readonly type: 'retry.requested' }

export type BootEffect =
  /** Ask main for the backend and build the app on it; `clear` first clears main's failure. */
  | { readonly type: 'connect'; readonly attempt: number; readonly clear: boolean }
  | { readonly type: 'install' }
  | { readonly type: 'cancel-install' }

export interface BootTransition<S> {
  readonly state: BootState<S>
  readonly effects: readonly BootEffect[]
}

export const startBoot = <S>(): BootTransition<S> => ({
  state: { phase: 'connecting', attempt: 1, step: null, retrying: null, hold: null },
  effects: [{ type: 'connect', attempt: 1, clear: false }],
})

const same = <S>(state: BootState<S>): BootTransition<S> => ({ state, effects: [] })

/** A new connect attempt, with main's failure cleared first. */
const reconnect = <S>(attempt: number, retrying: BackendFailure | null): BootTransition<S> => ({
  state: { phase: 'connecting', attempt: attempt + 1, step: null, retrying, hold: null },
  effects: [{ type: 'connect', attempt: attempt + 1, clear: true }],
})

const NO_TIMES: Readonly<Record<string, StageTime>> = Object.freeze({})

/** Stamps the stages that started or ended in `status` since the last one this window saw. */
const stamp = (
  times: Readonly<Record<string, StageTime>>,
  status: InstallStatus,
  at: number,
): Readonly<Record<string, StageTime>> => {
  if (status.state === 'idle') return times
  const changed: Record<string, StageTime> = {}
  for (const stage of status.stages) {
    const seen = times[stage.name]
    if (stage.state === 'running' && seen === undefined) changed[stage.name] = { started: at, ended: null }
    else if (stage.state !== 'running' && stage.state !== 'pending' && seen?.ended === null) {
      changed[stage.name] = { started: seen.started, ended: at }
    }
  }
  return Object.keys(changed).length === 0 ? times : { ...times, ...changed }
}

const installing = <S>(
  attempt: number,
  status: InstallStatus,
  install: InstallView | null,
  at: number,
): BootState<S> => ({
  phase: 'installing',
  attempt,
  install: {
    status,
    lines: install?.lines ?? NO_LINES,
    times: stamp(install?.times ?? NO_TIMES, status, at),
    cancelling: false,
  },
})

const NO_LINES: readonly InstallLine[] = Object.freeze([])
const RUNNING: InstallStatus = Object.freeze({ state: 'running', stages: [], current: null })

const installOf = <S>(state: BootState<S>): InstallView | null =>
  state.phase === 'installing' || state.phase === 'install-ended' ? state.install : null

const onConnectResult = <S>(
  state: BootState<S>,
  event: Extract<BootEvent<S>, { type: 'connect.result' }>,
): BootTransition<S> => {
  if (state.phase !== 'connecting' || event.attempt !== state.attempt) return same(state)
  const { outcome } = event
  if (outcome.ok) return same({ phase: 'ready', value: outcome.value })
  const { failure } = outcome
  return failure.kind === 'not-installed'
    ? same({ phase: 'not-installed', attempt: state.attempt, failure })
    : same({ phase: 'failed', attempt: state.attempt, failure })
}

const onRuntime = <S>(state: BootState<S>, status: InstallStatus, at: number): BootTransition<S> => {
  if (state.phase === 'ready') return same(state)
  switch (status.state) {
    case 'idle':
      return same(state)
    case 'running':
      // Another window started it, or this window reloaded while it ran: follow it.
      if (state.phase === 'installing') {
        const times = stamp(state.install.times, status, at)
        return same({ ...state, install: { ...state.install, status, times } })
      }
      return same(installing(state.attempt, status, installOf(state), at))
    case 'done':
      // Main retries the backend by itself once the install is done; join that attempt.
      if (state.phase === 'connecting') return same(state)
      return reconnect(state.attempt, null)
    case 'failed':
    case 'cancelled':
      if (state.phase !== 'installing' && state.phase !== 'install-ended') return same(state)
      return same({
        phase: 'install-ended',
        attempt: state.attempt,
        install: {
          ...state.install,
          status,
          times: stamp(state.install.times, status, at),
          cancelling: false,
        },
      })
  }
}

const onBackend = <S>(state: BootState<S>, status: BackendStatus): BootTransition<S> => {
  if (state.phase === 'connecting') {
    if (status.state === 'held') return same({ ...state, hold: status.hold })
    if (status.state === 'starting') return same({ ...state, step: status.step, hold: null })
    return state.hold === null ? same(state) : same({ ...state, hold: null })
  }
  // The backend came up while a screen waited on the user (an install finished in another
  // window, a terminal install): connect to it.
  if (status.state === 'ready' && state.phase !== 'ready' && state.phase !== 'installing') {
    return reconnect(state.attempt, null)
  }
  return same(state)
}

const onLine = <S>(state: BootState<S>, line: InstallLine): BootTransition<S> => {
  // A failing stage's last lines can land just after its failure: they still belong to the run.
  if (state.phase !== 'installing' && state.phase !== 'install-ended') return same(state)
  const kept =
    state.install.lines.length >= MAX_LINES ? state.install.lines.slice(1 - MAX_LINES) : state.install.lines
  return same({ ...state, install: { ...state.install, lines: [...kept, line] } })
}

export const transition = <S>(state: BootState<S>, event: BootEvent<S>): BootTransition<S> => {
  switch (event.type) {
    case 'connect.result':
      return onConnectResult(state, event)
    case 'backend.changed':
      return onBackend(state, event.status)
    case 'runtime.changed':
      return onRuntime(state, event.status, event.at)
    case 'runtime.line':
      return onLine(state, event.line)
    case 'install.requested':
      // From the offer, after a failed or cancelled install, or as Repair from the failure screen.
      if (state.phase !== 'not-installed' && state.phase !== 'install-ended' && state.phase !== 'failed') {
        return same(state)
      }
      return { state: installing(state.attempt, RUNNING, null, 0), effects: [{ type: 'install' }] }
    case 'install.cancel':
      if (state.phase !== 'installing' || state.install.cancelling) return same(state)
      return {
        state: { ...state, install: { ...state.install, cancelling: true } },
        effects: [{ type: 'cancel-install' }],
      }
    case 'install.dismissed':
      return state.phase === 'install-ended'
        ? same({
            phase: 'not-installed',
            attempt: state.attempt,
            failure: { kind: 'not-installed', message: '', retryable: false },
          })
        : same(state)
    case 'retry.requested':
      return state.phase === 'failed' ? reconnect(state.attempt, state.failure) : same(state)
  }
}
