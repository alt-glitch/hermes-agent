/**
 * An agent's actions menu in the portal's chat list (main's agent row menu, with Bot Mode's rows):
 * manage the agent, start work with it, its Screen and notifications, its place in the list.
 * Rows whose feature the app does not have yet are listed as main lists them and do nothing.
 */

import { owner } from '../core/ids'
import { useStore } from '../core/react'
import { hideAgent } from '../sessions/agent-list'
import type { SidebarOrder } from '../sessions/order'
import { openChatTab, runAction } from './session-actions'
import { DropdownMenu } from 'radix-ui'
import { useRef, useState, type ReactNode } from 'react'

import { useCommands } from '../commands/commands'
import { useServices } from '../app/services'
import { MenuEntries, MenuSurface, type MenuEntry, type useRowMenu } from './menu'
import { ProjectDialog } from './project-dialog'

export interface AgentMenuProps {
  readonly profile: string
  /** The trigger's accessible name; the menu is named by it. */
  readonly label: string
  readonly className: string
  readonly order: SidebarOrder | undefined
  readonly hidden: boolean
  readonly menu: ReturnType<typeof useRowMenu>['menu']
  readonly children: ReactNode
}

type ItemEntry = Extract<MenuEntry, { kind: 'item' }>

const item = (key: string, label: string, icon: string, extra: Partial<ItemEntry> = {}): ItemEntry => ({
  kind: 'item',
  key,
  label,
  icon,
  ...extra,
})

export const AgentMenu = ({ profile, label, className, order, hidden, menu, children }: AgentMenuProps) => {
  const { bots, context } = useCommands()
  const services = useServices()
  const { t, bridge, navigate, backends, sessions } = services
  const recent = useStore(
    sessions(profile).state,
    state => state.value?.sessions.toSorted((a, b) => b.last_active_at - a.last_active_at)[0],
  )
  const [autoOpen, setAutoOpen] = useState(false)
  const [notify, setNotify] = useState(false)
  const [project, setProject] = useState(false)
  const opening = useRef(false)
  const entries: readonly MenuEntry[] = [
    item('manage', t.t('features.hiddenAgent.manageAgent'), 'person', {
      onSelect: () => navigate({ kind: 'page', page: 'profiles', query: { edit: profile } }),
    }),
    item('project', t.t('sidebar.projects.newButton'), 'new-folder', {
      onSelect: () => {
        opening.current = true
        setProject(true)
      },
    }),
    item('window', t.t('sidebar.row.newWindow'), 'empty-window', {
      onSelect: () =>
        void runAction(services, 'common.error', async () => {
          await bridge.invoke('window.openInstance', { profile: owner(backends.connection, profile).profile })
        }),
    }),
    item('export', t.t('profiles.exportProfile'), 'export', {
      onSelect: () => void context.transfer.pickExport(profile),
    }),
    { kind: 'separator', key: 's1' },
    item('tab', t.t('sidebar.row.openInNewTab'), 'browser', {
      onSelect: () => void bots.open(profile, 'tab'),
    }),
    item('recent', 'Open recent session', 'history', {
      disabled: !recent,
      onSelect: () => {
        if (recent) openChatTab(services, { profile, session: recent.id })
      },
    }),
    item('pin', t.t('plugins.hermesBots.bot.pinToTop'), 'pinned'),
    item('edit', t.t('plugins.hermesBots.bot.editMenu'), 'edit', { onSelect: () => bots.edit(profile) }),
    item('groups', t.t('plugins.hermesBots.bot.manageGroups'), 'organization'),
    item('section', t.t('plugins.hermesBots.sections.moveTo'), 'move', { more: true }),
    { kind: 'separator', key: 's2' },
    item('screen', t.t('plugins.hermesBots.screen.menu'), 'device-desktop'),
    {
      kind: 'check',
      key: 'auto',
      label: t.t('plugins.hermesBots.screen.autoOpenMenu'),
      checked: autoOpen,
      onChange: setAutoOpen,
    },
    { kind: 'check', key: 'notify', label: 'Activity notifications', checked: notify, onChange: setNotify },
    { kind: 'separator', key: 's3' },
    item('up', t.t('sidebar.gatewayGroups.moveUp'), 'arrow-up', {
      disabled: !order?.up,
      onSelect: () => order?.up?.(),
    }),
    item('down', t.t('sidebar.gatewayGroups.moveDown'), 'arrow-down', {
      disabled: !order?.down,
      onSelect: () => order?.down?.(),
    }),
    { kind: 'separator', key: 's4' },
    item(
      'hide',
      t.t(hidden ? 'features.hiddenAgent.showInChatList' : 'features.hiddenAgent.hide'),
      hidden ? 'eye' : 'eye-closed',
      {
        onSelect: () => hideAgent(services, profile, !hidden),
      },
    ),
  ]
  return (
    <>
      <DropdownMenu.Root {...menu}>
        <DropdownMenu.Trigger aria-label={label} className={className} type="button">
          {children}
        </DropdownMenu.Trigger>
        <MenuSurface
          align="end"
          className="agent-menu"
          side="bottom"
          onCloseAutoFocus={event => {
            if (!opening.current) return
            opening.current = false
            event.preventDefault()
          }}
        >
          <MenuEntries entries={entries} />
        </MenuSurface>
      </DropdownMenu.Root>
      {project && <ProjectDialog profile={profile} close={() => setProject(false)} />}
    </>
  )
}
