/** A sidebar page comes from one gateway and may mix profiles with identical ids. */
import type { Session, SessionId } from '@hermes/wire'
import type { ProfileSession } from './every-profile'

export interface BranchGroup {
  readonly item: ProfileSession
  readonly branches: readonly ProfileSession[]
}

/** A fork initially shares its parent's preview. Its first separate question makes
 * the row distinguishable, but a title chosen by the user always takes priority. */
export const branchLabel = (session: Session, parent?: Session) => {
  if (!session.parent) return null
  const title = session.title?.trim()
  if (title && session.title_source === 'user') return null
  const preview = session.preview.trim()
  const prompt =
    session.first_branch_message?.trim() || (parent && preview !== parent.preview.trim() ? preview : null)
  if (!prompt) return null
  if (!title || session.title_source === 'derived') return prompt
  // Older homes can carry generated titles without provenance.
  const base = parent?.title?.trim().toLowerCase()
  const name = title.toLowerCase()
  if (base && (name === base || name === base + ' fork' || name.replace(/\s+#\d+$/, '') === base))
    return prompt
  return /^(?:branch(?:\s*#\d+)?$|(?:draft|entwurf|brouillon|borrador|черновик|下書き|草稿|مسودة)\s*[:：])/i.test(
    title,
  )
    ? prompt
    : null
}

export const collapsedBranches = (rows: readonly ProfileSession[], selected: SessionId | null) =>
  rows.filter(({ session }, index) => index < 2 || session.id === selected)

/** Key each group by its first hit so it takes that hit's place in date/ranking order. While
 * searching, a loaded parent can give context to the match without bringing in its siblings. */
export const branchGroups = (rows: readonly ProfileSession[], context: readonly ProfileSession[] = []) => {
  const profiles = new Map<string, Map<SessionId, ProfileSession>>()
  for (const row of [...context, ...rows]) {
    const index = profiles.get(row.profile) ?? new Map<SessionId, ProfileSession>()
    index.set(row.session.id, row)
    profiles.set(row.profile, index)
  }

  const roots = new Map<ProfileSession, ProfileSession>()
  const rootOf = (row: ProfileSession): ProfileSession => {
    const index = profiles.get(row.profile)
    const path = new Set<ProfileSession>()
    let root = row
    while (root.session.parent) {
      const known = roots.get(root)
      if (known) {
        root = known
        break
      }
      // A broken parent ring in an old home must not eat any of its rows.
      if (path.has(root)) return row
      path.add(root)
      const parent = index?.get(root.session.parent)
      if (!parent) break
      root = parent
    }
    for (const visited of path) roots.set(visited, root)
    return root
  }

  const groups = new Map<ProfileSession, BranchGroup>()
  const children = new Map<ProfileSession, ProfileSession[]>()
  for (const row of rows) {
    const item = rootOf(row)
    let branches = children.get(item)
    if (!branches) {
      branches = []
      children.set(item, branches)
      groups.set(row, { item, branches })
    }
    if (row !== item) branches.push(row)
  }
  return groups
}
