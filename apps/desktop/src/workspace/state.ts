/** A folder on a new chat is a draft, scoped to its profile. On first send its
 * owner becomes the session. A later change arrives through session.updated. */

import type { Bridge } from '@hermes/desktop-ipc'
import type { Project, Projects } from '@hermes/wire'

import type { Backends } from '../app/backends'
import { createResource } from '../core/latest'
import { createStore } from '../core/store'
import type { createLayout } from '../panes/layout'
import { createTerminals } from './terminals'
import { createEdits } from './edits'

interface Draft {
  readonly profile: string
  /** null is an explicit Home, even if a default project is configured. */
  readonly cwd: string | null
}

export const createWorkspace = (
  bridge: Bridge,
  backends: Backends,
  layout: ReturnType<typeof createLayout>,
) => {
  const draft = createStore<Draft | null>(null)
  const defaultDir = createResource(async () => (await bridge.invoke('settings.get')).projectDir)
  const projects = createResource<Projects>(async profile =>
    (await backends.client(profile)).call('projects.list'),
  )
  bridge.on('settings.changed', settings => defaultDir.push('desktop', settings.projectDir))
  const ready = defaultDir.load('desktop')
  return {
    draft,
    draftProfile: createStore<string | null>(null),
    terminals: createTerminals(),
    edits: createEdits(),
    layout,
    sidebar: layout.side,
    defaultDir: defaultDir.state,
    projects,
    ready,
    directory: (profile: string): string | null => {
      const chosen = draft.get()
      return chosen?.profile === profile ? chosen.cwd : defaultDir.state.get().value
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
