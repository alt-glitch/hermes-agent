/**
 * The one form-control chrome (`main`'s `components/ui/control.ts`): input, textarea and the select
 * trigger. 2.5px radius, 12px text, sized by padding; the field look itself (fill, border tint,
 * hover, focus, invalid) is `.desktop-input-chrome` in `kit.css`. Each control also carries
 * `data-field-size`, which the portal restyle keys on.
 */

import { cva } from 'class-variance-authority'

export type ControlSize = 'xs' | 'sm' | 'default' | 'lg'

export const controlVariants = cva(
  'desktop-input-chrome w-full min-w-0 rounded-[2.5px] border text-xs leading-4 text-foreground outline-none placeholder:text-muted-foreground disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50',
  {
    variants: {
      size: {
        xs: 'px-2 py-0.5 text-[0.6875rem] leading-4',
        sm: 'px-2 py-1',
        default: 'px-2.5 py-1.5',
        lg: 'px-3 py-2 text-sm leading-5',
      } satisfies Record<ControlSize, string>,
    },
  },
)
