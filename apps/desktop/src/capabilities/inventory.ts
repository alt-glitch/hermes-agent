/** Keep a capability list and its writes on the same agent. A refused change can
 * mean another client changed the row, so read the authoritative list either way. */
import type { WireClient } from '@hermes/wire'
import { useEffect, useMemo, useState } from 'react'

import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'

const describe = (error: unknown) => (error instanceof Error ? error.message : String(error))

export const useInventory = <T>(profile: string, list: (client: WireClient) => Promise<T>) => {
  const { backends } = useServices()
  const read = useMemo(
    () => createResource(async owner => list(await backends.client(owner))),
    [backends, list],
  )
  const state = useStore(read.state)
  const [writing, setWriting] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const refresh = () => {
    setFailure(null)
    return read.load(profile)
  }
  useEffect(() => {
    void read.load(profile)
    const reload = () => void read.load(profile)
    window.addEventListener('focus', reload)
    return () => window.removeEventListener('focus', reload)
  }, [profile, read])

  const write = async (change: (client: WireClient) => Promise<unknown>): Promise<boolean> => {
    if (writing || state.status !== 'ready') return false
    setWriting(true)
    setFailure(null)
    try {
      await change(await backends.client(profile))
      return true
    } catch (error) {
      setFailure(describe(error))
      return false
    } finally {
      await read.load(profile)
      setWriting(false)
    }
  }
  return {
    value: state.scope === profile ? state.value : null,
    error: state.status === 'failed' ? describe(state.error) : failure,
    disabled: writing || state.status !== 'ready',
    refresh,
    write,
  }
}

export type Inventory<T> = ReturnType<typeof useInventory<T>>
