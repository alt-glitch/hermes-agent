/** A select on Radix (`main`'s `components/ui/select.tsx`): the control chrome as trigger, the menu look as list. */

import { Select as SelectPrimitive } from 'radix-ui'
import type { ComponentProps } from 'react'

import { cn } from './cn'
import { controlVariants, type ControlSize } from './control'
import { Codicon } from './icon'
import { menuItemClass, menuItemFocusClass, menuLabelClass, menuMotionClass, menuSurfaceClass } from './menu'
import { usePortalContainer } from './portal-container'

export const Select = (props: ComponentProps<typeof SelectPrimitive.Root>) => (
  <SelectPrimitive.Root data-slot="select" {...props} />
)

export const SelectTrigger = ({
  className,
  children,
  size = 'default',
  ...props
}: ComponentProps<typeof SelectPrimitive.Trigger> & { readonly size?: ControlSize }) => (
  <SelectPrimitive.Trigger
    className={cn(
      controlVariants({ size }),
      'flex items-center justify-between gap-2 whitespace-nowrap data-placeholder:text-muted-foreground [&_svg]:pointer-events-none [&_svg]:shrink-0',
      className,
    )}
    data-field-size={size}
    data-slot="select-trigger"
    {...props}
  >
    {children}
    <SelectPrimitive.Icon asChild>
      <Codicon className="opacity-60" name="chevron-down" size="1rem" />
    </SelectPrimitive.Icon>
  </SelectPrimitive.Trigger>
)

export const SelectValue = (props: ComponentProps<typeof SelectPrimitive.Value>) => (
  <SelectPrimitive.Value data-slot="select-value" {...props} />
)

export const SelectContent = ({
  className,
  children,
  collisionPadding = 8,
  position = 'popper',
  sideOffset = 4,
  ...props
}: ComponentProps<typeof SelectPrimitive.Content>) => {
  const popper = position === 'popper'
  return (
    <SelectPrimitive.Portal container={usePortalContainer()}>
      <SelectPrimitive.Content
        className={cn(
          menuSurfaceClass,
          menuMotionClass,
          'relative z-(--z-modal-popover) max-h-72 min-w-36 overflow-hidden p-0',
          popper &&
            'max-h-[min(18rem,var(--radix-select-content-available-height))] origin-(--radix-select-content-transform-origin)',
          className,
        )}
        data-slot="select-content"
        position={position}
        {...(popper ? { collisionPadding, sideOffset } : {})}
        {...props}
      >
        <SelectPrimitive.Viewport
          className={cn('dt-portal-scrollbar p-1', popper && 'w-full min-w-(--radix-select-trigger-width)')}
        >
          {children}
        </SelectPrimitive.Viewport>
      </SelectPrimitive.Content>
    </SelectPrimitive.Portal>
  )
}

export const SelectGroup = (props: ComponentProps<typeof SelectPrimitive.Group>) => (
  <SelectPrimitive.Group data-slot="select-group" {...props} />
)

export const SelectLabel = ({ className, ...props }: ComponentProps<typeof SelectPrimitive.Label>) => (
  <SelectPrimitive.Label className={cn(menuLabelClass, className)} data-slot="select-label" {...props} />
)

export const SelectItem = ({
  className,
  children,
  ...props
}: ComponentProps<typeof SelectPrimitive.Item>) => (
  <SelectPrimitive.Item
    className={cn(
      menuItemClass,
      menuItemFocusClass,
      'w-full cursor-pointer pr-7 data-disabled:pointer-events-none data-disabled:cursor-default data-disabled:opacity-50',
      className,
    )}
    data-slot="select-item"
    {...props}
  >
    <span
      className="absolute right-2 flex size-3.5 items-center justify-center text-foreground"
      data-slot="select-item-indicator"
    >
      <SelectPrimitive.ItemIndicator>
        <Codicon name="check" size="0.75rem" />
      </SelectPrimitive.ItemIndicator>
    </span>
    <SelectPrimitive.ItemText>{children}</SelectPrimitive.ItemText>
  </SelectPrimitive.Item>
)

export const SelectSeparator = ({
  className,
  ...props
}: ComponentProps<typeof SelectPrimitive.Separator>) => (
  <SelectPrimitive.Separator
    className={cn('-mx-1 my-1 h-px bg-(--ui-stroke-tertiary)', className)}
    data-slot="select-separator"
    {...props}
  />
)
