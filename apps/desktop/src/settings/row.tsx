/** The one settings row: a name and an optional description on the left, the control on the right. */

import type { ReactNode } from 'react'

export const SettingRow = ({
  label,
  description,
  control,
  kind,
  badge,
}: {
  readonly label: ReactNode
  readonly description?: ReactNode
  readonly control: ReactNode
  /** The control's kind, for spacing that depends on it. */
  readonly kind?: string
  /** Shown after the name (a status pill). */
  readonly badge?: ReactNode
}) => (
  <div className="s-row" data-kind={kind}>
    <div className="s-row-copy">
      <div className="s-row-title">
        <span>{label}</span>
        {badge}
      </div>
      {description !== undefined && description !== null && <div className="s-row-desc">{description}</div>}
    </div>
    <div className="s-row-control">{control}</div>
  </div>
)
