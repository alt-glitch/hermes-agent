/** Loading stand-ins (`main`'s `components/ui/skeleton.tsx`): a block, and an inline count chip. */

import type { ComponentProps } from 'react'

import { cn } from './cn'

export const Skeleton = ({ className, ...props }: ComponentProps<'div'>) => (
  <div className={cn('animate-pulse rounded-md bg-accent', className)} data-slot="skeleton" {...props} />
)

/** A pulsing chip standing in for a small count while it loads. */
export const CountSkeleton = ({ className, ...props }: ComponentProps<'span'>) => (
  <span
    className={cn('inline-block h-2 w-3.5 translate-y-px animate-pulse rounded-sm bg-current/25', className)}
    data-slot="count-skeleton"
    {...props}
  />
)
