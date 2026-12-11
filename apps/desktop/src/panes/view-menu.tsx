/**
 * The portal stage's ⌄ "View" menu (main's `PortalViewMenu`): the right sidebar, HUD mode, and
 * Settings. Main lists the layout editor here too; this renderer has no layout editor yet, so it
 * is not offered.
 */

import { DropdownMenu } from 'radix-ui'

import { useServices } from '../app/services'
import { openHud } from '../hud/handoff'
import { MenuSurface } from '../menus/menu'
import { Codicon } from '../ui/icon'

export const ViewMenu = ({
  className,
  rightOpen,
  onToggleRight,
}: {
  readonly className: string
  readonly rightOpen: boolean
  readonly onToggleRight: () => void
}) => {
  const services = useServices()
  const { t, navigate } = services
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger aria-label={t.t('keybinds.categories.view')} className={className} type="button">
        <Codicon name="chevron-down" />
      </DropdownMenu.Trigger>
      <MenuSurface align="end" className="menu-panel" sideOffset={8}>
        <DropdownMenu.Label className="menu-heading">{t.t('keybinds.categories.view')}</DropdownMenu.Label>
        <DropdownMenu.Item className="menu-item" onSelect={onToggleRight}>
          <Codicon className="menu-icon" name="layout-sidebar-right" />
          <span className="menu-label">{t.t('titlebar.showRightSidebar').replace(/^Show\s+/i, '')}</span>
          {rightOpen && <Codicon className="menu-check" name="check" />}
        </DropdownMenu.Item>
        <DropdownMenu.Separator className="menu-separator" />
        <DropdownMenu.Item className="menu-item" onSelect={() => openHud(services)}>
          <Codicon className="menu-icon" name="comment-discussion" />
          <span className="menu-label">{t.t('titlebar.enterHud')}</span>
        </DropdownMenu.Item>
        <DropdownMenu.Separator className="menu-separator" />
        <DropdownMenu.Item
          className="menu-item"
          onSelect={() => navigate({ kind: 'page', page: 'settings', query: {} })}
        >
          <Codicon className="menu-icon" name="settings-gear" />
          <span className="menu-label">{t.t('titlebar.openSettings')}</span>
        </DropdownMenu.Item>
      </MenuSurface>
    </DropdownMenu.Root>
  )
}
