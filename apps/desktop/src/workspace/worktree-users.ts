import type { WorktreeUse } from '@hermes/desktop-ipc'
import type { Services } from '../app/services'

export function worktreeUsers({ workspace, conversations, sessions, backends }: Services): WorktreeUse[] {
  if (backends.connection !== 'local') throw new Error('Only local worktrees can be removed.')
  const uses: WorktreeUse[] = []
  for (const path of workspace.edits.paths()) uses.push({ kind: 'edit', path })
  for (const tab of workspace.terminals.state.get().tabs) {
    const { cwd } = tab.details.get()
    if (cwd) uses.push({ kind: 'terminal', path: cwd })
  }
  for (const path of conversations.runningFolders()) uses.push({ kind: 'chat', path })
  for (const group of workspace.tabs.state.get().groups) {
    for (const tab of group.tabs) {
      const { route, profile } = tab
      let folder = workspace.directory(tab)
      if (route.kind === 'session') {
        const live = conversations.peek(profile, route.session)
        const header =
          live?.transcript.get().header ??
          sessions(profile)
            .state.get()
            .value?.sessions.find(row => row.id === route.session)
        folder = header ? header.cwd : (live?.initialCwd ?? null)
      }
      if (folder) uses.push({ kind: 'chat', path: folder })
    }
  }
  return uses
}
