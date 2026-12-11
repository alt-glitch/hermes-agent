/**
 * The one empty state (`main`'s `components/ui/empty-state.tsx`): a title, a line of help and at
 * most one labelled action that starts the missing thing ("New schedule"), never a bare glyph.
 */

import type { ReactNode } from 'react'

import { cn } from './cn'

export const EmptyState = ({
  title,
  description,
  action,
  className,
}: {
  readonly title?: ReactNode
  readonly description?: ReactNode
  readonly action?: ReactNode
  readonly className?: string
}) => (
  <div className={cn('grid min-h-48 place-items-center text-center', className)} data-slot="empty-state">
    <div>
      {title !== undefined && (
        <div className="text-sm font-medium" data-slot="empty-state-title">
          {title}
        </div>
      )}
      {description !== undefined && (
        <div className="mt-1 text-xs text-muted-foreground" data-slot="empty-state-description">
          {description}
        </div>
      )}
      {action !== undefined && (
        <div className="mt-3" data-slot="empty-state-action">
          {action}
        </div>
      )}
    </div>
  </div>
)
