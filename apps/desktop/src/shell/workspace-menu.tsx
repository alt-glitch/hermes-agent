/**
 * The status bar's folder chip and its menu, for both shells (main's `workspace-statusbar-item.tsx`):
 * the chip names the focused chat's folder (its last segment) or Home; the menu starts a chat at
 * Home, changes where a new chat starts, copies the folder's path and opens it in the file manager.
 *
 * Moving an existing chat to another folder is main's `session.cwd.set`; the wire has no verb for
 * it yet (asked of the agent lead as `sessions.update{cwd}` in `plans/agent.md`), so for an open
 * session the menu offers what does not change it: Home starts a new chat, and the path actions.
 * Main's project list (its projects store and repo scan) has no counterpart on the wire either.
 */

import type { ReactNode } from 'react'

import { useServices } from '../app/services'
import { folderLeaf, newChatCwd, workspaceOf, type Workspace } from '../app/workspace'
import { useStore } from '../core/react'
import type { ReadStore } from '../core/store'
import type { Transcript } from '../transcript/types'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '../ui/dropdown-menu'
import { Codicon } from '../ui/icon'
import { Tip } from '../ui/tooltip'

const NO_TRANSCRIPT: ReadStore<Transcript | null> = { get: () => null, subscribe: () => () => undefined }

/** The focused chat's folder, and whether that chat is still a new one (not started on the server). */
export const useWorkspace = (): { readonly workspace: Workspace; readonly draft: boolean } => {
  const { focusedChat, backends, sessions, conversations, newChatFolder, projectDir } = useServices()
  const focus = useStore(focusedChat)
  const folder = useStore(newChatFolder)
  const defaultDir = useStore(projectDir)
  const profile = focus.kind === 'session' ? (focus.profile ?? backends.home()) : backends.home()
  const session = focus.kind === 'session' ? focus.session : null
  const live = session === null ? null : conversations.peek(profile, session)
  const header = useStore(live?.transcript ?? NO_TRANSCRIPT, t => t?.header?.cwd ?? null)
  const row = useStore(sessions(profile).state, state =>
    session === null ? null : (state.value?.sessions.find(s => s.id === session)?.cwd ?? null),
  )
  if (session === null) return { workspace: workspaceOf(newChatCwd(folder, defaultDir)), draft: true }
  return { workspace: workspaceOf(header ?? row), draft: false }
}

/** The chip's label: the folder's last segment, or Home. */
export const useWorkspaceLabel = (workspace: Workspace): string => {
  const { t } = useServices()
  return workspace.kind === 'home' ? t.t('sidebar.projects.home') : folderLeaf(workspace.path)
}

export const WorkspaceMenu = ({
  workspace,
  draft,
  className,
  ariaLabel,
  children,
}: {
  readonly workspace: Workspace
  readonly draft: boolean
  readonly className: string
  /** The trigger's accessible name when its content does not say it. */
  readonly ariaLabel?: string | undefined
  readonly children: ReactNode
}) => {
  const { t, bridge, navigate, newChatFolder, toasts } = useServices()
  const home = workspace.kind === 'home'
  const title = home ? t.t('sidebar.projects.home') : workspace.path
  const chooseFolder = async (): Promise<void> => {
    const [picked] = await bridge.invoke('dialog.open', {
      mode: 'directory',
      multiple: false,
      title: t.t('rightSidebar.changeCwdTitle'),
    })
    if (picked !== undefined) newChatFolder.set({ kind: 'folder', path: picked.path })
  }
  const startAtHome = (): void => {
    newChatFolder.set({ kind: 'home' })
    if (!draft) navigate({ kind: 'new-chat' })
  }
  return (
    <DropdownMenu>
      <Tip label={title}>
        <DropdownMenuTrigger asChild>
          <button aria-label={ariaLabel} className={className} type="button">
            {children}
          </button>
        </DropdownMenuTrigger>
      </Tip>
      <DropdownMenuContent align="start" side="top" sideOffset={6}>
        <DropdownMenuItem disabled={home && draft} onSelect={startAtHome}>
          <Codicon name="home" size="0.875rem" />
          {t.t('sidebar.projects.home')}
          {home && <Codicon className="ml-auto" name="check" size="0.75rem" />}
        </DropdownMenuItem>
        {draft && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => void chooseFolder()}>
              <Codicon name="folder-opened" size="0.875rem" />
              {t.t('rightSidebar.changeCwdTitle')}
            </DropdownMenuItem>
          </>
        )}
        {workspace.kind === 'folder' && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onSelect={() => {
                bridge.send('clipboard.writeText', { text: workspace.path })
                toasts.show({ id: 'workspace-path', kind: 'success', message: t.t('fileMenu.pathCopied') })
              }}
              title={workspace.path}
            >
              {t.t('fileMenu.copyPath')}
            </DropdownMenuItem>
            <DropdownMenuItem
              onSelect={() => bridge.send('shell.reveal', { path: workspace.path })}
              title={workspace.path}
            >
              {t.t('fileMenu.revealFileManager')}
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
