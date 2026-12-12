/**
 * What other windows ask of the main window. Quick Entry's prompt (`quickEntry.submitted`) is sent
 * here, from the main window's own conversations, so it is journaled and shown like any prompt:
 * into the chat it names, the chat open now (`current`), or a new chat; the main window answers
 * with `quickEntry.ack` (main's main process times the hand-off out and reports late results).
 */

import { parseId } from '@hermes/wire'
import { useEffect } from 'react'

import { useServices } from './services'

export const QuickEntryRelay = () => {
  const { bridge, conversations, navigate, route, workspace } = useServices()
  useEffect(
    () =>
      bridge.on('quickEntry.submitted', submission => {
        const current = route.get()
        const named =
          submission.target !== 'current' && submission.target !== 'new'
            ? parseId('SessionId', submission.target)
            : null
        const session =
          named ?? (submission.target === 'current' && current.kind === 'session' ? current.session : null)
        const ack = (ok: boolean, message?: string): void =>
          bridge.send('quickEntry.ack', {
            correlationId: submission.correlationId,
            ok,
            ...(ok ? {} : { code: 'send_failed', message: message ?? '', retryable: true }),
          })
        void (async () => {
          const live =
            session === null
              ? await conversations.start(null, workspace.defaultDir.get().value)
              : await conversations.open(null, session)
          navigate({ kind: 'session', session: live.id, owner: null })
          const receipt = await live.send({
            text: submission.text,
            attachments: [],
            ...(session === null ? { create: { source: 'desktop', cwd: live.initialCwd } } : {}),
          })
          ack(!('refused' in receipt), 'refused' in receipt ? receipt.refused : undefined)
        })().catch(error => ack(false, String(error)))
      }),
    [bridge, conversations, navigate, route, workspace],
  )
  return null
}
