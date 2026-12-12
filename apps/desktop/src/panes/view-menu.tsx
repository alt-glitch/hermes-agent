/**
 * The portal stage's ⌄ "View" menu (main's `PortalViewMenu`): the right sidebar, HUD mode, and
 * Settings.
 */

import { DropdownMenu } from 'radix-ui'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { openHud } from '../hud/handoff'
import { MenuSurface } from '../menus/menu'
import { Codicon } from '../ui/icon'

export const ViewMenu = ({ className }: { readonly className: string }) => {
  const services = useServices()
  const { t, navigate, workspace } = services
  const shown = useStore(workspace.sidebar) !== null
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger aria-label={t.t('keybinds.categories.view')} className={className} type="button">
        <Codicon name="chevron-down" />
      </DropdownMenu.Trigger>
      <MenuSurface align="end" className="menu-panel" sideOffset={8}>
        <DropdownMenu.Label className="menu-heading">{t.t('keybinds.categories.view')}</DropdownMenu.Label>
        <DropdownMenu.CheckboxItem
          className="menu-item"
          checked={shown}
          onCheckedChange={value => workspace.sidebar.set(value ? 'files' : null)}
        >
          <Codicon className="menu-icon" name="layout-sidebar-right" />
          <span className="menu-label">{t.t('rightSidebar.aria')}</span>
        </DropdownMenu.CheckboxItem>
        <DropdownMenu.Separator className="menu-separator" />
        <DropdownMenu.Item
          className="menu-item"
          onSelect={() => workspace.layout.flipped.update(value => !value)}
        >
          <Codicon className="menu-icon" name="arrow-swap" />
          <span className="menu-label">{t.t('titlebar.swapSidebarSides')}</span>
        </DropdownMenu.Item>
        <DropdownMenu.Item className="menu-item" onSelect={() => workspace.layout.editing.set(true)}>
          <Codicon className="menu-icon" name="layout" />
          <span className="menu-label">{t.t('titlebar.layoutEditor')}</span>
        </DropdownMenu.Item>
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
