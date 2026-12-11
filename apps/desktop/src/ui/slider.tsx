/**
 * The one range control (`main`'s `components/ui/slider.tsx`): a hairline track in the stroke tint,
 * the native thumb in the primary accent.
 */

import type { ComponentProps } from 'react'

import { cn } from './cn'

export const Slider = ({ className, style, ...props }: Omit<ComponentProps<'input'>, 'type'>) => (
  <input
    className={cn(
      'h-1 w-40 cursor-pointer appearance-none rounded-full bg-(--ui-stroke-tertiary)',
      className,
    )}
    data-slot="slider"
    style={{ accentColor: 'var(--dt-primary)', ...style }}
    type="range"
    {...props}
  />
)
