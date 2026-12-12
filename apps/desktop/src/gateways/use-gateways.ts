/** Electron owns the saved list and its credentials. A push may win the race
 * with our opening read when another window changes the list. */
import type { Bridge, ConnectionsView, ConnectionTest, ParamsOf } from '@hermes/desktop-ipc'
import { useEffect, useState } from 'react'

export type Draft = ParamsOf<'connections.save'>

export const useGateways = (bridge: Bridge) => {
  const [view, setView] = useState<ConnectionsView | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let waiting = true
    const off = bridge.on('connections.changed', next => {
      waiting = false
      setFailed(false)
      setView(next)
    })
    void bridge.invoke('connections.list').then(
      next => waiting && setView(next),
      () => waiting && setFailed(true),
    )
    return () => {
      waiting = false
      off()
    }
  }, [bridge])
  return { view, failed }
}

export const checked = <T extends { readonly ok: true }>(
  result: T | { readonly ok: false; readonly message: string },
): T => {
  if (!result.ok) throw new Error(result.message)
  return result
}

export const reachable = (test: ConnectionTest): void => {
  if (!test.ok) throw new Error(test.failure.message)
}

type Action =
  | { readonly state: 'idle' | 'busy' }
  | { readonly state: 'error' | 'success'; readonly message: string }

export const useGatewayAction = () => {
  const [action, set] = useState<Action>({ state: 'idle' })
  const run = (task: () => Promise<string>) => {
    if (action.state === 'busy') return
    set({ state: 'busy' })
    void task().then(
      message => set({ state: 'success', message }),
      (error: unknown) =>
        set({ state: 'error', message: error instanceof Error ? error.message : String(error) }),
    )
  }
  return {
    action,
    run,
    busy: action.state === 'busy',
    clear: () => set({ state: 'idle' }),
  }
}
