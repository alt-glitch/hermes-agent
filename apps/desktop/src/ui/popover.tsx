/**
 * A popover on Radix (`main`'s `components/ui/popover.tsx`). `default` is the themed glass surface
 * with an arrow; `accent` is the solid brand fill for the app speaking (rare on purpose); `menu`
 * is a picker list (with `<Command variant="menu">`): the menu surface, no arrow.
 */

import { cva } from 'class-variance-authority'
import { Popover as PopoverPrimitive } from 'radix-ui'
import type { ComponentProps } from 'react'

import { cn } from './cn'
import { menuSurfaceClass } from './menu'
import { usePortalContainer } from './portal-container'

export type PopoverVariant = 'default' | 'accent' | 'menu'

/** One box for every variant; `--popover-surface` is what the arrow fills itself with. */
const popoverContentVariants = cva(
  'z-50 w-72 origin-(--radix-popover-content-transform-origin) rounded-lg p-2 focus-visible:outline-hidden data-[side=bottom]:slide-in-from-top-1 data-[side=left]:slide-in-from-right-1 data-[side=right]:slide-in-from-left-1 data-[side=top]:slide-in-from-bottom-1 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95',
  {
    variants: {
      variant: {
        default:
          'border border-(--ui-stroke-secondary) bg-(--popover-surface) text-popover-foreground backdrop-blur-md [--popover-surface:color-mix(in_srgb,var(--ui-bg-elevated)_92%,transparent)]',
        accent:
          'bg-(--popover-surface) text-(--dt-primary-solid-foreground) [--popover-surface:var(--dt-primary-solid)]',
        menu: cn(menuSurfaceClass, 'w-auto'),
      } satisfies Record<PopoverVariant, string>,
    },
  },
)

export const Popover = (props: ComponentProps<typeof PopoverPrimitive.Root>) => (
  <PopoverPrimitive.Root data-slot="popover" {...props} />
)

export const PopoverTrigger = (props: ComponentProps<typeof PopoverPrimitive.Trigger>) => (
  <PopoverPrimitive.Trigger data-slot="popover-trigger" {...props} />
)

export const PopoverAnchor = (props: ComponentProps<typeof PopoverPrimitive.Anchor>) => (
  <PopoverPrimitive.Anchor data-slot="popover-anchor" {...props} />
)

export const PopoverContent = ({
  align = 'center',
  // Keeps the arrow clear of the 8px corners: Radix clamps it this far from each edge.
  arrowPadding = 12,
  children,
  className,
  collisionPadding = 8,
  variant = 'default',
  sideOffset = variant === 'menu' ? 4 : 6,
  ...props
}: ComponentProps<typeof PopoverPrimitive.Content> & { readonly variant?: PopoverVariant }) => (
  <PopoverPrimitive.Portal container={usePortalContainer()}>
    <PopoverPrimitive.Content
      align={align}
      arrowPadding={arrowPadding}
      className={cn(popoverContentVariants({ variant }), className)}
      collisionPadding={collisionPadding}
      data-slot="popover-content"
      data-variant={variant}
      sideOffset={sideOffset}
      {...props}
    >
      {children}
      {/* The arrow is a rotated square sharing the body's fill and blur, bordered on its two outer
          edges; its inner half tucks under the body. Menus drop from their trigger: no arrow. */}
      {variant !== 'menu' && (
        <PopoverPrimitive.Arrow asChild height={7} width={16}>
          <span className="relative block h-[7px] w-4 overflow-visible">
            <span
              className={cn(
                'absolute top-0 left-1/2 size-[11px] -translate-x-1/2 -translate-y-1/2 rotate-45 bg-(--popover-surface)',
                variant === 'accent'
                  ? 'rounded-[1px]'
                  : 'border-r border-b border-(--ui-stroke-secondary) backdrop-blur-md',
              )}
              data-slot="popover-arrow"
            />
          </span>
        </PopoverPrimitive.Arrow>
      )}
    </PopoverPrimitive.Content>
  </PopoverPrimitive.Portal>
)
