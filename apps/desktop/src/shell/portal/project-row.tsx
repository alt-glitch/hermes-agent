/** A project can own a chat without choosing its working folder. A project's
 * New chat starts a fresh tab, keeping a draft in any other tab intact. */
import type { Project, Session } from '@hermes/wire'
import { DropdownMenu } from 'radix-ui'
import type { ReactNode } from 'react'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { MenuEntries, MenuSurface, useRowMenu, type MenuEntry } from '../../menus/menu'
import { runAction } from '../../menus/session-actions'
import { branchGroups, type BranchGroup } from '../../sessions/branches'
import type { ProfileSession } from '../../sessions/every-profile'
import { useSessionOrder, type OrderHandlers, type ProjectOrder } from '../../sessions/order'
import { expandedProject, expandProject } from '../../sessions/project-groups'
import { Codicon } from '../../ui/icon'
import './project-row.css'

export const ProjectRow = ({
  profile,
  project,
  projectOrder,
  rows,
  context,
  searching,
  draft,
  render,
}: {
  readonly profile: string
  readonly project: Project
  readonly projectOrder: ProjectOrder | undefined
  readonly rows: readonly ProfileSession[]
  readonly context: readonly Session[]
  readonly searching: boolean
  readonly draft: ReactNode
  readonly render: (group: BranchGroup, order?: OrderHandlers) => ReactNode
}) => {
  const services = useServices()
  const { workspace, backends, bridge, t } = services
  const { menu, onContextMenu } = useRowMenu()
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
  const actions: MenuEntry[] = [
    { kind: 'item', key: 'chat', label: t.t('sidebar.nav.new-session'), icon: 'add', onSelect: start },
  ]
  const path = project.primary_path
  if (path) {
    if (backends.connection === 'local')
      actions.push({
        kind: 'item',
        key: 'reveal',
        label: t.t('sidebar.projects.reveal'),
        icon: 'folder-opened',
        onSelect: () => bridge.send('shell.reveal', { path }),
      })
    actions.push({
      kind: 'item',
      key: 'copy',
      label: t.t('sidebar.projects.copyPath'),
      icon: 'copy',
      onSelect: () => bridge.send('clipboard.writeText', { text: path }),
    })
  }
  if (projectOrder)
    actions.push(
      { kind: 'separator', key: 'moves' },
      {
        kind: 'item',
        key: 'up',
        label: t.t('sidebar.gatewayGroups.moveUp'),
        icon: 'arrow-up',
        disabled: !projectOrder.up,
        onSelect: () => projectOrder.up?.(),
      },
      {
        kind: 'item',
        key: 'down',
        label: t.t('sidebar.gatewayGroups.moveDown'),
        icon: 'arrow-down',
        disabled: !projectOrder.down,
        onSelect: () => projectOrder.down?.(),
      },
    )
  return (
    <div className="portal-project" role="group" aria-label={project.name}>
      <div className="portal-project-heading" onContextMenu={onContextMenu}>
        <button
          {...projectOrder?.drag}
          type="button"
          aria-expanded={open}
          aria-disabled={searching}
          onClick={searching ? undefined : () => setOpen(!open)}
          title={project.primary_path ?? project.name}
        >
          <Codicon name={open ? 'chevron-down' : 'chevron-right'} />
          <span style={{ color: project.color ?? undefined }}>
            <Codicon name="folder" />
          </span>
          <span className="portal-project-name">{project.name}</span>
        </button>
        <DropdownMenu.Root {...menu}>
          <DropdownMenu.Trigger
            type="button"
            aria-label={t.t('sidebar.projects.menu') + ' · ' + project.name}
          >
            <Codicon name="ellipsis" />
          </DropdownMenu.Trigger>
          <MenuSurface className="session-menu" side="right">
            <MenuEntries entries={actions} />
          </MenuSurface>
        </DropdownMenu.Root>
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
