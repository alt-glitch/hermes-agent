/** A multi-line field (`main`'s `components/ui/textarea.tsx`) on the shared control chrome. */

import type { ComponentProps } from 'react'

import { cn } from './cn'
import { controlVariants, type ControlSize } from './control'

export const Textarea = ({
  className,
  size = 'default',
  ...props
}: ComponentProps<'textarea'> & { readonly size?: ControlSize }) => (
  <textarea
    // Code, config and prompt fields, not prose: a caller may turn these back on.
    autoCapitalize="off"
    autoComplete="off"
    autoCorrect="off"
    className={cn(controlVariants({ size }), 'min-h-16', className)}
    data-field-size={size}
    data-slot="textarea"
    spellCheck={false}
    {...props}
  />
)
