import {
  newRequestId,
  parseId,
  type Group,
  type GroupEvent,
  type GroupLog,
  type GroupMember,
  type RoomId,
} from '@hermes/wire'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { profileLabel } from '../profiles/label'
import { AgentOrb } from '../ui/agent-orb'
import { Codicon } from '../ui/icon'
import { readGroup } from './group-history'
import './group.css'

const describe = (error: unknown) => (error instanceof Error ? error.message : String(error))

export const GroupPage = ({ query }: PageProps) => {
  const room = parseId('RoomId', query['room'] ?? '')
  return <section className="group-page">{room ? <Room key={room} room={room} /> : <NewGroup />}</section>
}

const NewGroup = () => {
  const { profiles, backends, t, route } = useServices()
  const { bots } = useCommands()
  const people = useStore(profiles.state, s => s.value?.profiles ?? NONE)
  const [name, setName] = useState('')
  const [members, setMembers] = useState<readonly GroupMember[]>([])
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [room] = useState(() => parseId('RoomId', crypto.randomUUID()))
  const save = async () => {
    if (saving || !room) return
    const before = route.get()
    setSaving(true)
    setError('')
    try {
      const client = await backends.client()
      await client.call('groups.create', { room_id: room, name, members })
      void bots.groups.load(backends.home())
      if (route.get() === before) bots.group(room)
    } catch (reason) {
      setError(describe(reason))
    } finally {
      setSaving(false)
    }
  }
  return (
    <form
      className="group-editor"
      onSubmit={e => {
        e.preventDefault()
        void save()
      }}
    >
      <h2>{t.t('plugins.hermesBots.group.newTitle')}</h2>
      <label>
        {t.t('plugins.hermesBots.group.nameLabel')}
        <input
          name="name"
          placeholder={t.t('plugins.hermesBots.group.namePlaceholder')}
          required
          maxLength={200}
          value={name}
          disabled={saving}
          onChange={e => setName(e.target.value)}
        />
      </label>
      <fieldset disabled={saving}>
        <legend>Choose 2–6 agents</legend>
        {people.map(p => {
          const label = profileLabel(p)
          const selected = members.find(m => m.profile === p.name)
          return (
            <div className="group-choice" key={p.name}>
              <label>
                <input
                  name="member"
                  type="checkbox"
                  value={p.name}
                  checked={!!selected}
                  disabled={!selected && members.length >= 6}
                  onChange={() =>
                    setMembers(
                      selected
                        ? members.filter(m => m !== selected)
                        : [...members, { profile: p.name, handle: p.name, display_name: label }],
                    )
                  }
                />
                <AgentOrb className="group-orb" profile={p.name} />
                {label}
              </label>
              {selected && (
                <label>
                  @
                  <input
                    aria-label={'Handle for ' + label}
                    maxLength={128}
                    required
                    value={selected.handle}
                    onChange={e =>
                      setMembers(members.map(m => (m === selected ? { ...m, handle: e.target.value } : m)))
                    }
                  />
                </label>
              )}
            </div>
          )
        })}
        <button type="button" onClick={bots.startCreation}>
          <Codicon name="add" /> {t.t('plugins.hermesBots.bot.newTitle')}
        </button>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      <button type="submit" className="group-primary" disabled={saving || members.length < 2 || !name.trim()}>
        {t.t('plugins.hermesBots.group.createAction')}
      </button>
    </form>
  )
}

const Room = ({ room }: { readonly room: RoomId }) => {
  const { backends, t } = useServices()
  const { bots } = useCommands()
  const [log, setLog] = useState<GroupLog | null>(null)
  const [error, setError] = useState('')
  const [readError, setReadError] = useState('')
  const [pending, setPending] = useState(false)
  const [rename, setRename] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [request, setRequest] = useState(newRequestId)
  const [refresh, setRefresh] = useState(0)
  const latest = useRef<GroupLog | null>(null)
  const editor = useRef<HTMLTextAreaElement>(null)
  const reload = () => setRefresh(n => n + 1)
  useEffect(() => {
    const controller = new AbortController()
    const signal = controller.signal
    let timer: number
    async function update() {
      try {
        const old = latest.current
        const next = await readGroup(backends, room, old, signal)
        if (signal.aborted) return
        if (old && old.group.revision !== next.group.revision) void bots.groups.load(backends.home())
        latest.current = next
        setLog(next)
        setReadError('')
      } catch (reason) {
        if (!signal.aborted) setReadError(describe(reason))
      } finally {
        if (!signal.aborted)
          timer = window.setTimeout(() => void update(), latest.current?.pending.length ? 450 : 3000)
      }
    }
    void update()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [room, backends, bots, refresh])

  const act = async (group: Group, kind: 'post' | 'rename' | 'stop') => {
    if (pending) return
    setPending(true)
    setError('')
    try {
      const client = await backends.client()
      const { epoch, revision } = group
      if (kind === 'rename' && rename !== null) {
        await client.call('groups.rename', { room_id: room, revision, name: rename })
        setRename(null)
      } else if (kind === 'post') {
        await client.call('groups.send', { room_id: room, epoch, revision, request, text: draft })
        setDraft('')
        setRequest(newRequestId())
      } else if (kind === 'stop' && log?.pending[0]) {
        await client.call('groups.stop', { room_id: room, epoch, discussion: log.pending[0] })
      }
    } catch (reason) {
      setError(describe(reason))
    } finally {
      setPending(false)
      reload()
    }
  }
  const group = log?.group
  const change = (text: string) => {
    setDraft(text)
    setRequest(newRequestId())
  }
  return (
    <>
      {readError && (
        <div role="alert">
          {readError}{' '}
          <button type="button" onClick={reload}>
            Retry
          </button>
        </div>
      )}
      {!group && !readError && <p role="status">Loading group chat…</p>}
      {group && log && (
        <>
          <header>
            {rename === null ? (
              <>
                <h2>{group.name}</h2>
                <button aria-label="Rename group" type="button" onClick={() => setRename(group.name)}>
                  <Codicon name="edit" />
                </button>
              </>
            ) : (
              <form
                onSubmit={e => {
                  e.preventDefault()
                  void act(group, 'rename')
                }}
              >
                <input
                  required
                  aria-label="Group name"
                  maxLength={200}
                  value={rename}
                  onChange={e => setRename(e.target.value)}
                />
                <button type="submit" disabled={pending}>
                  Save
                </button>
                <button type="button" onClick={() => setRename(null)}>
                  Cancel
                </button>
              </form>
            )}
          </header>
          <div className="group-members">
            {group.members.map(m => (
              <button
                type="button"
                key={m.profile}
                title={m.display_name}
                disabled={pending || !group.local}
                onClick={() => {
                  change(draft + (draft && !draft.endsWith(' ') ? ' ' : '') + '@' + m.handle + ' ')
                  editor.current?.focus()
                }}
              >
                <AgentOrb className="group-orb" profile={m.profile} />@{m.handle}
              </button>
            ))}
          </div>
          <History events={log.events} />
          {error && <p role="alert">{error}</p>}
          {log.pending.length > 0 && (
            <div className="group-working" role="status">
              Waiting for replies…
              <button type="button" disabled={pending} onClick={() => void act(group, 'stop')}>
                Stop
              </button>
            </div>
          )}
          {!group.local ? (
            <p>This group needs a gateway with peer support.</p>
          ) : (
            <form
              className="group-compose"
              onSubmit={e => {
                e.preventDefault()
                if (!pending && draft.trim()) void act(group, 'post')
              }}
            >
              <textarea
                ref={editor}
                rows={2}
                placeholder={t.t('plugins.hermesBots.group.composerPlaceholder')}
                aria-label="Group message"
                value={draft}
                readOnly={pending}
                onChange={e => change(e.target.value)}
                onKeyDown={e => {
                  if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault()
                    e.currentTarget.form?.requestSubmit()
                  }
                }}
              />
              <button
                className="group-primary"
                type="submit"
                disabled={pending || !draft.trim()}
                aria-label="Send group message"
              >
                <Codicon name="send" />
              </button>
            </form>
          )}
        </>
      )}
    </>
  )
}

const History = ({ events }: { readonly events: readonly GroupEvent[] }) => {
  const viewport = useRef<HTMLDivElement>(null)
  const pinned = useRef(true)
  const [count, setCount] = useState(100)
  const more = useRef(0)
  useLayoutEffect(() => {
    const el = viewport.current
    if (!el) return
    if (more.current) {
      el.scrollTop = el.scrollHeight - more.current
      more.current = 0
    } else if (pinned.current) el.scrollTop = el.scrollHeight
  }, [events, count])
  return (
    <div
      ref={viewport}
      role="log"
      className="group-history"
      onScroll={e => {
        const el = e.currentTarget
        pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48
      }}
    >
      {events.length > count && (
        <button
          type="button"
          onClick={() => {
            more.current = viewport.current?.scrollHeight ?? 0
            setCount(n => n + 100)
          }}
        >
          Load earlier messages
        </button>
      )}
      {events.slice(-count).map(event => {
        if (event.kind === 'turn.failed' || event.kind === 'turn.cancelled')
          return (
            <p key={event.event_id} role="status">
              {event.text || (event.kind === 'turn.failed' ? 'Agent could not reply.' : 'Stopped')}
            </p>
          )
        if (!event.text) return null
        return (
          <article key={event.event_id} data-kind={event.kind}>
            <strong>{event.label}</strong>
            <time>
              {new Date(event.created_at * 1000).toLocaleTimeString([], {
                hour: '2-digit',
                minute: '2-digit',
              })}
            </time>
            <p dir="auto">{event.text}</p>
          </article>
        )
      })}
    </div>
  )
}
