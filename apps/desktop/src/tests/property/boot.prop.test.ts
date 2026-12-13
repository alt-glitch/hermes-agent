/**
 * T7 at the window's boot: a result of a superseded attempt never overwrites newer state
 * (notes/bugclasses/desktop-tui-state.md; main: 1035610b93 "discard stale-route reauth failures
 * from superseded reconnects"). Plus the boot's own rules: once the app is usable no push takes
 * the window back to a boot screen (main's connecting overlay is "for initial boot only"), a
 * missing install is offered, never shown as a failure, and there is at most one connect and
 * one install in flight.
 *
 * Main's pushes, the effects' results (in any order, stale ones included) and the person's
 * clicks are generated; every step is checked against these rules.
 */

import { describe, expect, test } from 'bun:test'
import type { BackendFailure, BackendStatus, InstallStatus } from '@hermes/desktop-ipc'
import fc from 'fast-check'

import { runBoot } from '../../boot/driver'
import { startBoot, transition, type BootEvent, type BootState } from '../../boot/machine'
import { BackendUnavailable } from '../../boot/driver'

type S = string

const failureKind = fc.constantFrom<BackendFailure['kind']>(
  'not-installed',
  'start-failed',
  'disk-full',
  'timeout',
  'unreachable',
  'cloud-down',
  'host-not-installed',
)
const failure: fc.Arbitrary<BackendFailure> = fc.record({
  kind: failureKind,
  message: fc.constantFrom('', 'exited (1)', 'Permission denied'),
  retryable: fc.boolean(),
})
const backendStatus: fc.Arbitrary<BackendStatus> = fc.oneof(
  fc.constant({ state: 'idle' } as const),
  fc.record({
    state: fc.constant('starting' as const),
    step: fc.constantFrom('locate' as const, 'ensure' as const, 'connect' as const),
    profile: fc.constant('default' as never),
  }),
  fc.record({
    state: fc.constant('ready' as const),
    profile: fc.constant('default' as never),
    target: fc.constant('local' as const),
  }),
  fc.record({ state: fc.constant('failed' as const), profile: fc.constant('default' as never), failure }),
)
const installStatus: fc.Arbitrary<InstallStatus> = fc.oneof(
  fc.constant({ state: 'idle' } as const),
  fc.constant({ state: 'running', stages: [], current: null } as const),
  fc.constant({ state: 'done', stages: [] } as const),
  fc.constant({ state: 'failed', stages: [], stage: null, reason: 'no network' } as const),
  fc.constant({ state: 'cancelled', stages: [] } as const),
)

/** Attempt numbers are drawn near the live ones so stale and current results both occur. */
const event: fc.Arbitrary<BootEvent<S>> = fc.oneof(
  fc.record({
    type: fc.constant('connect.result' as const),
    attempt: fc.integer({ min: 1, max: 6 }),
    outcome: fc.oneof(
      fc.record({ ok: fc.constant(true as const), value: fc.constantFrom('app-1', 'app-2') }),
      fc.record({ ok: fc.constant(false as const), failure }),
    ),
  }),
  fc.record({ type: fc.constant('backend.changed' as const), status: backendStatus }),
  fc.record({ type: fc.constant('runtime.changed' as const), status: installStatus, at: fc.nat(1000) }),
  fc.record({
    type: fc.constant('runtime.line' as const),
    line: fc.record({ stage: fc.constant(null), stream: fc.constant('stdout' as const), line: fc.string() }),
  }),
  fc.constant({ type: 'install.requested' } as const),
  fc.constant({ type: 'install.cancel' } as const),
  fc.constant({ type: 'install.dismissed' } as const),
  fc.constant({ type: 'retry.requested' } as const),
)

const attemptOf = (state: BootState<S>): number | null => (state.phase === 'ready' ? null : state.attempt)

describe('boot machine (T7)', () => {
  test('stale results are ignored, ready is final, one connect and one install at a time', () => {
    fc.assert(
      fc.property(fc.array(event, { maxLength: 60 }), events => {
        let state = startBoot<S>().state
        let lastConnect = 1
        for (const next of events) {
          const before = state
          const { state: after, effects } = transition(before, next)
          if (before.phase === 'ready') expect(after).toBe(before)
          if (next.type === 'connect.result') {
            const current = before.phase === 'connecting' && next.attempt === before.attempt
            if (!current) expect(after).toBe(before)
            if (current && !next.outcome.ok && next.outcome.failure.kind === 'not-installed') {
              expect(after.phase).toBe('not-installed')
            }
          }
          expect(after.phase === 'failed' && after.failure.kind === 'not-installed').toBe(false)
          for (const effect of effects) {
            if (effect.type === 'connect') {
              expect(before.phase).not.toBe('connecting')
              expect(effect.attempt).toBe(lastConnect + 1)
              expect(attemptOf(after)).toBe(effect.attempt)
              lastConnect = effect.attempt
            }
            if (effect.type === 'install') expect(before.phase).not.toBe('installing')
          }
          state = after
        }
      }),
      { numRuns: 2000 },
    )
  })

  test('a fixed case: a retry whose first attempt answers late keeps the second answer', () => {
    let state = startBoot<S>().state
    const step = (next: BootEvent<S>) => (state = transition(state, next).state)
    step({
      type: 'connect.result',
      attempt: 1,
      outcome: { ok: false, failure: { kind: 'timeout', message: '', retryable: true } },
    })
    step({ type: 'retry.requested' })
    step({ type: 'connect.result', attempt: 1, outcome: { ok: true, value: 'stale' } })
    expect(state.phase).toBe('connecting')
    step({ type: 'connect.result', attempt: 2, outcome: { ok: true, value: 'fresh' } })
    expect(state).toEqual({ phase: 'ready', value: 'fresh' })
  })
})

/** Main's side of the bridge, scripted: each `backend.connect` waits until the test answers it. */
const scriptedMain = () => {
  const listeners = new Map<string, (payload: unknown) => void>()
  const answers: ((result: unknown) => void)[] = []
  let failed = false
  const bridge = {
    boot: { window: { kind: 'main' } },
    invoke: (channel: string) => {
      if (channel === 'backend.status') return Promise.resolve({ state: failed ? 'failed' : 'idle' })
      if (channel === 'backend.retry') {
        failed = false
        return Promise.resolve({ state: 'idle' })
      }
      if (channel === 'runtime.status') return Promise.resolve({ state: 'idle' })
      if (channel === 'runtime.install') return new Promise(() => undefined)
      return Promise.reject(new Error(`no ${channel}`))
    },
    send: () => undefined,
    on: (channel: string, listener: (payload: unknown) => void) => {
      listeners.set(channel, listener)
      return () => listeners.delete(channel)
    },
  }
  const connect = (): Promise<string> =>
    new Promise((resolve, reject) =>
      answers.push(result => {
        if (typeof result === 'string') resolve(result)
        else {
          failed = true
          reject(new BackendUnavailable(result as BackendFailure))
        }
      }),
    )
  return {
    bridge: bridge as never,
    connect,
    answers,
    push: (channel: string, payload: unknown) => listeners.get(channel)?.(payload),
  }
}

const settle = async (): Promise<void> => {
  for (let i = 0; i < 10; i++) await Promise.resolve()
}

describe('boot driver', () => {
  test('a dial main refused as not installed offers the install; an install done elsewhere connects', async () => {
    const main = scriptedMain()
    const boot = runBoot<string>(main.bridge, main.connect, () => 0)
    await settle()
    main.answers[0]?.({
      kind: 'not-installed',
      message: 'Hermes Agent is not installed yet.',
      retryable: false,
    })
    await settle()
    expect(boot.state.get().phase).toBe('not-installed')
    main.push('backend.changed', { state: 'ready', profile: 'default', target: 'local' })
    await settle()
    expect(boot.state.get().phase).toBe('connecting')
    main.answers[1]?.('services')
    await settle()
    expect(boot.state.get()).toEqual({ phase: 'ready', value: 'services' })
    // Ready is final: a later failure push does not bring a boot screen back.
    main.push('backend.changed', {
      state: 'failed',
      profile: 'default',
      failure: { kind: 'unreachable', message: '', retryable: true },
    })
    expect(boot.state.get().phase).toBe('ready')
  })

  test("Retry clears main's failure first and shows the failure until the new answer", async () => {
    const main = scriptedMain()
    const boot = runBoot<string>(main.bridge, main.connect, () => 0)
    await settle()
    main.answers[0]?.({ kind: 'start-failed', message: 'exited (1)', retryable: true })
    await settle()
    expect(boot.state.get().phase).toBe('failed')
    boot.dispatch({ type: 'retry.requested' })
    const retrying = boot.state.get()
    expect(retrying.phase === 'connecting' && retrying.retrying?.message).toBe('exited (1)')
    await settle()
    main.answers[1]?.('services')
    await settle()
    expect(boot.state.get().phase).toBe('ready')
  })
})
