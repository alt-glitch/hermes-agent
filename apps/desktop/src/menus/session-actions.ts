/**
 * What a chat row's menu does to a chat, on the chat's own profile server. Every write is
 * followed by a reload of that profile's list, so the row shows what the server stored (a rename
 * the server trimmed, a pin it refused) rather than what we asked for.
 */

import type { ProfileId } from '@hermes/desktop-ipc'
import { newRequestId, newSessionId, type SessionId } from '@hermes/wire'

import type { Services } from '../app/services'

export interface ChatRef {
  readonly profile: string
  readonly session: string
}

const write = async (
  services: Services,
  chat: ChatRef,
  change: { title?: string | null; pinned?: boolean; archived?: boolean },
): Promise<void> => {
  const client = await services.backends.client(chat.profile)
  try {
    await client.call('sessions.update', { session: chat.session as SessionId, ...change })
  } finally {
    void services.sessions(chat.profile).load(chat.profile)
  }
}

/** An empty name clears the title (the list then shows the first message). */
export const renameChat = (services: Services, chat: ChatRef, title: string): Promise<void> =>
  write(services, chat, { title: title.trim() === '' ? null : title.trim() })

export const pinChat = (services: Services, chat: ChatRef, pinned: boolean): Promise<void> =>
  write(services, chat, { pinned })

/** An archived chat leaves the list; if it is open, the window moves to a new chat. */
export const archiveChat = async (services: Services, chat: ChatRef): Promise<void> => {
  await write(services, chat, { archived: true })
  leaveIfOpen(services, chat)
}

export const deleteChat = async (services: Services, chat: ChatRef): Promise<void> => {
  const client = await services.backends.client(chat.profile)
  try {
    await client.call('sessions.delete', { session: chat.session as SessionId })
  } finally {
    void services.sessions(chat.profile).load(chat.profile)
  }
  leaveIfOpen(services, chat)
}

/** A copy of the whole chat under a new id, opened. */
export const branchChat = async (services: Services, chat: ChatRef): Promise<void> => {
  const client = await services.backends.client(chat.profile)
  const branch = await client.call('sessions.branch', {
    session: chat.session as SessionId,
    request: newRequestId(),
    new_session: newSessionId(),
  })
  void services.sessions(chat.profile).load(chat.profile)
  services.navigate({ kind: 'session', session: branch.id, owner: ownerOf(services, chat.profile) })
}

/** The chat as Markdown, saved where the user picks. */
export const exportChat = async (services: Services, chat: ChatRef): Promise<void> => {
  const client = await services.backends.client(chat.profile)
  const file = await client.call('sessions.export', {
    session: chat.session as SessionId,
    format: 'markdown',
  })
  const path = await services.bridge.invoke('dialog.save', {
    defaultName: file.filename,
    filters: [{ name: 'Markdown', extensions: ['md'] }],
  })
  if (path !== null) await services.bridge.invoke('file.write', { path, text: file.content })
}

export const copyChatId = (services: Services, chat: ChatRef): void =>
  services.bridge.send('clipboard.writeText', { text: chat.session })

export const openChat = (services: Services, chat: ChatRef): void =>
  services.navigate({ kind: 'session', session: chat.session, owner: ownerOf(services, chat.profile) })

export const openChatWindow = (services: Services, chat: ChatRef): Promise<void> =>
  services.bridge.invoke('window.openSession', {
    sessionId: chat.session,
    profile: chat.profile as ProfileId,
  })

const ownerOf = (services: Services, profile: string) =>
  profile === services.backends.home() ? null : { connection: 'local', profile }

const leaveIfOpen = (services: Services, chat: ChatRef): void => {
  const route = services.route.get()
  if (route.kind === 'session' && route.session === chat.session) services.navigate({ kind: 'new-chat' })
}
