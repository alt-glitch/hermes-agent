/** A notice on a page or in a dialog (`main`'s `components/ui/alert.tsx`): an optional glyph, a title, a description. */

import { cva } from 'class-variance-authority'
import type { ComponentProps } from 'react'

import { cn } from './cn'

export type AlertVariant = 'default' | 'destructive' | 'warning' | 'success'

const alertVariants = cva(
  'relative grid w-full grid-cols-[auto_minmax(0,1fr)] items-start gap-x-3 gap-y-1 rounded-lg border bg-card px-4 py-3 text-sm text-card-foreground shadow-xs [&>svg]:mt-0.5 [&>svg]:size-4 [&>svg]:shrink-0',
  {
    variants: {
      variant: {
        default: 'border-border',
        destructive:
          'border-destructive/35 bg-[color-mix(in_srgb,var(--dt-card)_96%,var(--dt-destructive)_4%)] [&>svg]:text-destructive',
        warning:
          'border-primary/30 bg-[color-mix(in_srgb,var(--dt-card)_96%,var(--dt-primary)_4%)] [&>svg]:text-primary',
        success:
          'border-primary/25 bg-[color-mix(in_srgb,var(--dt-card)_97%,var(--dt-primary)_3%)] [&>svg]:text-primary',
      } satisfies Record<AlertVariant, string>,
    },
  },
)

export const Alert = ({
  className,
  variant = 'default',
  ...props
}: ComponentProps<'div'> & { readonly variant?: AlertVariant }) => (
  <div
    className={cn(alertVariants({ variant }), className)}
    data-slot="alert"
    data-variant={variant}
    role="alert"
    {...props}
  />
)

export const AlertTitle = ({ className, ...props }: ComponentProps<'div'>) => (
  <div
    className={cn('col-start-2 line-clamp-1 min-h-4 font-medium tracking-tight text-foreground', className)}
    data-slot="alert-title"
    {...props}
  />
)

export const AlertDescription = ({ className, ...props }: ComponentProps<'div'>) => (
  <div
    className={cn(
      'col-start-2 grid justify-items-start gap-1 text-muted-foreground [&_p]:leading-relaxed',
      className,
    )}
    data-slot="alert-description"
    {...props}
  />
)
