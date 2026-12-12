import { useEffect } from 'react'

import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import './group.css'

export const GroupRows = ({ filter = '' }: { readonly filter?: string }) => {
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
  return (
    <>
      {state.status === 'failed' && (
        <button className="group-row" type="button" onClick={() => void bots.groups.load(home)}>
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
