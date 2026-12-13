/**
 * A grouped one-row toggle for small mutually exclusive choices (main
 * `components/ui/segmented-control.tsx`): a tinted track with a raised active pill; the portal
 * restyle keys on `data-slot="segmented-control"` (portal-controls.css).
 */

import type { ReactNode } from 'react'

import { cn } from './cn'

export interface SegmentedControlOption<T extends string> {
  readonly id: T
  readonly label: ReactNode
}

export const SegmentedControl = <T extends string>({
  className,
  disabled = false,
  onChange,
  options,
  sizing = 'equal',
  value,
}: {
  readonly options: readonly SegmentedControlOption<T>[]
  readonly value: T
  readonly onChange: (id: T) => void
  readonly className?: string
  /** Dims the whole track and blocks selection. */
  readonly disabled?: boolean
  /** `equal` gives every option the widest option's width; `content` sizes each to its label. */
  readonly sizing?: 'equal' | 'content'
}) => (
  <div
    className={cn(
      'inline-grid w-fit grid-flow-col gap-0.5 rounded-[5px] bg-(--ui-bg-tertiary) p-0.5',
      sizing === 'equal' ? 'auto-cols-fr' : 'auto-cols-max',
      disabled && 'opacity-50',
      className,
    )}
    data-slot="segmented-control"
  >
    {options.map(({ id, label }) => {
      const active = value === id
      return (
        <button
          aria-pressed={active}
          className={cn(
            'flex items-center justify-center gap-1 rounded-[3px] px-2.5 py-0.5 text-[0.6875rem] font-medium transition-colors hover:transition-none disabled:cursor-default',
            active
              ? 'bg-background text-foreground shadow-sm'
              : 'text-muted-foreground hover:text-foreground',
          )}
          disabled={disabled}
          key={id}
          onClick={() => onChange(id)}
          type="button"
        >
          {label}
        </button>
      )
    })}
  </div>
)
