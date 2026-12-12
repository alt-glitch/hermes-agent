import type { Child, ChildState, Delegation, SessionId } from '@hermes/wire'

export const active = (state: ChildState) => state.kind === 'running' || state.kind === 'queued'

export interface Group {
  readonly delegation: Delegation
  readonly depth: number
  readonly workers: readonly Child[]
}

/** Show live work throughout this profile, but only the viewed chat's finished tasks.
 * Use real parent links, even when two delegations start at the same time. */
export const spawnTree = (
  chats: ReadonlyMap<SessionId, readonly Delegation[]>,
  current: SessionId | null,
): Group[] => {
  const children = new Set<SessionId>()
  const visible = new Map<SessionId, Group[]>()
  for (const [session, trees] of chats) {
    const groups: Group[] = []
    for (const delegation of trees) {
      const workers = delegation.children.filter(child => session === current || active(child.state))
      if (workers.length === 0) continue
      for (const worker of workers) if (worker.session) children.add(worker.session)
      groups.push({ delegation, depth: 0, workers })
    }
    if (groups.length) visible.set(session, groups)
  }

  const ordered: Group[] = []
  const visit = (session: SessionId, depth: number) => {
    const groups = visible.get(session)
    if (!groups) return
    visible.delete(session)
    for (const group of groups) {
      ordered.push({ ...group, depth })
      for (const worker of group.workers) if (worker.session) visit(worker.session, depth + 1)
    }
  }
  for (const session of visible.keys()) if (!children.has(session)) visit(session, 0)
  // A recovered cycle should still display each group once.
  for (const session of visible.keys()) visit(session, 0)
  return ordered
}
