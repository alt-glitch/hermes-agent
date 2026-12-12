/**
 * An agent's actions menu in the portal's chat list (main's agent row menu, with Bot Mode's rows):
 * manage the agent, start work with it, its Screen and notifications, its place in the list.
 * Rows whose feature the app does not have yet are listed as main lists them and do nothing.
 */

import type { ProfileId } from '@hermes/desktop-ipc'
import { DropdownMenu } from 'radix-ui'
import { useRef, useState, type ReactNode } from 'react'

import { useCommands } from '../commands/commands'
import { useServices } from '../app/services'
import { MenuEntries, MenuSurface, type MenuEntry } from './menu'
import { ProjectDialog } from './project-dialog'

export interface AgentMenuProps {
  readonly profile: string
  /** The trigger's accessible name; the menu is named by it. */
  readonly label: string
  readonly className: string
  /** The agent is the first in its list (it cannot move up). */
  readonly first: boolean
  /** The agent is the last in its list. */
  readonly last: boolean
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

export const AgentMenu = ({ profile, label, className, first, last, children }: AgentMenuProps) => {
  const { bots, context } = useCommands()
  const { t, bridge, navigate } = useServices()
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
        void bridge.invoke('window.openInstance', { profile: profile as ProfileId }).catch(() => undefined),
    }),
    item('export', t.t('profiles.exportProfile'), 'export', {
      onSelect: () => void context.transfer.pickExport(profile),
    }),
    { kind: 'separator', key: 's1' },
    item('tab', t.t('sidebar.row.openInNewTab'), 'browser'),
    item('recent', 'Open recent session', 'history', { disabled: true }),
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
    item('up', t.t('sidebar.gatewayGroups.moveUp'), 'arrow-up', { disabled: first }),
    item('down', t.t('sidebar.gatewayGroups.moveDown'), 'arrow-down', { disabled: last }),
    { kind: 'separator', key: 's4' },
    item('hide', t.t('features.hiddenAgent.hide'), 'eye-closed'),
  ]
  return (
    <>
      <DropdownMenu.Root>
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
