/** Portal files a conversation by explicit membership, then by its closest project
 * folder. An empty project id is the user's explicit choice to stay out of a project. */
import { isJsonObject, parseJson, type Project, type Session, type SessionId } from '@hermes/wire'
import type { Services } from '../app/services'
import { owner, ownerKey } from '../core/ids'
import { projectAt } from '../workspace/state'
import type { ProfileSession } from './every-profile'

export const fileProjects = (
  projects: readonly Project[],
  rows: readonly ProfileSession[],
  listed: readonly Session[],
) => {
  const groups = new Map<Project, ProfileSession[]>()
  const loose: ProfileSession[] = []
  const index = new Map<string, Project>(projects.map(project => [project.id, project]))
  const chats = new Map(listed.map(row => [row.id, row]))
  for (const { session } of rows) chats.set(session.id, session)
  const known = new Map<SessionId, Project | null>()
  const filing = (row: Session) => {
    const path = new Set<SessionId>()
    let item: Session | undefined = row
    let project: Project | null = null
    // A branch with no own filing or folder stays with its parent. Broken older
    // homes can contain cycles. Resolve each path once, without recursion.
    while (item && !path.has(item.id)) {
      if (known.has(item.id)) {
        project = known.get(item.id) ?? null
        break
      }
      path.add(item.id)
      if (item.project !== null) {
        project = index.get(item.project) ?? null
        break
      }
      project = item.cwd ? projectAt(projects, item.cwd) : null
      if (project || !item.parent) break
      item = chats.get(item.parent)
    }
    for (const id of path) known.set(id, project)
    return project
  }
  for (const project of projects) groups.set(project, [])
  for (const row of rows) {
    const project = filing(row.session)
    if (project) groups.get(project)?.push(row)
    else loose.push(row)
  }
  const context = new Map<Project | null, Session[]>()
  for (const row of listed) {
    const project = filing(row)
    const siblings = context.get(project) ?? []
    siblings.push(row)
    context.set(project, siblings)
  }
  return { groups, loose, context }
}

const EXPANDED = 'hermes.desktop.portalSidebar.projectExpanded.v1'
const scope = (connection: string, profile: string, id: string) =>
  ownerKey(owner(connection, profile)) + '/' + encodeURIComponent(id)
const saved = (prefs: Readonly<Record<string, string>>) => {
  const record = parseJson(prefs[EXPANDED] ?? '')
  return isJsonObject(record) ? record : {}
}

export const expandedProject = (
  prefs: Readonly<Record<string, string>>,
  connection: string,
  profile: string,
  id: string,
) => {
  const record = saved(prefs)
  const legacy = connection === 'local' && profile === 'default'
  return (record[scope(connection, profile, id)] ?? (legacy && record[id])) === true
}

export const expandProject = async (services: Services, profile: string, id: string, open = true) => {
  const key = scope(services.backends.connection, profile, id)
  await services.writePrefs({ [EXPANDED]: JSON.stringify({ ...saved(services.prefs.get()), [key]: open }) })
}
