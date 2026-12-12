/** A project can own a chat without choosing its working folder. A project's
 * New chat starts a fresh tab, keeping a draft in any other tab intact. */
import type { Project, Session } from '@hermes/wire'
import type { ReactNode } from 'react'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { runAction } from '../../menus/session-actions'
import { branchGroups, type BranchGroup } from '../../sessions/branches'
import type { ProfileSession } from '../../sessions/every-profile'
import { useSessionOrder, type OrderHandlers } from '../../sessions/order'
import { expandedProject, expandProject } from '../../sessions/project-groups'
import { Codicon } from '../../ui/icon'
import './project-row.css'

export const ProjectRow = ({
  profile,
  project,
  rows,
  context,
  searching,
  draft,
  render,
}: {
  readonly profile: string
  readonly project: Project
  readonly rows: readonly ProfileSession[]
  readonly context: readonly Session[]
  readonly searching: boolean
  readonly draft: ReactNode
  readonly render: (group: BranchGroup, order?: OrderHandlers) => ReactNode
}) => {
  const services = useServices()
  const { workspace, backends, t } = services
  const expanded = useStore(services.prefs, prefs =>
    expandedProject(prefs, backends.connection, profile, project.id),
  )
  const open = searching || expanded
  const setOpen = (next: boolean) =>
    void runAction(services, 'common.error', () => expandProject(services, profile, project.id, next))
  const start = () => {
    if (!expanded) setOpen(true)
    workspace.tabs.startIn(
      profile,
      backends.connection === 'local' ? (project.primary_path ?? undefined) : undefined,
      project.id,
    )
  }
  const nested = [
    ...branchGroups(rows, searching ? context.map(session => ({ profile, session })) : []).values(),
  ]
  const { entries, order } = useSessionOrder(
    nested.map(({ item, branches }) => ({ item, branches, kind: 'row' as const })),
    profile,
  )
  const title = t.t('commandCenter.newSessionInProject', { project: project.name })
  return (
    <div className="portal-project" role="group" aria-label={project.name}>
      <div className="portal-project-heading">
        <button
          type="button"
          aria-expanded={open}
          disabled={searching}
          onClick={() => setOpen(!open)}
          title={project.primary_path ?? project.name}
        >
          <Codicon name={open ? 'chevron-down' : 'chevron-right'} />
          <span style={{ color: project.color ?? undefined }}>
            <Codicon name="folder" />
          </span>
          <span className="portal-project-name">{project.name}</span>
        </button>
        <button type="button" title={title} aria-label={title} onClick={start}>
          <Codicon name="add" />
        </button>
      </div>
      {open && (
        <div className="portal-project-chats">
          {draft}
          {searching
            ? nested.map(group => render(group))
            : entries.map(group => render(group, order(group.item)))}
          {!searching && !rows.length && !draft && (
            <button type="button" className="portal-project-empty" onClick={start}>
              <Codicon name="add" /> {t.t('sidebar.nav.new-session')}
            </button>
          )}
        </div>
      )}
    </div>
  )
}
