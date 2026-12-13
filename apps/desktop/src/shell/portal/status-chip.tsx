/** One chip of the portal status bar (main `redesign/portal-status-bar.tsx`). */

import type { ReactNode } from 'react'

/** main's classic statusbar action, which every chip's own element keeps inside its box. */
export const STATUS_ACTION =
  'inline-flex h-full items-center gap-1 rounded-none px-1.5 text-[0.6875rem] text-(--ui-text-tertiary) transition-colors hover:bg-(--chrome-action-hover) hover:text-foreground disabled:cursor-default disabled:opacity-45'

/** One chip on the bar: the box the bar lays out, holding the item's own element. A chip the user
 * can name in the bar's menu carries that name (main: the sortable chip's `toggleLabel`). */
export const StatusChip = ({
  item,
  label,
  children,
}: {
  readonly item: string
  readonly label?: string
  readonly children: ReactNode
}) =>
  label === undefined ? (
    <div data-slot="portal-status-bar-chip" data-status-item={item}>
      {children}
    </div>
  ) : (
    <div
      aria-label={label}
      data-slot="portal-status-bar-chip"
      data-status-item={item}
      role="button"
      tabIndex={-1}
    >
      {children}
    </div>
  )
