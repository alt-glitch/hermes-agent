/**
 * A small status or metadata tag (`main`'s `components/ui/badge.tsx`). `data-variant` is the portal
 * restyle's hook; no `data-size`, which an `asChild` button would match as a Button's.
 */

import { cva } from 'class-variance-authority'
import { Slot } from 'radix-ui'
import type { ComponentProps } from 'react'

import { cn } from './cn'

export type BadgeVariant = 'default' | 'muted' | 'success' | 'warn' | 'destructive' | 'outline' | 'solid'
export type BadgeSize = 'default' | 'xs' | 'overlay'

export const badgeVariants = cva(
  'inline-flex w-fit shrink-0 items-center gap-1 rounded-[3px] font-medium leading-none whitespace-nowrap [&_svg]:pointer-events-none',
  {
    variants: {
      variant: {
        default: 'bg-primary/10 text-primary',
        muted: 'bg-muted text-muted-foreground',
        success: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-300',
        warn: 'bg-amber-500/10 text-amber-600 dark:text-amber-300',
        destructive: 'bg-destructive/10 text-destructive',
        outline: 'border border-(--ui-stroke-secondary) text-muted-foreground',
        // A solid fill: icon-corner counts (the title bar's unread).
        solid: 'bg-primary text-primary-foreground',
      } satisfies Record<BadgeVariant, string>,
      size: {
        default: 'px-1.5 py-0.5 text-[0.65rem] [&_svg]:size-3',
        xs: 'px-1 py-px text-[0.6rem] [&_svg]:size-2.5',
        overlay: 'h-2 min-w-2 justify-center rounded-[2px] px-px text-[7px] font-semibold tabular-nums',
      } satisfies Record<BadgeSize, string>,
    },
  },
)

export const Badge = ({
  asChild = false,
  className,
  size = 'default',
  variant = 'default',
  ...props
}: ComponentProps<'span'> & {
  readonly variant?: BadgeVariant
  readonly size?: BadgeSize
  readonly asChild?: boolean
}) => {
  const Comp = asChild ? Slot.Root : 'span'
  return (
    <Comp
      className={cn(badgeVariants({ size, variant }), className)}
      data-slot="badge"
      data-variant={variant}
      {...props}
    />
  )
}
