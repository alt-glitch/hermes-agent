/**
 * A single-line field (`main`'s `components/ui/input.tsx`) on the shared control chrome. With a
 * leading or trailing adornment (a `$`, a unit) the wrapper takes the chrome and the field goes
 * bare, so the whole reads as one box.
 */

import type { ComponentProps, ReactNode } from 'react'

import { cn } from './cn'
import { controlVariants, type ControlSize } from './control'

type InputProps = Omit<ComponentProps<'input'>, 'size' | 'prefix'> & {
  readonly size?: ControlSize
  /** Drawn inside the field before the text. */
  readonly prefix?: ReactNode
  /** Drawn inside the field after the text. */
  readonly suffix?: ReactNode
  /** The wrapper's classes, when an adornment makes one. */
  readonly containerClassName?: string
}

export const Input = ({
  className,
  containerClassName,
  prefix,
  suffix,
  size = 'default',
  ...props
}: InputProps) => {
  const grouped = prefix !== undefined || suffix !== undefined
  const field = (
    <input
      // Code, config and search fields, not prose: a caller may turn these back on.
      autoCapitalize="off"
      autoComplete="off"
      autoCorrect="off"
      className={cn(
        grouped
          ? 'min-w-0 flex-1 border-0 bg-transparent p-0 text-xs leading-4 text-foreground outline-none placeholder:text-muted-foreground'
          : controlVariants({ size }),
        'selection:bg-primary selection:text-primary-foreground file:inline-flex file:h-7 file:border-0 file:bg-transparent file:text-xs file:font-medium file:text-foreground',
        className,
      )}
      data-field={grouped ? 'bare' : undefined}
      data-field-size={grouped ? undefined : size}
      data-slot="input"
      spellCheck={false}
      {...props}
    />
  )
  if (!grouped) return field
  return (
    <div
      className={cn(
        controlVariants({ size }),
        'inline-flex items-center gap-1',
        props.disabled === true && 'cursor-not-allowed opacity-50',
        containerClassName,
      )}
      data-field-size={size}
      data-slot="input-group"
    >
      {prefix !== undefined && (
        <span className="pointer-events-none shrink-0 select-none text-muted-foreground">{prefix}</span>
      )}
      {field}
      {suffix !== undefined && (
        <span className="pointer-events-none shrink-0 select-none text-muted-foreground">{suffix}</span>
      )}
    </div>
  )
}
