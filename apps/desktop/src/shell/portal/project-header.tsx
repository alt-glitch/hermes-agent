/** Both project menus operate on the profile that owns the row. Keep the
 * original snapshot through a rename, picker or confirmation in another window. */
import type { Project, UpdateProject, WireClient } from '@hermes/wire'
import { DropdownMenu } from 'radix-ui'
import { useEffect, useRef, useState } from 'react'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { ConfirmDialog } from '../../menus/dialogs'
import { MenuEntries, MenuSurface, useRowMenu, type MenuEntry } from '../../menus/menu'
import { PROJECT_NAME_MAX, chooseProjectFolder } from '../../menus/project-dialog'
import { runAction } from '../../menus/session-actions'
import { ColorChoices } from '../../menus/session-options'
import type { SidebarOrder } from '../../sessions/order'
import { ContextMenu, ContextMenuContent, ContextMenuItem, ContextMenuTrigger } from '../../ui/context-menu'
import { Codicon } from '../../ui/icon'
import type { useLiveSummary } from './live-summary'

const icons = [
  'folder-library',
  'repo',
  'rocket',
  'beaker',
  'flame',
  'star-full',
  'heart',
  'zap',
  'target',
  'lightbulb',
  'tools',
  'device-desktop',
  'device-mobile',
  'terminal',
  'dashboard',
  'globe',
  'broadcast',
  'cloud',
  'database',
  'package',
  'book',
  'organization',
  'bug',
  'shield',
  'key',
  'gift',
  'telescope',
  'home',
]

const Appearance = ({
  project,
  change,
}: {
  readonly project: Project
  readonly change: (patch: Pick<UpdateProject, 'color' | 'icon'>) => void
}) => (
  <>
    <ColorChoices value={project.color ?? ''} change={color => change({ color })} />
    <div className="session-swatches">
      {icons.map(icon => (
        <DropdownMenu.CheckboxItem
          key={icon}
          className="menu-item project-icon-choice"
          aria-label={icon}
          title={icon}
          checked={icon === project.icon}
          onCheckedChange={checked => change({ icon: checked ? icon : '' })}
        >
          <Codicon name={icon} />
        </DropdownMenu.CheckboxItem>
      ))}
    </div>
  </>
)

/** Opening the editor's own menu temporarily blurs the input. Return focus to it
 * before invoking Chromium's edit command, including when Escape closed the menu. */
const ProjectName = ({
  project,
  finish,
}: {
  readonly project: Project
  readonly finish: (name?: string) => void
}) => {
  const { bridge, t } = useServices()
  const input = useRef<HTMLInputElement>(null)
  const editing = useRef(false)
  const action = useRef<'cut' | 'copy' | 'paste' | 'selectAll' | null>(null)
  useEffect(() => {
    const frame = requestAnimationFrame(() => input.current?.select())
    return () => cancelAnimationFrame(frame)
  }, [])
  return (
    <ContextMenu
      onOpenChange={open => {
        if (open) editing.current = true
      }}
    >
      <ContextMenuTrigger asChild>
        <input
          className="portal-project-rename app-dialog-input"
          ref={input}
          aria-label={t.t('features.portalProjects.renameLabel', { project: project.name })}
          defaultValue={project.name}
          maxLength={PROJECT_NAME_MAX}
          onBlur={event => {
            if (!editing.current) finish(event.currentTarget.value)
          }}
          onKeyDown={event => {
            if (event.nativeEvent.isComposing || !['Enter', 'Escape'].includes(event.key)) return
            event.stopPropagation()
            event.preventDefault()
            finish(event.key === 'Enter' ? event.currentTarget.value : undefined)
          }}
        />
      </ContextMenuTrigger>
      <ContextMenuContent
        onCloseAutoFocus={event => {
          event.preventDefault()
          const selected = action.current
          action.current = null
          editing.current = false
          if (!input.current) return
          input.current.focus()
          if (selected) bridge.send('edit.run', { action: selected })
        }}
      >
        {(['cut', 'copy', 'paste', 'selectAll'] as const).map(verb => (
          <ContextMenuItem
            key={verb}
            onSelect={() => {
              action.current = verb
            }}
          >
            {t.t(verb === 'copy' ? 'common.copy' : `contextMenu.edit.${verb}`)}
          </ContextMenuItem>
        ))}
      </ContextMenuContent>
    </ContextMenu>
  )
}

export const ProjectHeader = ({
  profile,
  project,
  order,
  start,
  open,
  count,
  summary,
  toggle,
}: {
  readonly profile: string
  readonly project: Project
  readonly order: SidebarOrder | undefined
  readonly start: () => void
  readonly open: boolean
  readonly count: number
  readonly summary: ReturnType<typeof useLiveSummary>
  readonly toggle: (() => void) | undefined
}) => {
  const services = useServices()
  const { backends, bridge, workspace, t, toasts } = services
  const { menu, onContextMenu } = useRowMenu()
  const [editing, setEditing] = useState<Project | null>(null)
  const [removing, setRemoving] = useState<Project | null>(null)
  const [failure, setFailure] = useState('')
  const list = workspace.projectsFor(profile)
  const active = useStore(list.state, page => page.value?.active_id === project.id)
  const title = t.t('features.portalProjects.newChatIn', { project: project.name })
  const write = async (action: (client: WireClient) => Promise<unknown>) => {
    const client = await backends.client(profile)
    try {
      await action(client)
    } finally {
      void list.reload()
    }
  }
  const change = (expected: Project, patch: Pick<UpdateProject, 'color' | 'icon' | 'name'>) =>
    void runAction(services, 'common.error', () =>
      write(client => client.call('projects.update', { id: expected.id, expected, ...patch })),
    )
  if (editing)
    return (
      <div className="portal-project-heading">
        <ProjectName
          project={editing}
          finish={value => {
            setEditing(null)
            const name = value?.trim()
            if (name && name !== editing.name) change(editing, { name })
          }}
        />
      </div>
    )
  const attach = () =>
    void runAction(services, 'common.error', async () => {
      const path = await chooseProjectFolder(services)
      if (!path) return
      await write(client => client.call('projects.add_folder', { id: project.id, expected: project, path }))
      toasts.show({
        kind: 'success',
        message: t.t('features.portalProjects.attachedFolderToast', { project: project.name }),
      })
    })
  const remove = async (target: Project) => {
    try {
      const draft = workspace.tabs.state
        .get()
        .groups.some(group =>
          group.tabs.some(
            tab => tab.profile === profile && tab.project === target.id && tab.route.kind === 'new-chat',
          ),
        )
      if (draft) throw new Error('Close this project’s drafts before removing it.')
      await write(client => client.call('projects.delete', { id: target.id, expected: target }))
      toasts.show({
        kind: 'info',
        message: t.t('features.portalProjects.deletedToast', { project: target.name }),
      })
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
      throw error
    }
  }
  const actions: MenuEntry[] = [
    {
      kind: 'item',
      key: 'chat',
      label: t.t('features.portalProjects.newChat'),
      icon: 'add',
      onSelect: start,
    },
    { kind: 'separator', key: 'files' },
  ]
  const path = project.primary_path
  const local = backends.connection === 'local'
  if (path) {
    if (local)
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
  if (local)
    actions.push({
      kind: 'item',
      key: 'folder',
      label: t.t(path ? 'features.portalProjects.addFolder' : 'features.portalProjects.attachFolder'),
      icon: 'new-folder',
      onSelect: attach,
    })
  actions.push(
    {
      kind: 'submenu',
      key: 'appearance',
      icon: 'symbol-color',
      label: t.t('sidebar.projects.menuAppearance'),
      children: <Appearance project={project} change={patch => change(project, patch)} />,
    },
    {
      kind: 'item',
      key: 'rename',
      icon: 'edit',
      label: t.t('sidebar.projects.menuRename'),
      onSelect: () => setEditing(project),
    },
    {
      kind: 'item',
      key: 'active',
      icon: 'target',
      label: t.t('sidebar.projects.menuSetActive'),
      disabled: active,
      onSelect: () =>
        void runAction(services, 'common.error', () =>
          write(client => client.call('projects.set_active', { id: project.id })),
        ),
    },
  )
  if (order)
    actions.push(
      { kind: 'separator', key: 'moves' },
      {
        kind: 'item',
        key: 'up',
        label: t.t('sidebar.gatewayGroups.moveUp'),
        icon: 'arrow-up',
        disabled: !order.up,
        onSelect: () => order.up?.(),
      },
      {
        kind: 'item',
        key: 'down',
        label: t.t('sidebar.gatewayGroups.moveDown'),
        icon: 'arrow-down',
        disabled: !order.down,
        onSelect: () => order.down?.(),
      },
    )
  actions.push(
    { kind: 'separator', key: 'remove' },
    {
      kind: 'item',
      key: 'delete',
      label: t.t('features.portalProjects.deleteProject'),
      icon: 'trash',
      tone: 'danger',
      onSelect: () => setRemoving(project),
    },
  )
  return (
    <div className="portal-project-heading" onContextMenu={onContextMenu}>
      <button
        {...order?.drag}
        type="button"
        aria-expanded={open}
        aria-label={summary?.label}
        aria-disabled={!toggle}
        onClick={toggle}
        title={path ?? project.name}
        data-project-active={active}
      >
        <span style={{ color: project.color ?? undefined }}>
          <Codicon name={project.icon && icons.includes(project.icon) ? project.icon : 'folder'} />
        </span>
        <span className="portal-project-name">{project.name}</span>
        {active && <Codicon name="target" />}
        <span className="portal-project-count">{summary?.content ?? count}</span>
        <Codicon name={open ? 'chevron-down' : 'chevron-right'} />
      </button>
      <DropdownMenu.Root {...menu}>
        <DropdownMenu.Trigger
          type="button"
          aria-label={t.t('features.portalProjects.projectActions', { project: project.name })}
        >
          <Codicon name="ellipsis" />
        </DropdownMenu.Trigger>
        <MenuSurface
          className="session-menu"
          side="right"
          onCloseAutoFocus={event => {
            if (removing) event.preventDefault()
          }}
        >
          <MenuEntries entries={actions} />
        </MenuSurface>
      </DropdownMenu.Root>
      <button type="button" title={title} aria-label={title} onClick={start}>
        <Codicon name="add" />
      </button>
      {removing && (
        <ConfirmDialog
          open
          title={t.t('features.portalProjects.deleteConfirmTitle', { project: removing.name })}
          description={t.t('sidebar.projects.deleteConfirm')}
          onConfirm={() => remove(removing)}
          confirmLabel={t.t('common.delete')}
          failedLabel={failure}
          busyLabel={t.t('sidebar.row.deleting')}
          onOpenChange={shown => {
            if (!shown) setRemoving(null)
          }}
        />
      )}
    </div>
  )
}
