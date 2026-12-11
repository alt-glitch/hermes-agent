/** A checkbox on Radix (`main`'s `components/ui/checkbox.tsx`), and its look for rows that toggle. */

import { Checkbox as CheckboxPrimitive } from 'radix-ui'
import type { ComponentProps } from 'react'

import { cn } from './cn'
import { Codicon } from './icon'

const BOX =
  'group peer size-4 shrink-0 rounded-sm border border-input shadow-xs outline-none transition-shadow data-[state=checked]:border-primary data-[state=checked]:bg-primary data-[state=checked]:text-primary-foreground data-[state=indeterminate]:border-primary data-[state=indeterminate]:bg-primary data-[state=indeterminate]:text-primary-foreground'

export const Checkbox = ({ className, ...props }: ComponentProps<typeof CheckboxPrimitive.Root>) => (
  <CheckboxPrimitive.Root
    className={cn(
      BOX,
      'focus-visible:outline-hidden focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40',
      className,
    )}
    data-slot="checkbox"
    {...props}
  >
    <CheckboxPrimitive.Indicator
      className="flex items-center justify-center text-current"
      data-slot="checkbox-indicator"
    >
      {/* codicon.css sets `display: inline-block` above a bare `hidden`, hence the important modifier. */}
      <Codicon className="hidden! group-data-[state=checked]:block!" name="check" size="0.875rem" />
      <Codicon className="hidden! group-data-[state=indeterminate]:block!" name="dash" size="0.875rem" />
    </CheckboxPrimitive.Indicator>
  </CheckboxPrimitive.Root>
)

/** The checkbox's look without a control, for a row that is itself the toggle (a button cannot nest one). */
export const CheckboxMark = ({
  checked,
  className,
}: {
  readonly checked: boolean
  readonly className?: string
}) => (
  <span
    aria-hidden
    className={cn(BOX, 'grid place-items-center', className)}
    data-slot="checkbox-mark"
    data-state={checked ? 'checked' : 'unchecked'}
  >
    {checked && <Codicon name="check" size="0.875rem" />}
  </span>
)
