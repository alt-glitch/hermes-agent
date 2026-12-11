/**
 * A dropdown menu on Radix, the parts of `main`'s `components/ui/dropdown-menu.tsx` that are leaves:
 * the surface, rows, labels, separators, shortcuts and submenus in the shared menu look. Main's
 * search-in-menu hover handling, its model-picker exceptions and its web-zoom clamp are systems
 * and are not carried.
 */

import { DropdownMenu as DropdownMenuPrimitive } from 'radix-ui'
import { createContext, useContext, type ComponentProps } from 'react'

import { cn } from './cn'
import { Codicon } from './icon'
import { menuItemClass, menuItemFocusClass, menuLabelClass, menuMotionClass, menuSurfaceClass } from './menu'
import { usePortalContainer } from './portal-container'

/** Edge-to-edge menus (with `p-0` content): full-width, square, compact rows. */
export const dropdownMenuRow = 'gap-2 rounded-none px-2.5 py-1 text-xs'
export const dropdownMenuSectionLabel =
  'px-2.5 pt-1 pb-0.5 text-[0.625rem] font-medium uppercase tracking-wide text-(--ui-text-secondary)'

/** Indented to line up with rows that carry a leading glyph. */
type Inset = { readonly inset?: boolean }

/** The container the menu portalled into, so a submenu follows it (into a dialog, above its overlay). */
const MenuContainer = createContext<HTMLElement | undefined>(undefined)

const ROW_STATES = 'data-[disabled]:pointer-events-none data-[disabled]:opacity-50'

export const DropdownMenu = (props: ComponentProps<typeof DropdownMenuPrimitive.Root>) => (
  <DropdownMenuPrimitive.Root data-slot="dropdown-menu" {...props} />
)

export const DropdownMenuTrigger = (props: ComponentProps<typeof DropdownMenuPrimitive.Trigger>) => (
  <DropdownMenuPrimitive.Trigger data-slot="dropdown-menu-trigger" {...props} />
)

export const DropdownMenuContent = ({
  className,
  collisionPadding = 8,
  sideOffset = 4,
  sticky = 'always',
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.Content>) => {
  const container = usePortalContainer()
  return (
    <DropdownMenuPrimitive.Portal container={container}>
      <MenuContainer value={container}>
        <DropdownMenuPrimitive.Content
          className={cn(
            menuSurfaceClass,
            menuMotionClass,
            'relative z-50 max-h-(--radix-dropdown-menu-content-available-height) max-w-[calc(100vw-1rem)] min-w-36 origin-(--radix-dropdown-menu-content-transform-origin) overflow-x-hidden overflow-y-auto [-webkit-app-region:no-drag]',
            className,
          )}
          // Radix flips and shifts away from the window's edges; the padding keeps it off them.
          collisionPadding={collisionPadding}
          data-slot="dropdown-menu-content"
          sideOffset={sideOffset}
          sticky={sticky}
          {...props}
        />
      </MenuContainer>
    </DropdownMenuPrimitive.Portal>
  )
}

export const DropdownMenuGroup = (props: ComponentProps<typeof DropdownMenuPrimitive.Group>) => (
  <DropdownMenuPrimitive.Group data-slot="dropdown-menu-group" {...props} />
)

export const DropdownMenuItem = ({
  className,
  inset,
  variant = 'default',
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.Item> &
  Inset & { readonly variant?: 'default' | 'destructive' }) => (
  <DropdownMenuPrimitive.Item
    className={cn(
      menuItemClass,
      menuItemFocusClass,
      ROW_STATES,
      "data-[inset]:pl-7 data-[variant=destructive]:text-destructive data-[variant=destructive]:focus:bg-destructive/10 data-[variant=destructive]:focus:text-destructive dark:data-[variant=destructive]:focus:bg-destructive/20 [&_svg:not([class*='text-'])]:text-(--ui-text-tertiary) data-[variant=destructive]:*:[svg]:text-destructive!",
      className,
    )}
    data-inset={inset}
    data-slot="dropdown-menu-item"
    data-variant={variant}
    {...props}
  />
)

const Check = () => (
  <DropdownMenuPrimitive.ItemIndicator className="ml-auto flex items-center pl-2 text-foreground">
    <Codicon name="check" size="0.75rem" />
  </DropdownMenuPrimitive.ItemIndicator>
)

export const DropdownMenuCheckboxItem = ({
  className,
  children,
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.CheckboxItem>) => (
  <DropdownMenuPrimitive.CheckboxItem
    className={cn(menuItemClass, menuItemFocusClass, ROW_STATES, className)}
    data-slot="dropdown-menu-checkbox-item"
    {...props}
  >
    {children}
    <Check />
  </DropdownMenuPrimitive.CheckboxItem>
)

export const DropdownMenuRadioGroup = (props: ComponentProps<typeof DropdownMenuPrimitive.RadioGroup>) => (
  <DropdownMenuPrimitive.RadioGroup data-slot="dropdown-menu-radio-group" {...props} />
)

export const DropdownMenuRadioItem = ({
  className,
  children,
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.RadioItem>) => (
  <DropdownMenuPrimitive.RadioItem
    className={cn(menuItemClass, menuItemFocusClass, ROW_STATES, className)}
    data-slot="dropdown-menu-radio-item"
    {...props}
  >
    {children}
    <Check />
  </DropdownMenuPrimitive.RadioItem>
)

export const DropdownMenuLabel = ({
  className,
  inset,
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.Label> & Inset) => (
  <DropdownMenuPrimitive.Label
    className={cn(menuLabelClass, 'data-[inset]:pl-7', className)}
    data-inset={inset}
    data-slot="dropdown-menu-label"
    {...props}
  />
)

export const DropdownMenuSeparator = ({
  className,
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.Separator>) => (
  <DropdownMenuPrimitive.Separator
    className={cn('-mx-1 my-1 h-px bg-(--ui-stroke-tertiary)', className)}
    data-slot="dropdown-menu-separator"
    {...props}
  />
)

export const DropdownMenuShortcut = ({ className, ...props }: ComponentProps<'span'>) => (
  <span
    className={cn('ml-auto text-xs tracking-widest text-muted-foreground', className)}
    data-slot="dropdown-menu-shortcut"
    {...props}
  />
)

export const DropdownMenuSub = (props: ComponentProps<typeof DropdownMenuPrimitive.Sub>) => (
  <DropdownMenuPrimitive.Sub data-slot="dropdown-menu-sub" {...props} />
)

export const DropdownMenuSubTrigger = ({
  className,
  inset,
  hideChevron = false,
  children,
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.SubTrigger> &
  Inset & {
    /** No trailing caret, for a trigger that draws its own right-side affordance. */
    readonly hideChevron?: boolean
  }) => (
  <DropdownMenuPrimitive.SubTrigger
    className={cn(
      "flex cursor-pointer items-center gap-2 rounded-md px-2 py-1 text-xs focus-visible:outline-hidden select-none focus:bg-(--ui-control-active-background) focus:text-foreground data-[inset]:pl-7 data-[state=open]:bg-(--ui-control-active-background) data-[state=open]:text-foreground [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-3.5 [&_svg:not([class*='text-'])]:text-(--ui-text-tertiary)",
      className,
    )}
    data-inset={inset}
    data-slot="dropdown-menu-sub-trigger"
    {...props}
  >
    {children}
    {!hideChevron && (
      <Codicon className="ml-auto text-(--ui-text-tertiary)" name="chevron-right" size="1rem" />
    )}
  </DropdownMenuPrimitive.SubTrigger>
)

/**
 * A submenu portals out of its parent so the parent's overflow cannot clip it. Its height cap is a
 * fixed 20rem: Radix publishes the available-height variable on Content only. Position updates
 * every frame (`always`), or the submenu lags its trigger while the parent scrolls.
 */
export const DropdownMenuSubContent = ({
  className,
  collisionPadding = 8,
  sticky = 'always',
  style,
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.SubContent>) => {
  const container = useContext(MenuContainer)
  return (
    <DropdownMenuPrimitive.Portal container={container}>
      <DropdownMenuPrimitive.SubContent
        className={cn(
          menuSurfaceClass,
          menuMotionClass,
          container === undefined ? 'z-50' : 'z-(--z-modal-popover)',
          'relative max-h-[min(20rem,calc(100dvh-1rem))] max-w-[calc(100vw-1rem)] min-w-36 origin-(--radix-dropdown-menu-content-transform-origin) overflow-y-auto',
          className,
        )}
        collisionPadding={collisionPadding}
        data-slot="dropdown-menu-sub-content"
        sticky={sticky}
        // A modal parent menu turns off pointer events on layers registered before it, as a
        // submenu mounted with the menu is.
        style={container === undefined ? style : { pointerEvents: 'auto', ...style }}
        {...props}
        updatePositionStrategy="always"
      />
    </DropdownMenuPrimitive.Portal>
  )
}
