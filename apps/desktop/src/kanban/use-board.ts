/** A card write may promote or demote other cards. Refresh the entire board after
 * settlement, also on a refusal (another client may already have moved it). */

import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'

type Write = { status: 'idle' } | { status: 'moving'; task: string } | { status: 'failed'; message: string }

export const useBoard = () => {
  const { backends } = useServices()
  const [read] = useState(() =>
    createResource(async scope =>
      (await backends.client()).call('kanban.board', { archived: scope === 'archived' }),
    ),
  )
  const state = useStore(read.state)
  const [archived, setArchived] = useState(false)
  const scope = archived ? 'archived' : 'current'
  const reload = () => read.load(scope)
  const [write, setWrite] = useState<Write>({ status: 'idle' })

  useEffect(() => {
    const refresh = () => {
      if (!document.hidden && read.state.get().status !== 'loading') void read.load(scope)
    }
    void read.load(scope)
    const interval = setInterval(refresh, 15_000)
    document.addEventListener('visibilitychange', refresh)
    window.addEventListener('focus', refresh)
    return () => {
      clearInterval(interval)
      document.removeEventListener('visibilitychange', refresh)
      window.removeEventListener('focus', refresh)
    }
  }, [read, scope])

  const move = async (task: string, status: string) => {
    const board = state.value?.board
    if (board === undefined || write.status === 'moving') return
    setWrite({ status: 'moving', task })
    try {
      await (await backends.client()).call('kanban.move', { board, task, status })
      setWrite({ status: 'idle' })
    } catch (error) {
      setWrite({ status: 'failed', message: error instanceof Error ? error.message : String(error) })
    } finally {
      await reload()
    }
  }

  const error =
    state.status === 'failed' && state.error instanceof Error
      ? state.error.message
      : write.status === 'failed'
        ? write.message
        : null
  return {
    archived,
    setArchived,
    reload,
    board: state.value,
    moving: write.status === 'moving' ? write.task : null,
    move,
    error,
  }
}
