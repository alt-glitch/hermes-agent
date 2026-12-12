/**
 * The chat a route names, for either shell: the new-chat landing (its composer creates the
 * session on the first Enter and moves the route to it) or an open session's thread with its
 * composer. The live session survives the route change from `/` to `/:id`, so nothing drawn at
 * Enter is lost.
 */

import type { Attachment, BusyMode, SessionId } from '@hermes/wire'
import { useEffect, useMemo, useState, type ReactNode } from 'react'

import { useChatTab } from '../app/chat-profile'
import type { Route } from '../app/routes'
import { useServices } from '../app/services'
import { useScheduledResult } from '../inbox/context'
import { derive } from '../core/store'
import { useStore } from '../core/react'
import { useReadReceipt } from '../sessions/read-receipt'
import type { LiveSession } from '../session/live'
import { prompts, shownStatus } from '../transcript/view'
import { Thread, type ThreadDensity } from './thread'
import { ActivityStack } from './activity'

export type ChatRoute = Extract<Route, { kind: 'new-chat' | 'session' }>

/** Send the text and files (how, while a turn runs); resolves false when it was refused (both stay). */
export type Send = (
  text: string,
  attachments: readonly Attachment[],
  mode: BusyMode | null,
  prepared: () => void,
  skill?: boolean,
  contextPaths?: readonly string[],
) => Promise<boolean>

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

/** The open conversation for a session (none for null), opened (and followed) on first use. */
export const useLive = (profile: string | null, session: SessionId | null): LiveSession | null => {
  const { conversations } = useServices()
  const [live, setLive] = useState<LiveSession | null>(() =>
    session === null ? null : conversations.peek(profile, session),
  )
  useEffect(() => {
    if (session === null) return undefined
    let current = true
    const known = conversations.peek(profile, session)
    if (known !== null) setLive(known)
    else void conversations.open(profile, session).then(opened => current && setLive(opened))
    return () => {
      current = false
    }
  }, [conversations, profile, session])
  // Profiles may have chats with identical ids. Never render the previous owner's session while opening.
  return session !== null && live === conversations.peek(profile, session) ? live : null
}

/** Send from a composer into `live`; false when the server refused. */
const sender =
  (live: LiveSession, create: boolean): Send =>
  async (text, attachments, mode, prepared, skill, contextPaths) => {
    const receipt = await live.send({
      text,
      attachments,
      prepared,
      ...(skill ? { skill } : {}),
      ...(contextPaths ? { contextPaths } : {}),
      ...(mode === null ? {} : { mode }),
      ...(create ? { create: { source: 'desktop', cwd: live.initialCwd } } : {}),
    })
    return !('refused' in receipt) || receipt.unconfirmed === true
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
    if (here) workspace.tabs.promote(tab, live.id)
    else navigate({ kind: 'session', session: live.id, owner })
    return live
  }
  const onSend: Send = async (text, attachments, _mode, prepared, skill, contextPaths) => {
    const live = await start()
    return sender(live, true)(text, attachments, null, prepared, skill, contextPaths)
  }
  // A command on the landing opens a chat for its output, as main's does.
  const onCommand = async (line: string): Promise<void> => {
    const live = await start()
    const opened = await live.command(line)
    if (opened !== null) navigate({ kind: 'session', session: opened, owner })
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
  const { t: copy } = useServices()
  const scheduled = useStore(live.transcript, t =>
    t.header?.source === 'cron' ? (t.header.ended ? 'closed' : 'running') : null,
  )
  const readOnly = useScheduledResult(live.id, scheduled)
  useEffect(() => {
    if (scheduled === 'closed') return
    let timer: ReturnType<typeof setTimeout>
    let visible = true
    const refresh = async () => {
      await live.refreshScheduledRun().catch(() => undefined)
      if (visible && scheduled === 'running') timer = setTimeout(() => void refresh(), 1500)
    }
    void refresh()
    return () => {
      visible = false
      clearTimeout(timer)
    }
  }, [live, scheduled])
  const card = useStore(live.transcript, t => prompts(t).length > 0)
  const { navigate } = useServices()
  const tab = useChatTab()
  useReadReceipt(live, profile)
  const onCommand = async (line: string): Promise<void> => {
    const opened = await live.command(line)
    const here = tab.route
    if (opened !== null && opened !== live.id)
      navigate({ kind: 'session', session: opened, owner: here.kind === 'session' ? here.owner : null })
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
          onStop: () => void live.interrupt().catch(() => undefined),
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
  const { backends } = useServices()
  const profile = route.owner?.profile ?? backends.home()
  const live = useLive(profile, route.session)
  if (live === null) return null
  return <SessionChat profile={profile} composer={composer} density={density} header={header} live={live} />
}
