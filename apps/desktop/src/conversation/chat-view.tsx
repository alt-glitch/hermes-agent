/**
 * The chat a route names, for either shell: the new-chat landing (its composer creates the
 * session on the first Enter and moves the route to it) or an open session's thread with its
 * composer. The live session survives the route change from `/` to `/:id`, so nothing drawn at
 * Enter is lost.
 */

import type { Attachment, SessionId } from '@hermes/wire'
import { useEffect, useMemo, useState, type ReactNode } from 'react'

import type { Route } from '../app/routes'
import { useServices } from '../app/services'
import { derive } from '../core/store'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import { shownStatus } from '../transcript/view'
import { Thread, type ThreadDensity } from './thread'

export type ChatRoute = Extract<Route, { kind: 'new-chat' | 'session' }>

/** The composer a shell draws, given what it needs to send and stop. */
export type ComposerSlot = (props: {
  readonly onSend: (text: string, attachments: readonly Attachment[]) => Promise<boolean>
  readonly busy: boolean
  readonly onStop: () => void
}) => ReactNode

/** The open conversation for a session, opened (and followed) on first use. */
export const useLive = (profile: string | null, session: string): LiveSession | null => {
  const { conversations } = useServices()
  const [live, setLive] = useState<LiveSession | null>(() =>
    conversations.peek(profile, session as SessionId),
  )
  useEffect(() => {
    let current = true
    const known = conversations.peek(profile, session as SessionId)
    if (known !== null) setLive(known)
    else void conversations.open(profile, session as SessionId).then(opened => current && setLive(opened))
    return () => {
      current = false
    }
  }, [conversations, profile, session])
  return live?.id === session ? live : null
}

/** Send from a composer into `live`; false when the server refused. */
const sender =
  (live: LiveSession, create: boolean) =>
  async (text: string, attachments: readonly Attachment[]): Promise<boolean> => {
    const receipt = await live.send({
      text,
      attachments,
      ...(create ? { create: { source: 'desktop' } } : {}),
    })
    return !('refused' in receipt)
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
  const { conversations, navigate } = useServices()
  const onSend = async (text: string, attachments: readonly Attachment[]): Promise<boolean> => {
    const live = await conversations.start(profile)
    navigate({
      kind: 'session',
      session: live.id,
      owner: profile === null ? null : { connection: 'local', profile },
    })
    return sender(live, true)(text, attachments)
  }
  return (
    <>
      {landing}
      {composer({ onSend, busy: false, onStop: () => undefined })}
    </>
  )
}

const SessionChat = ({
  live,
  composer,
  header,
  density = 'full',
}: {
  readonly live: LiveSession
  readonly composer: ComposerSlot
  readonly header?: ReactNode
  readonly density?: ThreadDensity
}) => {
  const busyStore = useMemo(() => derive(live.transcript, t => shownStatus(t).running), [live])
  const busy = useStore(busyStore)
  const stored = useStore(live.transcript, t => t.stored.size > 0 || t.header !== null)
  return (
    <>
      <Thread density={density} header={header} live={live} />
      {composer({
        onSend: sender(live, !stored),
        busy,
        onStop: () => void live.interrupt().catch(() => undefined),
      })}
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
  const live = useLive(route.owner?.profile ?? null, route.session)
  if (live === null) return null
  return <SessionChat composer={composer} density={density} header={header} live={live} />
}
