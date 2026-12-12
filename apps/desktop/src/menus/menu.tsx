/**
 * The app's dropdown menus: one list of entries (`MenuEntry`) drawn through Radix's DropdownMenu,
 * so every row menu, pill menu and status menu has the same roles, keyboard and focus behaviour.
 * A menu is data: the surface that owns it builds the entries, this file draws them.
 */

import { DropdownMenu } from 'radix-ui'
import { useState, type MouseEvent, type ReactNode, type RefObject } from 'react'

import { Codicon } from '../ui/icon'
import './menu.css'

/** Right-click and the ellipsis share the same menu and dialog focus handoff. */
export const useRowMenu = () => {
  const [open, onOpenChange] = useState(false)
  const onContextMenu = (event: MouseEvent<HTMLElement>) => {
    if (!(event.target instanceof Node) || !event.currentTarget.contains(event.target)) return
    event.preventDefault()
    onOpenChange(true)
  }
  return { menu: { open, onOpenChange }, onContextMenu }
}

export type MenuEntry =
  | {
      readonly kind: 'item'
      readonly key: string
      readonly label: string
      /** A codicon name, or a drawing of the surface's own. */
      readonly icon?: string | ReactNode
      readonly tone?: 'danger'
      readonly disabled?: boolean
      /** Opens a further list (drawn with a chevron). */
      readonly more?: boolean
      readonly onSelect?: () => void
    }
  | {
      readonly kind: 'check'
      readonly key: string
      readonly label: string
      readonly icon?: string | ReactNode
      readonly checked: boolean
      readonly onChange?: (checked: boolean) => void
    }
  | {
      readonly kind: 'submenu'
      readonly key: string
      readonly label: string
      readonly icon: string
      readonly onSelect?: () => void
      readonly children: ReactNode
    }
  | { readonly kind: 'separator'; readonly key: string }

const Icon = ({ icon }: { readonly icon: string | ReactNode }) =>
  typeof icon === 'string' ? <Codicon className="menu-icon" name={icon} /> : icon

export const MenuEntries = ({ entries }: { readonly entries: readonly MenuEntry[] }) =>
  entries.map(entry => {
    switch (entry.kind) {
      case 'separator':
        return <DropdownMenu.Separator className="menu-separator" key={entry.key} />
      case 'submenu':
        return (
          <DropdownMenu.Sub key={entry.key}>
            <DropdownMenu.SubTrigger
              className="menu-item"
              onClick={event => {
                if (entry.onSelect) {
                  event.preventDefault()
                  entry.onSelect()
                }
              }}
            >
              <Icon icon={entry.icon} />
              <span className="menu-label">{entry.label}</span>
              <Codicon className="menu-more" name="chevron-right" />
            </DropdownMenu.SubTrigger>
            <DropdownMenu.Portal>
              <DropdownMenu.SubContent className="menu" collisionPadding={8} sideOffset={4}>
                {entry.children}
              </DropdownMenu.SubContent>
            </DropdownMenu.Portal>
          </DropdownMenu.Sub>
        )
      case 'check':
        return (
          <DropdownMenu.CheckboxItem
            checked={entry.checked}
            className="menu-item"
            key={entry.key}
            onCheckedChange={checked => entry.onChange?.(checked === true)}
            onSelect={event => event.preventDefault()}
          >
            {entry.icon === undefined ? (
              <span aria-hidden className="menu-icon" />
            ) : (
              <Icon icon={entry.icon} />
            )}
            <span className="menu-label">{entry.label}</span>
            <span aria-hidden className="menu-checkbox" data-checked={entry.checked}>
              {entry.checked && <Codicon name="check" />}
            </span>
          </DropdownMenu.CheckboxItem>
        )
      case 'item':
        return (
          <DropdownMenu.Item
            className="menu-item"
            data-tone={entry.tone}
            disabled={entry.disabled === true}
            key={entry.key}
            onSelect={() => entry.onSelect?.()}
          >
            {entry.icon !== undefined && <Icon icon={entry.icon} />}
            <span className="menu-label">{entry.label}</span>
            {entry.more === true && <Codicon className="menu-more" name="chevron-right" />}
          </DropdownMenu.Item>
        )
    }
  })

export interface MenuSurfaceProps {
  readonly className: string
  readonly children: ReactNode
  readonly side?: 'top' | 'right' | 'bottom' | 'left'
  readonly align?: 'start' | 'center' | 'end'
  readonly sideOffset?: number
  /** Where focus goes when the menu closes; `false` keeps Radix from returning it to the trigger. */
  readonly onCloseAutoFocus?: (event: Event) => void
  /** Holds the keyboard whenever the menu itself would (a search field); by default the menu. */
  readonly focusTarget?: RefObject<HTMLElement | null>
}

/** The floating surface: portalled to the body, kept 8 px inside the window, as main's menus are. */
export const MenuSurface = ({
  className,
  children,
  side = 'bottom',
  align = 'center',
  sideOffset = 4,
  onCloseAutoFocus = () => undefined,
  focusTarget,
}: MenuSurfaceProps) => (
  <DropdownMenu.Portal>
    <DropdownMenu.Content
      align={align}
      className={`menu ${className}`}
      collisionPadding={8}
      onCloseAutoFocus={onCloseAutoFocus}
      onFocus={event => {
        if (event.target === event.currentTarget) focusTarget?.current?.focus()
      }}
      side={side}
      sideOffset={sideOffset}
      sticky="always"
    >
      {children}
    </DropdownMenu.Content>
  </DropdownMenu.Portal>
)
