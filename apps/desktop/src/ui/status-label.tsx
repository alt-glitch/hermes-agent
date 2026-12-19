/** One uppercase status pill (CONNECTED, FAILED, WAITING, OFF): main's `app/redesign/status-label.tsx`. One
 *  weight, one size, and the token pairs main proves at 4.5:1 or more in both modes. */
import './status-label.css'

import type { ReactNode } from 'react'

import { cn } from './cn'

export type StatusLabelTone = 'ok' | 'error' | 'warn' | 'neutral'

export const StatusLabel = ({
  children,
  className,
  tone = 'neutral',
}: {
  readonly children: ReactNode
  readonly className?: string
  readonly tone?: StatusLabelTone
}) => (
  <span className={cn('status-label', className)} data-tone={tone}>
    {children}
  </span>
)
