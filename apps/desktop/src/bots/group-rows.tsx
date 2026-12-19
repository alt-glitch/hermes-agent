import { useEffect } from 'react'

import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import './group.css'

export const useGroupRows = (filter: string) => {
  const { backends, route } = useServices()
  const { bots } = useCommands()
  const current = useStore(route, r =>
    r.kind === 'page' && r.page === 'groups' ? r.query['room'] : undefined,
  )
  const state = useStore(bots.groups.state)
  const home = backends.home()
  useEffect(() => {
    const refresh = () => void bots.groups.load(home)
    refresh()
    window.addEventListener('focus', refresh)
    return () => window.removeEventListener('focus', refresh)
  }, [bots, home])
  const search = filter.trim().toLocaleLowerCase()
  const rows = state.value?.groups.filter(
    g =>
      !search ||
      [g.name, ...g.members.map(m => m.handle)].some(value => value.toLocaleLowerCase().includes(search)),
  )
  return {
    current,
    rows,
    pending: state.status === 'loading' || state.status === 'idle',
    empty: state.status === 'ready' && rows?.length === 0,
    retry: state.status === 'failed' ? () => void bots.groups.load(home) : null,
  }
}

export const GroupRows = ({ current, rows, retry }: ReturnType<typeof useGroupRows>) => {
  const { bots } = useCommands()
  const { features } = useServices()
  // Group chats are part of Agents (Bot Mode, `hermes-bots`): switched off in the Market, the list is not shown.
  if (!useStore(features.state, state => state['hermes-bots'])) return null
  return (
    <>
      {retry && (
        <button className="group-row" type="button" onClick={retry}>
          Retry loading group chats
        </button>
      )}
      {rows?.map(g => (
        <button
          key={g.room_id}
          className="group-row"
          type="button"
          aria-current={current === g.room_id}
          onClick={() => bots.group(g.room_id)}
        >
          <Codicon name="comment-discussion" />
          <span>{g.name}</span>
          <small>{g.members.length}</small>
        </button>
      ))}
    </>
  )
}
