/** A folder on a new chat is a draft, scoped to its profile. On first send its
 * owner becomes the session. A later change arrives through session.updated. */

import type { Bridge } from '@hermes/desktop-ipc'
import type { Project } from '@hermes/wire'
import { projectLists } from './projects'
import { createFilePreferences, samePath } from './project'

import type { Backends } from '../app/backends'
import type { KeyValue } from '../core/kv'
import { createBrowserTabs } from '../browser/tabs'
import { createVideoPlayback } from '../artifacts/playback'
import { createLibrary } from '../artifacts/library'
import { createShelves } from '../artifacts/documents'
import { createResource } from '../core/latest'
import { createStore, derive, NONE } from '../core/store'
import type { createChatTabs } from '../panes/tabs'
import type { createLayout } from '../panes/layout'
import { createReviewTurns } from './review-turns'
import { createTerminals } from './terminals'
import { createFileDrag } from './file-refs'
import { createEdits } from './edits'
import { createRemoteTabs } from './remote-tabs'
import { screenPanel } from './screen'

export const createWorkspace = (
  bridge: Bridge,
  backends: Backends,
  layout: ReturnType<typeof createLayout>,
  tabs: ReturnType<typeof createChatTabs>,
  saved: { readonly kv: KeyValue; readonly profiles: ReadonlySet<string>; readonly awaitingRoster?: boolean },
) => {
  const defaultDir = createResource(async () => (await bridge.invoke('settings.get')).projectDir)
  const local = backends.connection === 'local'
  // A single lightweight git read on a folder change. Diff and untracked file
  // contents are only needed when Review is actually visible.
  const checkout = createResource(async cwd => {
    const root = local ? await bridge.invoke('fs.gitRoot', { path: cwd }) : null
    const trees = root ? await bridge.invoke('git.worktrees', { repo: root }) : NONE
    const here = trees.find(tree => samePath(tree.path, root))
    return { trees, here }
  })
  if (local) bridge.on('settings.changed', settings => defaultDir.push('desktop', settings.projectDir))
  const ready = local ? defaultDir.load('desktop') : Promise.resolve()
  const terminals = createTerminals(
    local && bridge.boot.window.kind === 'main' ? { ...saved, home: backends.home() } : undefined,
  )
  const toggleSidebar = tabs.panels.bind(tabs.state, layout, terminals)
  const screen = screenPanel(backends)
  layout.side.subscribe(screen.close)
  let active = tabs.active.get()
  tabs.active.subscribe(() => {
    const next = tabs.active.get()
    if (next !== active) screen.close()
    active = next
  })
  return {
    tabs,
    browser: createBrowserTabs(),
    worktreeOpen: createStore(false),
    library: createLibrary(backends),
    videoPlayback: createVideoPlayback(saved.kv),
    artifacts: createShelves(),
    draftProfile: derive(tabs.active, tab => (tab.profile === backends.home() ? null : tab.profile)),
    terminals,
    reviewTurns: createReviewTurns(local ? cwd => bridge.invoke('git.revParse', { repo: cwd }) : null),
    edits: createEdits(),
    remoteTabs: createRemoteTabs(backends),
    fileDrag: createFileDrag(local),
    filePreferences: createFilePreferences(local ? saved.kv : undefined),
    layout,
    sidebar: layout.side,
    screen,
    toggleSidebar: () => (screen.view.get() ? screen.close() : toggleSidebar()),
    defaultDir: defaultDir.state,
    projectsFor: projectLists(backends),
    checkout,
    ready,
    directory: (tab = tabs.active.get()): string | null => {
      const chosen = tab.folder.get()
      return chosen === undefined ? defaultDir.state.get().value : chosen
    },
  }
}

export type Workspace = ReturnType<typeof createWorkspace>

/** Longest enclosing folder wins. A sibling with the same prefix is not a descendant. */
export const projectAt = (projects: readonly Project[], cwd: string): Project | null => {
  let best: Project | null = null
  let length = 0
  for (const project of projects) {
    for (const { path } of project.folders) {
      if (path.length <= length) continue
      if (!cwd.startsWith(path)) continue
      if (path !== cwd && !/[\\/]/.test(cwd.charAt(path.length)) && !/[\\/]$/.test(path)) continue
      best = project
      length = path.length
    }
  }
  return best
}

export const leaf = (path: string): string => path.split(/[\\/]/).findLast(Boolean) ?? path
