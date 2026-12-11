/**
 * Runs the boot machine for one window: feeds it main's pushes (`backend.changed`,
 * `runtime.changed`, `runtime.line`) and the user's choices, and runs the effects it asks for.
 * `build` is what "connected" means for the window (its services on the backend); a dial that
 * main refused throws `BackendUnavailable` with main's own failure.
 */

import type { BackendFailure, Bridge } from '@hermes/desktop-ipc'

import { createStore, type ReadStore, type Unsubscribe } from '../core/store'
import { startBoot, transition, type BootEffect, type BootEvent, type BootState } from './machine'

/** What the entry's dial throws when main says there is no backend. */
export class BackendUnavailable extends Error {
  readonly failure: BackendFailure

  constructor(failure: BackendFailure) {
    super(failure.message)
    this.name = 'BackendUnavailable'
    this.failure = failure
  }
}

/** The events a person causes; the rest come from main. */
export type UserEvent = Extract<
  BootEvent<never>,
  { type: 'install.requested' | 'install.cancel' | 'install.dismissed' | 'retry.requested' }
>

export interface Boot<S> {
  readonly state: ReadStore<BootState<S>>
  dispatch(event: UserEvent): void
}

const failureOf = (error: unknown): BackendFailure =>
  error instanceof BackendUnavailable
    ? error.failure
    : {
        kind: 'start-failed',
        message: error instanceof Error ? error.message : String(error),
        retryable: true,
      }

export const runBoot = <S>(bridge: Bridge, build: () => Promise<S>, clock: () => number): Boot<S> => {
  const first = startBoot<S>()
  const state = createStore<BootState<S>>(first.state)
  const offs: Unsubscribe[] = []

  const dispatch = (event: BootEvent<S>): void => {
    const next = transition(state.get(), event)
    state.set(next.state)
    if (next.state.phase === 'ready') for (const off of offs.splice(0)) off()
    for (const effect of next.effects) run(effect)
  }

  const connect = async (attempt: number, clear: boolean): Promise<void> => {
    try {
      // Main answers a failed backend from its latch until it is cleared.
      if (clear && (await bridge.invoke('backend.status')).state === 'failed') {
        await bridge.invoke('backend.retry')
      }
      const value = await build()
      dispatch({ type: 'connect.result', attempt, outcome: { ok: true, value } })
    } catch (error) {
      dispatch({ type: 'connect.result', attempt, outcome: { ok: false, failure: failureOf(error) } })
    }
  }

  const run = (effect: BootEffect): void => {
    switch (effect.type) {
      case 'connect':
        void connect(effect.attempt, effect.clear)
        return
      case 'install':
        bridge.invoke('runtime.install').then(
          status => dispatch({ type: 'runtime.changed', status, at: clock() }),
          (error: unknown) =>
            dispatch({
              type: 'runtime.changed',
              status: { state: 'failed', stages: [], stage: null, reason: failureOf(error).message },
              at: clock(),
            }),
        )
        return
      case 'cancel-install':
        bridge.send('runtime.cancel')
        return
    }
  }

  offs.push(
    bridge.on('backend.changed', status => dispatch({ type: 'backend.changed', status })),
    bridge.on('runtime.changed', status => dispatch({ type: 'runtime.changed', status, at: clock() })),
    bridge.on('runtime.line', line => dispatch({ type: 'runtime.line', line })),
  )
  // A reload during an install joins it rather than offering a second one.
  bridge.invoke('runtime.status').then(
    status => dispatch({ type: 'runtime.changed', status, at: clock() }),
    () => undefined,
  )
  for (const effect of first.effects) run(effect)
  return { state, dispatch }
}
