/** Quick Entry submits through the primary window so a prompt has the same live session,
 * journal and owner as an ordinary send. A named target runs in the background. */

import type { QuickEntryResult, QuickEntrySubmission } from '@hermes/desktop-ipc'
import { parseId } from '@hermes/wire'
import { useEffect } from 'react'

import { useServices, type Services } from './services'

const failed = (message: string, retryable = true): QuickEntryResult => ({
  ok: false,
  message: message.slice(0, 2000),
  code: 'send_failed',
  retryable,
})

export const submitQuickEntry = async (
  {
    conversations,
    backends,
    workspace,
    route,
  }: Pick<Services, 'conversations' | 'backends' | 'workspace' | 'route'>,
  { target, text, connection }: QuickEntrySubmission,
): Promise<QuickEntryResult> => {
  if (connection !== undefined && connection !== backends.connection)
    return failed('The active gateway changed. Select a chat on the current gateway.', false)
  const origin = workspace.tabs.active.get()
  const here = route.get()
  const current = target === 'current'
  const named = !current && target !== 'new'
  const session = named
    ? parseId('SessionId', target)
    : current && origin.route.kind === 'session'
      ? origin.route.session
      : null
  if (named && session === null) return failed('The selected chat is unavailable.', false)
  // The recent picker belongs to the gateway's home profile. Current follows the
  // focused pane, including a fresh project draft and any non-default profile.
  const profile = current ? origin.profile : backends.home()
  const cwd = current ? workspace.directory(origin) : workspace.defaultDir.get().value
  const live =
    session === null
      ? await conversations.start(profile, cwd, current ? origin.project : null)
      : await conversations.open(profile, session)
  await live.ready
  const receipt = await live.send({
    text,
    attachments: [],
    ...(session === null ? { create: { source: 'desktop', cwd: live.initialCwd } } : {}),
  })
  if ('refused' in receipt)
    return receipt.unconfirmed
      ? failed('Delivery is unconfirmed. Check the chat before trying again.', false)
      : failed(receipt.refused)
  if (!named && workspace.tabs.active.get() === origin && here === route.get()) {
    const owner =
      backends.connection === 'local' && profile === backends.home()
        ? null
        : { connection: backends.connection, profile }
    workspace.tabs.open({ kind: 'session', session: live.id, owner })
  }
  return { ok: true }
}

export const QuickEntryRelay = () => {
  const services = useServices()
  useEffect(
    () =>
      services.bridge.on('quickEntry.submitted', submission => {
        const ack = (result: QuickEntryResult) =>
          services.bridge.send('quickEntry.ack', { correlationId: submission.correlationId, ...result })
        void submitQuickEntry(services, submission).then(ack, (error: unknown) =>
          ack(failed(error instanceof Error ? error.message : String(error))),
        )
      }),
    [services],
  )
  return null
}
