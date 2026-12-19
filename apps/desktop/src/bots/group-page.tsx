import {
  parseId,
  type Group,
  type GroupActivity,
  type GroupApproval,
  type GroupLog,
  type GroupMember,
  type ResolveGroupPause,
  type RoomId,
} from '@hermes/wire'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import type { PageProps } from '../app/pages'
import type { Translator } from '../i18n/load'
import { useServices } from '../app/services'
import { saveFile, saveWithFeedback } from '../artifacts/download'
import { composing } from '../core/ime'
import { useStore } from '../core/react'
import { useCommands } from '../commands/commands'
import { ConfirmDialog } from '../menus/dialogs'
import { GroupEditor, GroupPreferences, observed } from './group-editor'
import { AgentOrb } from '../ui/agent-orb'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import { assignmentLabel, memberId, readGroup } from './group-history'
import { useGroupRecovery } from './group-recovery'
import { usePeerSeats, type PeerSeats } from './group-peer-seats'
import './group.css'

const describe = (error: unknown) => (error instanceof Error ? error.message : String(error))

export const GroupPage = ({ query }: PageProps) => {
  const { backends } = useServices()
  const room = parseId('RoomId', query['room'] ?? '')
  const seed = useStore(useServices().profiles.state, state =>
    state.value?.profiles.find(p => p.name === query['member']),
  )
  return (
    <section className="group-page">
      {room ? (
        <Room
          key={JSON.stringify([backends.connection, backends.terminal?.generation, backends.home(), room])}
          room={room}
        />
      ) : (
        <GroupEditor key={seed?.name} seed={seed} />
      )}
    </section>
  )
}

const NO_ROUTES: readonly never[] = []

const behind = (log: GroupLog | null) => log !== null && log.group.latest > (log.events.at(-1)?.seq ?? 0)

const Room = ({ room }: { readonly room: RoomId }) => {
  const { backends, route, t, toasts } = useServices()
  const { bots, newChat } = useCommands()
  const [log, setLog] = useState<GroupLog | null>(null)
  const [error, setError] = useState('')
  const [readError, setReadError] = useState('')
  const [pending, setPending] = useState(false)
  const [edit, setEdit] = useState<Group | null>(null)
  const [preferences, setPreferences] = useState<Group | null>(null)
  const [deleting, setDeleting] = useState<Group | null>(null)
  const [deleteError, setDeleteError] = useState('')
  const [rename, setRename] = useState<string | null>(null)
  const [discarding, setDiscarding] = useState<GroupActivity | null>(null)
  const [discardError, setDiscardError] = useState('')
  const failed = useRef(false)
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
        failed.current = false
        latest.current = next
        setLog(next)
        setReadError('')
      } catch (reason) {
        if (!signal.aborted) {
          failed.current = true
          setReadError(describe(reason))
        }
      } finally {
        if (!signal.aborted)
          timer = window.setTimeout(
            () => void update(),
            latest.current?.pending.length || behind(latest.current) ? 450 : 3000,
          )
      }
    }
    void update()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [room, backends, bots, refresh])

  const stale = !!readError || behind(log)
  const delivery = useGroupRecovery(room, log, pending || stale)
  const peers = usePeerSeats(log?.group ?? null, log?.peers ?? NO_ROUTES, reload, log?.pending[0])
  const { draft, change } = delivery
  const picker = useRef<HTMLInputElement>(null)
  const sendable = !!draft.trim() || delivery.files.length > 0
  const act = async (group: Group, kind: 'post' | 'retry' | 'rename' | 'stop' | ResolveGroupPause) => {
    if (pending || (stale && kind !== 'stop')) return
    setPending(true)
    setError('')
    try {
      const client = await backends.client()
      const { epoch, revision } = group
      if (typeof kind === 'object') {
        await client.call('groups.resolvePause', kind)
      } else if (kind === 'rename' && rename !== null) {
        await client.call('groups.rename', { room_id: room, revision, name: rename })
        setRename(null)
      } else if (kind === 'post' || kind === 'retry') {
        await delivery.send(client, group, kind === 'retry', () => {
          const current = latest.current
          return (
            !failed.current &&
            !behind(current) &&
            current?.group.epoch === epoch &&
            current.group.revision === revision &&
            current.group.local
          )
        })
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
  /** Retry or Discard the exact held attempt the page showed: a stale one is refused by the gateway. */
  const decide = async (held: GroupActivity, method: 'groups.retry' | 'groups.discard') => {
    const client = await backends.client()
    await client.call(method, { room_id: room, task: held.task, attempt: held.attempt })
  }
  const retryHeld = async (held: GroupActivity) => {
    if (pending) return
    setPending(true)
    setError('')
    try {
      await decide(held, 'groups.retry')
    } catch (reason) {
      setError(describe(reason))
    } finally {
      setPending(false)
      reload()
    }
  }
  const approve = async (activity: GroupActivity, approval: GroupApproval, decision: 'once' | 'deny') => {
    if (pending) return
    setPending(true)
    setError('')
    try {
      const client = await backends.client()
      await client.call('groups.approve', {
        room_id: room,
        task: activity.task,
        attempt: activity.attempt,
        prompt: approval.prompt,
        decision,
      })
    } catch (reason) {
      setError(describe(reason))
    } finally {
      setPending(false)
      reload()
    }
  }
  const discardHeld = async () => {
    if (!discarding) return
    try {
      await decide(discarding, 'groups.discard')
      reload()
    } catch (reason) {
      setDiscardError(describe(reason))
      reload()
      throw reason
    }
  }
  const disband = async () => {
    if (!deleting) return
    if (stale) {
      const message = 'Refresh the group history before disbanding.'
      setDeleteError(message)
      throw new Error(message)
    }
    const before = route.get()
    try {
      const client = await backends.client()
      await client.call('groups.disband', observed(deleting))
      void bots.groups.load(backends.home())
      if (route.get() === before) newChat()
      toasts.show({
        kind: 'success',
        message: t.t('plugins.hermesBots.group.disbanded', { group: deleting.name }),
      })
    } catch (reason) {
      setDeleteError(describe(reason))
      throw reason
    }
  }
  const group = log?.group
  if (preferences)
    return (
      <GroupPreferences
        group={preferences}
        close={() => {
          setPreferences(null)
          reload()
        }}
      />
    )
  if (edit)
    return (
      <GroupEditor
        edit={{
          group: edit,
          close: () => {
            setEdit(null)
            reload()
          },
        }}
      />
    )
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
                <button
                  aria-label="Rename group"
                  disabled={pending || stale}
                  type="button"
                  onClick={() => setRename(group.name)}
                >
                  <Codicon name="edit" />
                </button>
                <button
                  type="button"
                  className="group-manage"
                  onClick={() => setEdit(group)}
                  disabled={pending || stale || !group.local || log.pending.length > 0}
                >
                  {t.t('plugins.hermesBots.group.manageMembers')}
                </button>
                <button
                  type="button"
                  className="group-settings"
                  aria-label="Group settings"
                  title="Purpose, shared notes and routing"
                  onClick={() => setPreferences(group)}
                  disabled={pending || stale || !group.local || log.pending.length > 0}
                >
                  <Codicon name="settings-gear" />
                </button>
                <button
                  type="button"
                  className="group-disband"
                  disabled={pending || stale || !group.local || log.pending.length > 0}
                  aria-label={t.t('plugins.hermesBots.group.disbandLabel', { group: group.name })}
                  title={t.t('plugins.hermesBots.group.disbandAction')}
                  onClick={() => {
                    setDeleteError('')
                    setDeleting(group)
                  }}
                >
                  <Codicon name="trash" />
                </button>
                {deleting && (
                  <ConfirmDialog
                    open
                    onOpenChange={open => {
                      if (!open) setDeleting(null)
                    }}
                    title={t.t('plugins.hermesBots.group.disbandTitle')}
                    description={
                      t.t('plugins.hermesBots.group.disbandDescPrefix') +
                      deleting.name +
                      t.t('plugins.hermesBots.group.disbandDescSuffix')
                    }
                    confirmLabel={t.t('plugins.hermesBots.group.disbandAction')}
                    busyLabel={t.t('plugins.hermesBots.group.disbanding')}
                    failedLabel={deleteError}
                    onConfirm={disband}
                  />
                )}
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
                <button type="submit" disabled={pending || stale}>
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
              <span key={memberId(m)} className="group-member">
                <button
                  type="button"
                  title={m.display_name}
                  disabled={pending || !group.local}
                  onClick={() => {
                    change(draft + (draft && !draft.endsWith(' ') ? ' ' : '') + '@' + m.handle + ' ')
                    editor.current?.focus()
                  }}
                >
                  <AgentOrb className="group-orb" profile={m.profile} />@{m.handle}
                  {group.local &&
                    group.settings.routing === 'lead' &&
                    group.settings.lead_member_id === memberId(m) && (
                      <small className="group-lead">{t.t('plugins.hermesBots.canonical.leadBadge')}</small>
                    )}
                </button>
                {m.peer && (
                  <PeerState
                    member={m}
                    peers={peers}
                    t={t}
                    canLeave={group.local && group.members.length > 2}
                  />
                )}
              </span>
            ))}
          </div>
          <History
            key={group.epoch}
            log={log}
            busy={pending || stale || log.pending.length > 0}
            resolve={decision => void act(group, decision)}
          />
          {error && <p role="alert">{error}</p>}
          {log.activity?.held ? (
            <HeldTurn
              activity={log.activity}
              group={group}
              busy={pending || stale}
              retry={held => void retryHeld(held)}
              stop={() => void act(group, 'stop')}
              discard={held => {
                setDiscardError('')
                setDiscarding(held)
              }}
            />
          ) : (
            log.pending.length > 0 && (
              <>
                {log.activity && (
                  <Approvals
                    activity={log.activity}
                    group={group}
                    busy={pending || stale}
                    decide={(activity, approval, decision) => void approve(activity, approval, decision)}
                  />
                )}
                <div className="group-working" role="status">
                  {working(t, group, log.activity)}
                  <button type="button" disabled={pending} onClick={() => void act(group, 'stop')}>
                    Stop
                  </button>
                </div>
              </>
            )
          )}
          {discarding && (
            <ConfirmDialog
              open
              onOpenChange={open => {
                if (!open) setDiscarding(null)
              }}
              title={t.t('plugins.hermesBots.canonical.pendingDiscard', {
                name: memberName(group, discarding.member),
              })}
              description={t.t('plugins.hermesBots.canonical.discardWarning')}
              confirmLabel={t.t('plugins.hermesBots.canonical.confirmDiscard')}
              busyLabel={t.t('plugins.hermesBots.canonical.confirmDiscard')}
              failedLabel={discardError}
              onConfirm={discardHeld}
            />
          )}
          {delivery.recovery(() => void act(group, 'retry'))}
          {!group.local ? (
            <p>This group needs a gateway with peer support.</p>
          ) : (
            delivery.ready && (
              <form
                className="group-compose"
                onSubmit={e => {
                  e.preventDefault()
                  if (!pending && !stale && !delivery.pending && !delivery.uploading && sendable)
                    void act(group, 'post')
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
                    if (e.key === 'Enter' && !e.shiftKey && !composing(e.nativeEvent)) {
                      e.preventDefault()
                      e.currentTarget.form?.requestSubmit()
                    }
                  }}
                />
                <button
                  className="group-primary"
                  type="submit"
                  disabled={pending || stale || delivery.pending || delivery.uploading || !sendable}
                  aria-label="Send group message"
                >
                  <Codicon name="send" />
                </button>
                {/* After Send: tests and keyboard users reach Send first, as before files existed. */}
                {delivery.files.length > 0 && (
                  <ul className="group-files" aria-label={t.t('plugins.hermesBots.canonical.attachFiles')}>
                    {delivery.files.map(file => (
                      <li key={file.attachment_id}>
                        <bdi>{file.name}</bdi>
                        <button
                          type="button"
                          aria-label={t.t('plugins.hermesBots.group.removeAttachment') + ' ' + file.name}
                          disabled={pending}
                          onClick={() => delivery.detach(file)}
                        >
                          <Codicon name="close" />
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
                <input
                  ref={picker}
                  type="file"
                  multiple
                  hidden
                  className="group-file-input"
                  onChange={e => {
                    const chosen = [...(e.currentTarget.files ?? [])]
                    e.currentTarget.value = ''
                    void (async () => {
                      const client = await backends.client()
                      // One at a time, so the files keep the order they were picked in.
                      await chosen.reduce<Promise<void>>(
                        (previous, file) => previous.then(() => delivery.attach(client, file)),
                        Promise.resolve(),
                      )
                    })()
                  }}
                />
                <button
                  type="button"
                  className="group-attach"
                  aria-label={t.t('plugins.hermesBots.canonical.attachFiles')}
                  title={t.t('plugins.hermesBots.group.attachHint')}
                  disabled={pending || stale || delivery.pending || delivery.files.length >= 8}
                  onClick={() => picker.current?.click()}
                >
                  <Codicon name="attach" />
                </button>
              </form>
            )
          )}
        </>
      )}
    </>
  )
}

const memberName = (group: Group, id: string | null) => {
  const member = group.members.find(m => memberId(m) === id)
  return member ? member.display_name || '@' + member.handle : (id ?? '')
}

/** Who answers now, as main's typing line; before any member has started, the group as a whole. */
const working = (t: Translator, group: Group, activity: GroupActivity | null) => {
  if (!activity?.member || !activity.answering) return 'Waiting for replies…'
  const name = memberName(group, activity.member)
  return activity.answering.tool
    ? t.t('plugins.hermesBots.canonical.typingTool', { name, tool: activity.answering.tool })
    : t.t('plugins.hermesBots.canonical.typing', { name })
}

/** A member's tool calls waiting for permission: main offers Allow once and Deny, never a lasting grant. */
const Approvals = ({
  activity,
  group,
  busy,
  decide,
}: {
  readonly activity: GroupActivity
  readonly group: Group
  readonly busy: boolean
  readonly decide: (activity: GroupActivity, approval: GroupApproval, decision: 'once' | 'deny') => void
}) => {
  const { t } = useServices()
  return (activity.answering?.approvals ?? []).map(approval => (
    <div
      className="group-held group-approval"
      role="alert"
      key={approval.prompt}
      data-prompt={approval.prompt}
    >
      {activity.member && <AgentOrb className="group-orb" profile={activity.member} />}
      <div>
        <p>
          {t.t('plugins.hermesBots.canonical.pendingApproval', { name: memberName(group, activity.member) })}
        </p>
        <strong>{approval.title}</strong>
        {approval.detail && <pre dir="auto">{approval.detail}</pre>}
      </div>
      {approval.choices.includes('once') && (
        <Button size="xs" type="button" disabled={busy} onClick={() => decide(activity, approval, 'once')}>
          {t.t('plugins.hermesBots.canonical.allowOnce')}
        </Button>
      )}
      {approval.choices.includes('deny') && (
        <Button
          size="xs"
          variant="secondary"
          type="button"
          disabled={busy}
          onClick={() => decide(activity, approval, 'deny')}
        >
          {t.t('plugins.hermesBots.canonical.deny')}
        </Button>
      )}
    </div>
  ))
}

/** A turn whose member's process ended before it answered: nothing runs until the user decides. */
const HeldTurn = ({
  activity,
  group,
  busy,
  retry,
  discard,
  stop,
}: {
  readonly activity: GroupActivity
  readonly group: Group
  readonly busy: boolean
  readonly retry: (held: GroupActivity) => void
  readonly discard: (held: GroupActivity) => void
  /** main's Stop also ends a deferred turn, with the rest of its discussion. */
  readonly stop: () => void
}) => {
  const { t } = useServices()
  return (
    <div className="group-held" role="status" data-task-id={activity.task} data-attempt={activity.attempt}>
      {activity.member && <AgentOrb className="group-orb" profile={activity.member} />}
      <p>
        {t.t('plugins.hermesBots.canonical.pendingRetry', {
          // A held routing turn belongs to the group's automatic router, not a member.
          name: activity.member ? memberName(group, activity.member) : group.name,
        })}
      </p>
      <Button size="xs" variant="secondary" type="button" disabled={busy} onClick={() => retry(activity)}>
        {t.t('common.retry')}
      </Button>
      <Button size="xs" variant="ghost" type="button" disabled={busy} onClick={() => discard(activity)}>
        {t.t('plugins.hermesBots.canonical.discardUnknown')}
      </Button>
      <Button size="xs" variant="ghost" type="button" disabled={busy} onClick={stop}>
        {t.t('statusStack.stop')}
      </Button>
    </div>
  )
}

interface HistoryProps {
  readonly log: GroupLog
  readonly busy: boolean
  readonly resolve: (decision: ResolveGroupPause) => void
}

const History = ({ log, busy, resolve }: HistoryProps) => {
  const services = useServices()
  const { t, backends } = services
  const profile = backends.home()
  const { events, group } = log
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
        if (event.kind === 'room.activity') {
          const pause = log.pauses.find(item => item.seq === event.seq)
          if (!pause || !group.local) return event.text ? <p key={event.event_id}>{event.text}</p> : null
          const decide = (action: ResolveGroupPause['action']) =>
            resolve({ observed: observed(group), discussion: pause.discussion, action })
          return (
            <div className="group-pause" key={event.event_id}>
              <strong role="status">
                {t.t('plugins.hermesBots.canonical.pausedAfter', { count: pause.messages })}
              </strong>
              <Button
                size="xs"
                variant="secondary"
                type="button"
                disabled={busy || !pause.can_continue}
                onClick={() => decide('continue')}
              >
                {t.t('plugins.hermesBots.canonical.continueDiscussion')}
              </Button>
              <Button size="xs" variant="ghost" type="button" disabled={busy} onClick={() => decide('stop')}>
                {t.t('statusStack.stop')}
              </Button>
            </div>
          )
        }
        if (event.kind === 'room.continued')
          return <p key={event.event_id}>{t.t('plugins.hermesBots.canonical.continued')}</p>
        if (event.assignment) {
          const label = assignmentLabel(t, group, event.assignment)
          return (
            label && (
              <p key={event.event_id} role="status">
                {label}
              </p>
            )
          )
        }
        if (
          event.kind === 'turn.failed' ||
          event.kind === 'turn.cancelled' ||
          event.kind === 'turn.deferred' ||
          event.kind === 'room.members_changed' ||
          event.kind === 'room.context_set'
        )
          return (
            <p key={event.event_id} role="status">
              {event.text || (event.kind === 'turn.failed' ? 'Agent could not reply.' : 'Stopped')}
            </p>
          )
        if (!event.text && !event.attachments.length) return null
        return (
          <article key={event.event_id} data-kind={event.kind}>
            <strong>{event.label}</strong>
            <time>
              {new Date(event.created_at * 1000).toLocaleTimeString([], {
                hour: '2-digit',
                minute: '2-digit',
              })}
            </time>
            {event.text && <p dir="auto">{event.text}</p>}
            {event.attachments.map(attachment => (
              <button
                key={attachment.attachment_id}
                type="button"
                className="group-file"
                aria-label={t.t('fileMenu.download') + ' ' + attachment.name}
                onClick={() => {
                  void saveWithFeedback(services, attachment.name, () =>
                    saveFile(services, profile, attachment.name, {
                      read: (client, offset, version) =>
                        client.call('groups.download', {
                          room_id: group.room_id,
                          epoch: group.epoch,
                          event_id: event.event_id,
                          attachment,
                          offset,
                          ...(version && { version }),
                        }),
                    }),
                  )
                }}
              >
                <Codicon name="cloud-download" />
                <bdi>{attachment.name}</bdi>
              </button>
            ))}
          </article>
        )
      })}
    </div>
  )
}

/** A member on another computer that has not joined, lost its access, or was away: why, and Retry (main's rows). */
const PeerState = ({
  member,
  peers,
  t,
  canLeave,
}: {
  member: GroupMember
  peers: PeerSeats
  t: Translator
  /** main offers it only while the group would keep two members. */
  canLeave: boolean
}) => {
  const [leaving, setLeaving] = useState(false)
  const [failure, setFailure] = useState('')
  const id = memberId(member)
  const status = peers.routes.get(id)?.status ?? 'missing'
  const reason = peers.failed.get(id)
  if (status === 'ready' && !reason) return null
  const name = '@' + member.handle
  const [badge, text] =
    status === 'needs_reauthorization'
      ? (['peerRejoinBadge', 'peerRejoin'] as const)
      : status === 'unavailable'
        ? (['peerOfflineBadge', 'peerAway'] as const)
        : (['peerNotJoinedBadge', 'peerNotJoined'] as const)
  return (
    <small className="group-peer-state" role="status">
      <span className="group-peer-badge">{t.t(`plugins.hermesBots.canonical.${badge}`)}</span>{' '}
      {reason === 'peer_connection_missing'
        ? t.t('plugins.hermesBots.canonical.peerJoinConnect', { name })
        : reason
          ? t.t('plugins.hermesBots.canonical.peerRetryFailed', { name }) + ` (${reason})`
          : t.t(`plugins.hermesBots.canonical.${text}`, { name })}{' '}
      <Button
        size="xs"
        variant="secondary"
        type="button"
        disabled={peers.seating.has(id)}
        onClick={() => peers.retry(member)}
      >
        {t.t('common.retry')}
      </Button>
      {canLeave && (
        <Button size="xs" variant="ghost" type="button" onClick={() => setLeaving(true)}>
          {t.t('plugins.hermesBots.canonical.peerStartWithout', { name })}
        </Button>
      )}
      {leaving && (
        <ConfirmDialog
          open
          onOpenChange={open => {
            if (!open) setLeaving(false)
          }}
          title={t.t('plugins.hermesBots.canonical.peerStartWithout', { name })}
          description={t.t('plugins.hermesBots.canonical.peerStartWithoutConfirm')}
          confirmLabel={t.t('plugins.hermesBots.canonical.peerStartWithout', { name })}
          busyLabel={t.t('plugins.hermesBots.canonical.peerStartWithout', { name })}
          failedLabel={failure}
          onConfirm={async () => {
            try {
              await peers.startWithout(member)
            } catch (error) {
              setFailure(describe(error))
              throw error
            }
          }}
        />
      )}
    </small>
  )
}
