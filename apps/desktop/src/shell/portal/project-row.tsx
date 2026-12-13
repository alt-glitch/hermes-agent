/** A project can own a chat without choosing its working folder. A project's
 * New chat starts a fresh tab, keeping a draft in any other tab intact. */
import type { Project, Session } from '@hermes/wire'
import type { ReactNode } from 'react'
import { useServices } from '../../app/services'
import { useNewAgentChat, type ChatClick } from './agent-controls'
import { useStore } from '../../core/react'
import { runAction } from '../../menus/session-actions'
import { branchGroups, type BranchGroup } from '../../sessions/branches'
import type { ProfileSession } from '../../sessions/every-profile'
import { useShownRows } from '../../sessions/status'
import { useSessionOrder, type OrderHandlers, type SidebarOrder } from '../../sessions/order'
import { expandedProject, expandProject } from '../../sessions/project-groups'
import { useProjectPage, type useProjectCounts } from '../../sessions/project-pages'
import { Codicon } from '../../ui/icon'
import { ProjectHeader } from './project-header'
import { useLiveSummary } from './live-summary'
import { ChatRows } from './windowed-rows'
import './project-row.css'

export const ProjectRow = ({
  profile,
  project,
  projectOrder,
  rows: listed,
  counts,
  context,
  searching,
  draft,
  render,
}: {
  readonly profile: string
  readonly project: Project
  readonly projectOrder: SidebarOrder | undefined
  readonly counts: ReturnType<typeof useProjectCounts>
  readonly rows: readonly ProfileSession[]
  readonly context: readonly Session[]
  readonly searching: boolean
  readonly draft: ReactNode
  readonly render: (group: BranchGroup, order?: OrderHandlers) => ReactNode
}) => {
  const services = useServices()
  const { backends, t } = services
  const expanded = useStore(services.prefs, prefs =>
    expandedProject(prefs, backends.connection, profile, project.id),
  )
  const open = searching || expanded
  const page = useProjectPage(profile, project.id, expanded && !searching, counts.revision)
  const { status, hideMessaging, archived } = useStore(services.sessionView)
  const filtered = archived || !!status.length || hideMessaging
  // A matching chat may be older than this project's loaded pages. Combine
  // both sources before ranking so older matches can still move to the top.
  const loaded = searching ? [] : (page.rows ?? [])
  const candidates =
    filtered && !searching && page.rows
      ? [...new Map([...loaded, ...listed].map(row => [row.session.id, row])).values()]
      : loaded
  const shown = useShownRows(candidates)
  const rows = searching || !page.rows ? listed : shown
  const summary = useLiveSummary(profile, project.name, open ? null : rows.map(row => row.session))
  const setOpen = (next: boolean) =>
    void runAction(services, 'common.error', () => expandProject(services, profile, project.id, next))
  const newChat = useNewAgentChat(profile, project)
  const start = (event?: ChatClick) => {
    if (!expanded) setOpen(true)
    newChat(event)
  }
  const nested = [
    ...branchGroups(
      rows,
      searching && !status.length ? context.map(session => ({ profile, session })) : [],
    ).values(),
  ]
  const { entries, order } = useSessionOrder(
    nested.map(({ item, branches }) => ({ item, branches, kind: 'row' as const })),
    profile,
  )
  const total = counts.totals?.get(project.id)
  // An unexplored page can still contain matches. Keep its disclosure or Load older control.
  if (filtered && !draft && !rows.length && !searching && (open ? !page.loading && !page.more : total === 0))
    return null
  return (
    <div
      aria-label={project.name}
      className="portal-project"
      data-open={open || undefined}
      data-slot="portal-project-group"
      role="group"
    >
      <ProjectHeader
        profile={profile}
        project={project}
        order={projectOrder}
        open={open}
        count={filtered ? rows.length : (total ?? rows.length)}
        summary={summary}
        toggle={searching ? undefined : () => setOpen(!open)}
        start={start}
      />
      {open && (
        <div className="portal-project-chats">
          {draft}
          {searching ? (
            <ChatRows items={nested} keyOf={group => group.item.session.id} row={group => render(group)} />
          ) : (
            <ChatRows
              items={entries}
              keyOf={group => group.item.session.id}
              row={group => render(group, order(group.item))}
            />
          )}
          {!searching && (page.more || page.loading) && (
            <button
              className="session-search-more"
              type="button"
              disabled={page.loading}
              onClick={() => void page.more?.()}
            >
              {t.t(page.loading ? 'sidebar.loading' : page.failed ? 'common.retry' : 'sidebar.loadOlder')}
            </button>
          )}
          {!searching && !page.loading && !page.more && !rows.length && !draft && (
            <button type="button" className="portal-project-empty" onClick={start}>
              <Codicon name="add" /> {t.t('sidebar.nav.new-session')}
            </button>
          )}
        </div>
      )}
    </div>
  )
}
