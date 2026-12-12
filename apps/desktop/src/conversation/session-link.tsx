import type { Session, SessionId } from '@hermes/wire'
import { useEffect, useState } from 'react'
import type { Backends } from '../app/backends'
import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { owner, refKey } from '../core/ids'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import type { sessionTarget } from './references'
import './prompt-refs.css'

type Target = NonNullable<ReturnType<typeof sessionTarget>>

// A session outside the loaded page can still have a title. Share the
// lookup across occurrences, keyed by both connection and owning profile.
const pending = new WeakMap<Backends, Map<string, Promise<string>>>()
const title = (row: Session) => row.title?.trim() || row.preview.trim()
const lookup = (backends: Backends, profile: string, sessionId: SessionId) => {
  const requests = pending.get(backends) ?? new Map<string, Promise<string>>()
  const key = refKey({ owner: owner(backends.connection, profile), sessionId })
  const known = requests.get(key)
  if (known) return known
  if (requests.size >= 16) return Promise.resolve('')
  const request = backends
    .client(profile)
    .then(client => client.call('sessions.get', { session: sessionId }))
    .then(title, () => '')
    .finally(() => requests.delete(key))
  requests.set(key, request)
  pending.set(backends, requests)
  return request
}

const KnownSession = ({ target, profile }: { readonly target: Target; readonly profile: string }) => {
  const { sessions, workspace, backends } = useServices()
  const tab = useChatTab()
  const page = useStore(sessions(profile).state, state => state.value)
  const [fetched, setFetched] = useState('')
  const row = page?.sessions.find(entry => entry.id === target.session)
  const missing = !!page && !row
  useEffect(() => {
    if (!missing) return
    let current = true
    void lookup(backends, profile, target.session).then(result => {
      if (current) setFetched(result)
      return undefined
    })
    return () => {
      current = false
    }
  }, [missing, backends, profile, target.session])
  const label = (row ? title(row) : fetched) || target.fallback
  return (
    <button
      type="button"
      className="chat-reference"
      data-ref="session"
      title={label + '\n' + profile + '/' + target.session}
      onClick={() => {
        workspace.tabs.select(tab)
        workspace.tabs.open({
          kind: 'session',
          session: target.session,
          owner: owner(backends.connection, profile),
        })
      }}
    >
      <Codicon name="comment-discussion" size="1em" />
      <span>{label}</span>
    </button>
  )
}

export const SessionLink = ({ target }: { readonly target: Target }) => {
  const { profiles, backends } = useServices()
  const tab = useChatTab()
  const profile = target.profile ?? tab.profile
  const known = useStore(profiles.state, state => state.value?.profiles.some(p => p.name === profile))
  if (!known && profile !== tab.profile)
    return (
      <span className="chat-reference" title={profile + '/' + target.session}>
        {target.fallback}
      </span>
    )
  return (
    <KnownSession
      key={refKey({ owner: owner(backends.connection, profile), sessionId: target.session })}
      profile={profile}
      target={target}
    />
  )
}
