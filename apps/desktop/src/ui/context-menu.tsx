/** A right-click menu on Radix (`main`'s `components/ui/context-menu.tsx`), in the shared menu look. */

import { ContextMenu as ContextMenuPrimitive } from 'radix-ui'
import type { ComponentProps } from 'react'

import { cn } from './cn'
import { Codicon } from './icon'
import { usePortalContainer } from './portal-container'

const SURFACE =
  'rounded-lg border border-(--ui-stroke-secondary) bg-[color-mix(in_srgb,var(--ui-bg-elevated)_96%,transparent)] p-1 text-[length:var(--conversation-text-font-size)] text-popover-foreground shadow-md backdrop-blur-md data-[side=bottom]:slide-in-from-top-1 data-[side=left]:slide-in-from-right-1 data-[side=right]:slide-in-from-left-1 data-[side=top]:slide-in-from-bottom-1 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95'

const ROW =
  "cursor-default items-center gap-2 rounded-md px-2 py-1 text-xs focus-visible:outline-hidden select-none focus:bg-(--ui-control-active-background) focus:text-foreground [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-3.5"

/** Indented to line up with rows that carry a leading glyph. */
type Inset = { readonly inset?: boolean }

export const ContextMenu = (props: ComponentProps<typeof ContextMenuPrimitive.Root>) => (
  <ContextMenuPrimitive.Root data-slot="context-menu" {...props} />
)

export const ContextMenuTrigger = (props: ComponentProps<typeof ContextMenuPrimitive.Trigger>) => (
  <ContextMenuPrimitive.Trigger data-slot="context-menu-trigger" {...props} />
)

export const ContextMenuGroup = (props: ComponentProps<typeof ContextMenuPrimitive.Group>) => (
  <ContextMenuPrimitive.Group data-slot="context-menu-group" {...props} />
)

export const ContextMenuContent = ({
  className,
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.Content>) => (
  <ContextMenuPrimitive.Portal container={usePortalContainer()}>
    <ContextMenuPrimitive.Content
      className={cn(
        'z-50 max-h-(--radix-context-menu-content-available-height) min-w-36 origin-(--radix-context-menu-content-transform-origin) overflow-x-hidden overflow-y-auto',
        SURFACE,
        className,
      )}
      data-slot="context-menu-content"
      {...props}
    />
  </ContextMenuPrimitive.Portal>
)

export const ContextMenuItem = ({
  className,
  inset,
  variant = 'default',
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.Item> &
  Inset & { readonly variant?: 'default' | 'destructive' }) => (
  <ContextMenuPrimitive.Item
    className={cn(
      'relative flex',
      ROW,
      "data-[disabled]:pointer-events-none data-[disabled]:opacity-50 data-[inset]:pl-7 data-[variant=destructive]:text-destructive data-[variant=destructive]:focus:bg-destructive/10 data-[variant=destructive]:focus:text-destructive dark:data-[variant=destructive]:focus:bg-destructive/20 [&_svg:not([class*='text-'])]:text-(--ui-text-tertiary) data-[variant=destructive]:*:[svg]:text-destructive!",
      className,
    )}
    data-inset={inset}
    data-slot="context-menu-item"
    data-variant={variant}
    {...props}
  />
)

export const ContextMenuCheckboxItem = ({
  className,
  children,
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.CheckboxItem>) => (
  <ContextMenuPrimitive.CheckboxItem
    className={cn(
      'relative flex',
      ROW,
      'data-[disabled]:pointer-events-none data-[disabled]:opacity-50',
      className,
    )}
    data-slot="context-menu-checkbox-item"
    {...props}
  >
    {children}
    <ContextMenuPrimitive.ItemIndicator className="ml-auto flex items-center pl-2 text-foreground">
      <Codicon name="check" size="0.75rem" />
    </ContextMenuPrimitive.ItemIndicator>
  </ContextMenuPrimitive.CheckboxItem>
)

export const ContextMenuLabel = ({
  className,
  inset,
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.Label> & Inset) => (
  <ContextMenuPrimitive.Label
    className={cn('px-2 py-1 text-xs font-medium text-(--ui-text-tertiary) data-[inset]:pl-7', className)}
    data-inset={inset}
    data-slot="context-menu-label"
    {...props}
  />
)

export const ContextMenuSeparator = ({
  className,
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.Separator>) => (
  <ContextMenuPrimitive.Separator
    className={cn('-mx-1 my-1 h-px bg-(--ui-stroke-tertiary)', className)}
    data-slot="context-menu-separator"
    {...props}
  />
)

export const ContextMenuSub = (props: ComponentProps<typeof ContextMenuPrimitive.Sub>) => (
  <ContextMenuPrimitive.Sub data-slot="context-menu-sub" {...props} />
)

export const ContextMenuSubTrigger = ({
  className,
  inset,
  children,
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.SubTrigger> & Inset) => (
  <ContextMenuPrimitive.SubTrigger
    className={cn(
      'flex',
      ROW,
      "data-[inset]:pl-7 data-[state=open]:bg-(--ui-control-active-background) data-[state=open]:text-foreground [&_svg:not([class*='text-'])]:text-(--ui-text-tertiary)",
      className,
    )}
    data-inset={inset}
    data-slot="context-menu-sub-trigger"
    {...props}
  >
    {children}
    <Codicon className="ml-auto text-(--ui-text-tertiary)" name="chevron-right" size="1rem" />
  </ContextMenuPrimitive.SubTrigger>
)

/**
 * A submenu portals out of its parent so the parent's overflow cannot clip it; Radix still anchors
 * it to the trigger. Inside a dialog it shares the parent's stacking context, so it steps above.
 */
export const ContextMenuSubContent = ({
  className,
  collisionPadding = 8,
  style,
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.SubContent>) => {
  const container = usePortalContainer()
  return (
    <ContextMenuPrimitive.Portal container={container}>
      <ContextMenuPrimitive.SubContent
        className={cn(
          // `max-h-80`, not the available-height variable Radix publishes on Content only.
          'dt-portal-scrollbar max-h-80 min-w-36 origin-(--radix-context-menu-content-transform-origin) overflow-y-auto',
          SURFACE,
          container === undefined ? 'z-50' : 'z-(--z-modal-popover)',
          className,
        )}
        collisionPadding={collisionPadding}
        data-slot="context-menu-sub-content"
        style={container === undefined ? style : { pointerEvents: 'auto', ...style }}
        {...props}
      />
    </ContextMenuPrimitive.Portal>
  )
}
