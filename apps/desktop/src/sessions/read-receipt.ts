/** A pane can stay mounted while hidden or be one of several views of the same live chat.
 * Acknowledge the row actually shown by the focused view, once per visit or new answer. */
import type { MessageId } from '@hermes/wire'
import { useEffect, useRef, useSyncExternalStore } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import type { Transcript } from '../transcript/types'
// A missing platform icon does not establish that a session was created locally.
const receiptSources = new Set(['desktop', 'cli', 'claude-code', 'codex-cli', 'tui', 'acp', 'api', ''])

const focused = () => !document.hidden && document.hasFocus()
const subscribe = (change: () => void) => {
  window.addEventListener('focus', change)
  window.addEventListener('blur', change)
  document.addEventListener('visibilitychange', change)
  return () => {
    window.removeEventListener('focus', change)
    window.removeEventListener('blur', change)
    document.removeEventListener('visibilitychange', change)
  }
}

/** Seed a first prompt before the reader can leave its running chat. A busy turn can write
 * many intermediate tool messages. Wait for the answer before updating the watermark again. */
const visibleThrough = (t: Transcript): MessageId | null => {
  const id = t.runs.at(-1)?.ids.at(-1)
  const last = id && t.stored.get(id)
  if (!last || (t.turn && last.role !== 'user') || last.display_kind === 'hidden') return null
  return last.id
}

export const useReadReceipt = (live: LiveSession, profile: string) => {
  const { route, backends, sessions } = useServices()
  const selected = useStore(
    route,
    r => r.kind === 'session' && r.session === live.id && (r.owner?.profile ?? backends.home()) === profile,
  )
  const foreground = useSyncExternalStore(subscribe, focused)
  const header = useStore(live.transcript, t => t.header)
  const listed = useStore(sessions(profile).state, s =>
    header ? null : s.value?.sessions.find(row => row.id === live.id),
  )
  const row = header ?? listed
  // The inbox owns scheduled runs. Incoming messaging traffic has a separate acknowledgement policy.
  const eligible = !!row && receiptSources.has(row.source)
  const seen = useStore(live.transcript, visibleThrough)
  const last = useRef<{ chat: LiveSession; message: MessageId } | null>(null)
  useEffect(() => {
    if (!selected) last.current = null
    if (!selected || !foreground || !eligible || !seen) return
    if (last.current?.chat === live && last.current.message === seen) return
    const receipt = { chat: live, message: seen }
    last.current = receipt
    void backends
      .client(profile)
      .then(client => client.call('sessions.update', { session: live.id, unread: false, seen_through: seen }))
      .catch(() => {
        // Retry when revisiting or regaining focus. A dropped acknowledgement should not interrupt a turn.
        if (last.current === receipt) last.current = null
      })
  }, [selected, foreground, eligible, live, profile, backends, seen])
}
