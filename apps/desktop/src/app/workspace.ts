/**
 * The folder a chat works in, as the status bar's folder chip shows it (main's
 * `workspace-statusbar-item.tsx`): the focused chat's folder, or Home when it has none. On a page
 * (settings, profiles) the chip keeps naming the chat the window showed last, as main's
 * `$focusedWorkspaceCwd` does. A new chat has no session yet: it starts where the user pointed it,
 * else in the desktop's default project directory, else in the core's default (Home).
 */

import type { SessionId } from '@hermes/wire'

import type { Route } from './routes'

/** The chat the window showed last; a page route leaves it as it was. */
export type FocusedChat =
  | { readonly kind: 'new-chat' }
  | { readonly kind: 'session'; readonly profile: string | null; readonly session: SessionId }

/** Where the next new chat starts. */
export type NewChatFolder =
  /** The default project directory when one is set, else Home. */
  | { readonly kind: 'default' }
  /** Home, chosen from the chip's menu even with a default project directory set. */
  | { readonly kind: 'home' }
  | { readonly kind: 'folder'; readonly path: string }

/** What the chip names. */
export type Workspace = { readonly kind: 'home' } | { readonly kind: 'folder'; readonly path: string }

/** The chat `route` focuses; null for a page, which keeps the previous one. */
export const focusOf = (route: Route): FocusedChat | null => {
  switch (route.kind) {
    case 'new-chat':
      return { kind: 'new-chat' }
    case 'session':
      return { kind: 'session', profile: route.owner?.profile ?? null, session: route.session }
    case 'page':
    case 'extension':
      return null
  }
}

/** The folder a new chat starts in; null: the core's default (the user's home folder). */
export const newChatCwd = (folder: NewChatFolder, projectDir: string | null): string | null => {
  switch (folder.kind) {
    case 'default':
      return projectDir
    case 'home':
      return null
    case 'folder':
      return folder.path
  }
}

/** A folder path as the chip names it; an empty or missing one is Home. */
export const workspaceOf = (cwd: string | null | undefined): Workspace =>
  cwd === null || cwd === undefined || cwd.trim() === '' ? { kind: 'home' } : { kind: 'folder', path: cwd }

/** The last segment of a folder path (`/home/user/project` -> `project`), as the chip's label. */
export const folderLeaf = (path: string): string => path.split(/[\\/]/).findLast(Boolean) ?? path
