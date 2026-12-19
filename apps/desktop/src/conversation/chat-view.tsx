/**
 * The chat a route names, for either shell: the new-chat landing (its composer creates the
 * session on the first Enter and moves the route to it) or an open session's thread with its
 * composer. The live session survives the route change from `/` to `/:id`, so nothing drawn at
 * Enter is lost.
 */

import type { SessionId } from '@hermes/wire'
import { stopTurn } from './stop'
import { useEffect, useMemo, type ReactNode } from 'react'

import { useChatTab } from '../app/chat-profile'
import type { Route } from '../app/routes'
import { useServices } from '../app/services'
import { useScheduledResult } from '../inbox/context'
import { createStore, derive } from '../core/store'
import type { ResourceState } from '../core/latest'
import { EmptyState } from '../ui/empty-state'
import { Button } from '../ui/button'
import { useStore } from '../core/react'
import { useReadReceipt } from '../sessions/read-receipt'
import type { LiveSession, Outgoing } from '../session/live'
import { prompts, shownStatus } from '../transcript/view'
import { Thread, type ThreadDensity } from './thread'
import { ActivityStack } from './activity'
import { useCommandOutcome } from './command-outcome'
import { rollbackAnswer } from './rollback'
import { emptyDraft, insertText } from '../composer/draft'
import { answerHere } from '../composer/slash'

export type ChatRoute = Extract<Route, { kind: 'new-chat' | 'session' }>

type Send = (
  prompt: Pick<Outgoing, 'text' | 'attachments' | 'mode' | 'skill' | 'contextPaths' | 'draft'> &
    Required<Pick<Outgoing, 'prepared' | 'restore'>>,
) => Promise<void>

/** What a shell's composer is given: how to send and stop, and the chat it sends into. */
export interface ComposerProps {
  readonly profile: string
  readonly onSend: Send
  /** Open this tab for the first spoken turn. No empty chat is stored on microphone denial. */
  readonly openForVoice: () => Promise<LiveSession>
  /** The agent is working: Enter steers, redirects or queues, and the voice button becomes Stop. */
  readonly busy: boolean
  readonly onStop: () => void
  /** The open chat (its queue shows above the composer); null on the new-chat landing. */
  readonly live: LiveSession | null
  /** A question card is open on the chat: a send while it waits is queued. */
  readonly card: boolean
  /** Run a server slash command typed here; its output shows in the chat. */
  readonly onCommand: (line: string) => Promise<void>
}

/** The composer a shell draws. */
export type ComposerSlot = (props: ComposerProps) => ReactNode

const empty = createStore<ResourceState<LiveSession | null>>({ status: 'idle', value: null, scope: null })
const useOpening = (profile: string | null, session: SessionId | null) => {
  const { conversations } = useServices()
  const request = session === null ? null : conversations.opening(profile, session)
  const result = useStore(request?.state ?? empty)
  useEffect(() => {
    if (!request || !session) return
    const { status } = request.state.get()
    if (status === 'idle' || status === 'failed') void request.load(session)
  }, [request, session])
  return {
    live: result.value,
    result,
    retry: () => {
      if (request && session) void request.load(session)
    },
  }
}

/** Observers outside the conversation leave failure presentation and retry to the chat. */
export const useLive = (profile: string | null, session: SessionId | null) =>
  useOpening(profile, session).live

const sender =
  (live: LiveSession, create: boolean): Send =>
  async prompt => {
    await live.send({
      ...prompt,
      ...(create ? { create: { source: 'desktop', cwd: live.initialCwd } } : {}),
    })
  }

export const NewChat = ({
  landing,
  composer,
  profile = null,
}: {
  readonly landing: ReactNode
  readonly composer: ComposerSlot
  /** The agent the chat starts with; null: the window's own. */
  readonly profile?: string | null
}) => {
  const { conversations, navigate, workspace, backends } = useServices()
  const tab = useChatTab()
  const owner = profile === null ? null : { connection: backends.connection, profile }
  const start = async () => {
    const here = tab.profile === (profile ?? backends.home())
    const live = await conversations.start(profile, workspace.directory(tab), here ? tab.project : null)
    if (here) {
      if (workspace.artifacts(tab).selection.get() === 'items')
        workspace.artifacts(live).selection.set('items')
      workspace.tabs.promote(tab, live.id)
    } else navigate({ kind: 'session', session: live.id, owner })
    return live
  }
  const onSend: Send = async prompt => sender(await start(), true)(prompt)
  // A command on the landing opens a chat for its output, as main's does.
  const onCommand = async (line: string): Promise<void> => {
    const here = answerHere(line)
    if (here?.kind === 'model-picker') return tab.models.set(true)
    const live = await start()
    if (here !== null) return live.say(here.command, here.text, 'info')
    const outcome = await live.command(line)
    if (outcome === null) return
    if (outcome.draft !== null) tab.buffer.restore(insertText(emptyDraft, 0, outcome.draft), [])
    if (outcome.session !== null) navigate({ kind: 'session', session: outcome.session, owner })
  }
  return (
    <>
      {landing}
      {composer({
        profile: profile ?? backends.home(),
        onSend,
        openForVoice: start,
        onCommand,
        busy: false,
        onStop: () => undefined,
        live: null,
        card: false,
      })}
    </>
  )
}

const SessionChat = ({
  profile,
  live,
  composer,
  header,
  density = 'full',
}: {
  readonly profile: string
  readonly live: LiveSession
  readonly composer: ComposerSlot
  readonly header?: ReactNode
  readonly density?: ThreadDensity
}) => {
  const busyStore = useMemo(() => derive(live.transcript, t => shownStatus(t).running), [live])
  const busy = useStore(busyStore)
  const stored = useStore(live.transcript, t => t.stored.size > 0 || t.header !== null)
  const { t: copy, workspace, profiles, backends, conversations, toasts } = useServices()
  const tab = useChatTab()
  const focused = useStore(workspace.tabs.active, item => item === tab)
  const verified = useStore(
    profiles.state,
    roster => roster.status === 'ready' && roster.value.profiles.some(item => item.name === profile),
  )
  const scheduled = useStore(live.transcript, t =>
    t.header?.source === 'cron' ? (t.header.ended ? 'closed' : 'running') : null,
  )
  const readOnly = useScheduledResult(live.id, scheduled)
  useEffect(() => {
    if (scheduled === 'closed') return
    let timer: ReturnType<typeof setTimeout>
    let visible = true
    const refresh = async () => {
      // A check that fails gives no verdict; the next tick asks again.
      const verdict = await live.refreshHeader().then(
        found => found,
        () => 'unknown' as const,
      )
      if (
        visible &&
        focused &&
        verified &&
        verdict === 'gone' &&
        backends.attached(profile).get() &&
        conversations.peek(profile, live.id) === live
      ) {
        try {
          workspace.tabs.recoverGone(tab)
        } catch (error) {
          toasts.show({
            kind: 'error',
            message: error instanceof Error ? error.message : copy.t('common.error'),
          })
        }
      }
      if (visible && scheduled === 'running') timer = setTimeout(() => void refresh(), 1500)
    }
    void refresh()
    return () => {
      visible = false
      clearTimeout(timer)
    }
  }, [live, scheduled, focused, verified, tab, backends, conversations, profile, workspace, toasts, copy])
  const card = useStore(live.transcript, t => prompts(t).length > 0)
  useReadReceipt(live, profile)
  const applyCommand = useCommandOutcome(live)
  const onCommand = async (line: string): Promise<void> => {
    const here = answerHere(line)
    if (here?.kind === 'model-picker') return tab.models.set(true)
    if (here !== null) return live.say(here.command, here.text, 'info')
    const [name = ''] = line.trim().split(/\s/, 1)
    // main's desktop draws /rollback from the conversation's rollback.* calls itself.
    if (name === '/rollback') {
      const answer = await rollbackAnswer(
        await backends.client(profile),
        live.id,
        copy,
        line.trim().slice(name.length),
      )
      return live.say(name, answer.text, answer.failed ? 'error' : 'info')
    }
    applyCommand(await live.command(line))
  }
  return (
    <>
      <Thread density={density} header={header} live={live} />
      <ActivityStack key={live.id} live={live} />
      {readOnly ? (
        <div className="inbox-running" role="status">
          {readOnly === 'running' && <>{copy.t('inbox.running')} · </>}
          {copy.t('desktop.readOnlyTranscriptTitle')}
        </div>
      ) : (
        composer({
          profile,
          onSend: sender(live, !stored),
          openForVoice: async () => live,
          onCommand,
          busy,
          onStop: () => stopTurn(live, toasts, copy),
          live,
          card,
        })
      )}
    </>
  )
}

export const OpenChat = ({
  route,
  composer,
  header,
  density = 'full',
}: {
  readonly route: Extract<Route, { kind: 'session' }>
  readonly composer: ComposerSlot
  readonly header?: ReactNode
  readonly density?: ThreadDensity
}) => {
  const { backends, t } = useServices()
  const profile = route.owner?.profile ?? backends.home()
  const { live, result, retry } = useOpening(profile, route.session)
  if (!live && result.status === 'failed')
    return (
      <div role="alert" className="grid min-h-0 flex-1 place-items-center overflow-auto p-6">
        <EmptyState
          className="max-w-md [overflow-wrap:anywhere]"
          title={t.t('desktop.sessionOpenFailed')}
          description={
            result.error instanceof Error ? result.error.message : t.t('desktop.sessionUnavailable')
          }
          action={<Button onClick={retry}>{t.t('common.retry')}</Button>}
        />
      </div>
    )
  if (live === null) return null
  return <SessionChat profile={profile} composer={composer} density={density} header={header} live={live} />
}
