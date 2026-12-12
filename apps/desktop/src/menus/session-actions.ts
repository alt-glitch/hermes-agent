/** Chat actions always go to the profile that owns the row, even from a cross-profile search. */
import type { Edge } from '../panes/split'
import {
  newRequestId,
  newSessionId,
  type Project,
  type ProjectMove,
  type SessionId,
  type UpdateSession,
  type WireClient,
} from '@hermes/wire'
import type { Services } from '../app/services'
import { owner } from '../core/ids'
import { expandProject } from '../sessions/project-groups'
import type { MessageKey } from '../i18n/types'

export interface ChatRef {
  readonly profile: string
  readonly session: SessionId
}

const route = (services: Services, chat: ChatRef) => {
  const { connection, home } = services.backends
  return {
    kind: 'session' as const,
    session: chat.session,
    owner: connection === 'local' && chat.profile === home() ? null : owner(connection, chat.profile),
  }
}

/** Menu actions lack a dialog to surface errors. Rename and delete use their own dialog. */
export const runAction = async (
  services: Services,
  label: MessageKey,
  action: () => Promise<void>,
): Promise<void> => {
  try {
    await action()
  } catch (error) {
    services.toasts.show({
      kind: 'error',
      title: services.t.t(label),
      message: error instanceof Error ? error.message : String(error),
    })
  }
}

const refresh = (services: Services, profile: string) => {
  void services.sessions(profile).load(profile)
  const archive = services.archivedSessions(profile)
  if (archive.state.get().status !== 'idle') void archive.load(profile)
}

const write = async (
  services: Services,
  chat: ChatRef,
  change: Omit<UpdateSession, 'session'>,
): Promise<void> => {
  const client = await services.backends.client(chat.profile)
  try {
    await client.call('sessions.update', { session: chat.session, ...change })
  } finally {
    refresh(services, chat.profile)
  }
}

export const renameChat = (services: Services, chat: ChatRef, title: string): Promise<void> =>
  write(services, chat, { title: title.trim() })

export const pinChat = (services: Services, chat: ChatRef, pinned: boolean): Promise<void> =>
  runAction(services, 'common.error', () => write(services, chat, { pinned }))

export const markChat = (services: Services, chat: ChatRef, unread: boolean): Promise<void> =>
  runAction(services, 'sidebar.row.unreadFailed', () => write(services, chat, { unread }))

/** Acknowledge the loaded conversations, including folded profiles. Refresh once per profile. */
export const markLoadedRead = (services: Services): Promise<void> => {
  const work = new Map<string, Set<SessionId>>()
  const lists = services.sessionView.get().archived
    ? [services.sessions, services.archivedSessions]
    : [services.sessions]
  for (const list of lists) {
    for (const [profile, resource] of list.loaded()) {
      for (const row of resource.state.get().value?.sessions ?? []) {
        if (!row.unread) continue
        const ids = work.get(profile) ?? new Set<SessionId>()
        ids.add(row.id)
        work.set(profile, ids)
      }
    }
  }
  return runAction(services, 'sidebar.row.unreadFailed', async () => {
    await Promise.all(
      [...work].map(async ([profile, ids]) => {
        const client = await services.backends.client(profile)
        try {
          // One outstanding mutation at a time on each profile.
          for (const session of ids) {
            // oxlint-disable-next-line no-await-in-loop
            await client.call('sessions.update', { session, unread: false })
          }
        } finally {
          refresh(services, profile)
        }
      }),
    )
  })
}

export const moveChat = (
  services: Services,
  chat: ChatRef,
  target: { project: ProjectMove } | { cwd: string },
  name: string | null,
) =>
  runAction(services, 'sidebar.projects.moveFailed', async () => {
    await write(services, chat, target)
    const message = name ? services.t.t('sidebar.projects.movedTo', { name }) : 'Removed from project.'
    if ('cwd' in target) {
      services.toasts.show({ kind: 'success', message })
      return
    }
    const destination = target.project.target
    if (destination)
      await runAction(services, 'common.error', () => expandProject(services, chat.profile, destination))
    services.toasts.show({
      kind: name ? 'success' : 'info',
      message,
      action: {
        label: 'Undo',
        run: () =>
          void runAction(services, 'sidebar.projects.moveFailed', () =>
            write(services, chat, {
              project: { expected: target.project.target, target: target.project.expected },
            }),
          ),
      },
    })
  })

export interface ProjectChat extends ChatRef {
  readonly title: string
  readonly previous: string | null
}

/** Explicit removal and Undo both require the exact project the user saw.
 * A failed refresh or an absent list row never releases a draft. */
export const deleteProject = async (
  services: Services,
  client: WireClient,
  profile: string,
  project: Project,
) => {
  const { workspace } = services
  try {
    const result = await client.call('projects.delete', { id: project.id, expected: project })
    if (!result.deleted) throw new Error('The project no longer exists in this profile.')
  } finally {
    void workspace.projectsFor(profile).reload()
  }
  // A local persistence error cannot undo the confirmed deletion.
  await runAction(services, 'common.error', async () => workspace.tabs.detachProject(profile, project.id))
}

/** Creating a project is independent of filing a chat. On a refused move the project
 * still exists. Undo must never rewrite a filing belonging to somebody else's move. */
export const createProject = async (
  services: Services,
  profile: string,
  name: string,
  folder: string | null,
  chat?: ProjectChat,
) => {
  const client = await services.backends.client(profile)
  const project = await client.call('projects.create', { name, folder })
  const list = services.workspace.projectsFor(profile)
  void list.reload()
  await runAction(services, 'common.error', () => expandProject(services, profile, project.id))
  let moved = false
  if (chat) {
    await runAction(services, 'sidebar.projects.moveFailed', async () => {
      await write(services, chat, { project: { expected: chat.previous, target: project.id } })
      moved = true
    })
  }
  services.toasts.show({
    kind: 'success',
    message: project.name + ' created.',
    action: {
      label: 'Undo',
      run: () =>
        void runAction(services, 'common.error', async () => {
          if (chat && moved)
            await write(services, chat, { project: { expected: project.id, target: chat.previous } })
          await deleteProject(services, client, profile, project)
        }),
    },
  })
}

export const archiveChat = (services: Services, chat: ChatRef, archived: boolean): Promise<void> =>
  runAction(services, archived ? 'desktop.archiveFailed' : 'desktop.unarchiveFailed', async () => {
    await write(services, chat, { archived })
    if (archived) services.workspace.tabs.forget(chat.profile, chat.session)
    services.toasts.show({
      kind: 'success',
      message: services.t.t(archived ? 'desktop.archived' : 'desktop.restored'),
    })
  })

export const deleteChat = async (services: Services, chat: ChatRef): Promise<void> => {
  const client = await services.backends.client(chat.profile)
  try {
    await client.call('sessions.delete', { session: chat.session })
  } finally {
    refresh(services, chat.profile)
  }
  services.workspace.tabs.forget(chat.profile, chat.session)
}

export const branchChat = (services: Services, chat: ChatRef): Promise<void> =>
  runAction(services, 'desktop.branchFailed', async () => {
    const client = await services.backends.client(chat.profile)
    const branch = await client.call('sessions.branch', {
      session: chat.session,
      request: newRequestId(),
      new_session: newSessionId(),
    })
    refresh(services, chat.profile)
    openChatTab(services, { ...chat, session: branch.id })
  })

export const exportChat = (
  services: Services,
  chat: ChatRef,
  format: 'json' | 'markdown' = 'json',
): Promise<void> =>
  runAction(services, 'desktop.sessionExportFailed', async () => {
    const client = await services.backends.client(chat.profile)
    const file = await client.call('sessions.export', { session: chat.session, format })
    const path = await services.bridge.invoke('dialog.save', {
      defaultName: file.filename,
      filters: [
        format === 'json' ? { name: 'JSON', extensions: ['json'] } : { name: 'Markdown', extensions: ['md'] },
      ],
    })
    if (path === null) return
    await services.bridge.invoke('file.write', { path, text: file.content })
    services.toasts.show({ kind: 'success', message: services.t.t('desktop.sessionExported') })
  })

export const copyChatId = (services: Services, chat: ChatRef): void =>
  services.bridge.send('clipboard.writeText', { text: chat.session })

export const openChat = (services: Services, chat: ChatRef): void => services.navigate(route(services, chat))

export const openChatTab = (services: Services, chat: ChatRef, split?: Edge): void =>
  services.workspace.tabs.open(route(services, chat), split)

export const openChatWindow = (services: Services, chat: ChatRef): Promise<void> =>
  runAction(services, 'desktop.sessionOpenFailed', () =>
    services.bridge.invoke('window.openSession', {
      ...(services.backends.terminal
        ? {
            target: {
              gateway: services.backends.connection,
              generation: services.backends.terminal.generation,
            },
          }
        : {}),
      sessionId: chat.session,
      profile: owner(services.backends.connection, chat.profile).profile,
    }),
  )

export const resumeTerminal = (services: Services, chat: ChatRef, cwd: string | null) =>
  runAction(services, 'sidebar.row.openInTerminal', () =>
    services.bridge.invoke('window.openInTerminal', {
      sessionId: chat.session,
      profile: owner(services.backends.connection, chat.profile).profile,
      cwd: cwd || null,
    }),
  )
