/**
 * An agent's actions menu in the portal's chat list (main's agent row menu, with Bot Mode's rows):
 * manage the agent, start work with it, its Screen and notifications, its place in the list.
 */

import type { Profile } from '@hermes/wire'
import { DropdownMenu } from 'radix-ui'
import { useRef, useState, type ReactNode } from 'react'

import { openScreen } from '../workspace/screen'
import { AgentGroups } from '../bots/agent-groups'
import { useActivityPreference } from '../bots/activity-notifications'
import { owner } from '../core/ids'
import { useStore } from '../core/react'
import { profileLabel } from '../profiles/label'
import { useAgentSections } from '../profiles/sections'
import { hideAgent } from '../sessions/agent-list'
import type { SidebarOrder } from '../sessions/order'
import { openChatTab, runAction } from './session-actions'
import { useCommands } from '../commands/commands'
import { useServices } from '../app/services'
import { MenuEntries, MenuSurface, type MenuEntry, type useRowMenu } from './menu'
import { ProjectDialog } from './project-dialog'

export interface AgentMenuProps {
  readonly agent: Profile
  /** The trigger's accessible name; the menu is named by it. */
  readonly label: string
  readonly className: string
  readonly order: SidebarOrder | undefined
  readonly newChat: (() => void) | undefined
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

export const AgentMenu = ({
  agent,
  label,
  className,
  order,
  newChat,
  hidden,
  menu,
  children,
}: AgentMenuProps) => {
  const { bots, context } = useCommands()
  const services = useServices()
  const { t, bridge, navigate, backends, sessions, profiles } = services
  const profile = agent.name
  const filing = useAgentSections()
  const pin = () =>
    void runAction(services, 'plugins.hermesBots.bot.metadataLoadFailed', async () => {
      try {
        const client = await backends.client()
        const saved = await client.call('profiles.update', {
          name: profile,
          revision: agent.revision,
          pinned: !agent.pinned,
        })
        services.toasts.show({
          kind: 'info',
          message: t.t(
            saved.pinned ? 'plugins.hermesBots.bot.pinnedToast' : 'plugins.hermesBots.bot.unpinnedToast',
            { name: profileLabel(saved) },
          ),
        })
      } finally {
        await profiles.load(backends.home())
      }
    })
  const recent = useStore(
    sessions(profile).state,
    state => state.value?.sessions.toSorted((a, b) => b.last_active_at - a.last_active_at)[0],
  )
  const setAutoOpen = (enabled: boolean) =>
    void runAction(services, 'plugins.hermesBots.bot.metadataLoadFailed', async () => {
      try {
        await (
          await backends.client()
        ).call('profiles.update', {
          name: profile,
          revision: agent.revision,
          screen_auto_open: enabled,
        })
        services.toasts.show({
          kind: 'info',
          message: t.t(
            enabled
              ? 'plugins.hermesBots.screen.autoOpenOnToast'
              : 'plugins.hermesBots.screen.autoOpenOffToast',
            { name: profileLabel(agent) },
          ),
        })
      } finally {
        await profiles.load(backends.home())
      }
    })
  const notify = useActivityPreference()
  const [project, setProject] = useState(false)
  const [groups, setGroups] = useState(false)
  const opening = useRef(false)
  const entries: readonly MenuEntry[] = [
    ...(newChat ? [item('new', t.t('features.hiddenAgent.newChat'), 'add', { onSelect: newChat })] : []),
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
    item(
      'pin',
      t.t(agent.pinned ? 'plugins.hermesBots.bot.unpin' : 'plugins.hermesBots.bot.pinToTop'),
      'pinned',
      { onSelect: pin },
    ),
    item('edit', t.t('plugins.hermesBots.bot.editMenu'), 'edit', { onSelect: () => bots.edit(profile) }),
    item('groups', t.t('plugins.hermesBots.bot.manageGroups'), 'organization', {
      onSelect: () => {
        opening.current = true
        setGroups(true)
      },
    }),
    {
      kind: 'submenu',
      key: 'section',
      label: t.t('plugins.hermesBots.sections.moveTo'),
      icon: 'folder',
      children: (
        <>
          {filing.sections.map(section => (
            <DropdownMenu.Item
              className="menu-item"
              key={section.id}
              disabled={filing.busy || section.id === agent.section?.id}
              onSelect={() => void filing.move(agent, section)}
            >
              {section.name}
            </DropdownMenu.Item>
          ))}
          {filing.sections.length > 0 && <DropdownMenu.Separator className="menu-separator" />}
          <DropdownMenu.Item
            className="menu-item"
            disabled={filing.busy}
            onSelect={() => {
              opening.current = true
              filing.create(agent)
            }}
          >
            {t.t('plugins.hermesBots.sections.newSectionEllipsis')}
          </DropdownMenu.Item>
          {agent.section && (
            <DropdownMenu.Item
              className="menu-item"
              disabled={filing.busy}
              onSelect={() => void filing.move(agent, null)}
            >
              {t.t('plugins.hermesBots.sections.removeFromSection')}
            </DropdownMenu.Item>
          )}
        </>
      ),
    },
    { kind: 'separator', key: 's2' },
    item('screen', t.t('plugins.hermesBots.screen.menu'), 'device-desktop', {
      onSelect: () => openScreen(services, profile),
    }),
    {
      kind: 'check',
      key: 'auto',
      label: t.t('plugins.hermesBots.screen.autoOpenMenu'),
      checked: agent.screen_auto_open,
      onChange: setAutoOpen,
    },
    { kind: 'check', key: 'notify', label: 'Activity notifications', ...notify },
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
      {filing.dialog}
      {groups && <AgentGroups agent={agent} close={() => setGroups(false)} />}
      {project && <ProjectDialog profile={profile} close={() => setProject(false)} />}
    </>
  )
}
