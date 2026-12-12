/** A card write may promote or demote other cards. Refresh the entire board after
 * settlement, also on a refusal (another client may already have moved it). */

import { parseJson } from '@hermes/wire'
import { useEffect, useMemo, useState } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import type { createBoardReader } from './events'
import { showNotice } from './notices'
import { boardKeys } from './preferences'

type Write = { status: 'idle' } | { status: 'moving'; task: string } | { status: 'failed'; message: string }

export const useBoard = (watch: ReturnType<typeof createBoardReader>) => {
  const services = useServices()
  const { backends, kv } = services
  const profile = useChatProfile()
  const { selection } = boardKeys(backends.connection)
  // An empty slug follows the CLI’s current board.
  const [slug, setSlug] = useState(() => {
    const stored = parseJson(kv.get(selection) ?? '')
    return typeof stored === 'string' ? stored : ''
  })
  const read = useMemo(
    () =>
      createResource(async scope => {
        const client = await backends.client(profile)
        const list = await client.call('kanban.boards')
        const selected = list.boards.find(entry => entry.slug === slug)?.slug ?? list.current
        const board = await client.call('kanban.board', { board: selected, archived: scope === 'archived' })
        return { list, board }
      }),
    [backends, profile, slug],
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

  const observed = state.value?.board.board
  useEffect(() => {
    if (!observed) return
    const reader = watch(
      backends.connection,
      profile,
      observed,
      async cursor => (await backends.client(profile)).call('kanban.events', { board: observed, cursor }),
      notices => {
        void read.load(scope)
        for (const event of notices) showNotice(services, profile, observed, event)
      },
    )
    // A transport interruption leaves the cursor in place. Full reads above still
    // report connection failures and cover board changes made outside this database.
    let stopped = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const poll = async () => {
      const more = await reader.poll().catch(() => false)
      if (!stopped) timer = setTimeout(() => void poll(), more ? 0 : 3000)
    }
    void poll()
    return () => {
      stopped = true
      clearTimeout(timer)
      reader.close()
    }
  }, [watch, backends, profile, observed, read, scope, services])

  const select = (next: string) => {
    const selected = next === state.value?.list.current ? '' : next
    kv.set(selection, JSON.stringify(selected))
    setWrite({ status: 'idle' })
    if (slug === selected) void reload()
    else setSlug(selected)
  }

  const move = async (task: string, status: string) => {
    const board = state.value?.board.board
    if (board === undefined || write.status === 'moving') return
    setWrite({ status: 'moving', task })
    try {
      await (await backends.client(profile)).call('kanban.move', { board, task, status })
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
    select,
    list: state.value?.list ?? null,
    board: state.value?.board ?? null,
    moving: write.status === 'moving' ? write.task : null,
    move,
    error,
  }
}
