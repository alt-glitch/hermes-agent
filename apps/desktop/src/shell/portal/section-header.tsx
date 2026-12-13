/**
 * A Chats panel section's header (main `chat/sidebar/portal/portal-section-header.tsx`): its label,
 * a disclosure chevron when the section folds, a count badge (Agents), and an action at its end.
 */

import type { ReactNode } from 'react'

import { PixelIcon } from '../../ui/pixel-icon'

export const SectionHeader = ({
  label,
  open,
  onToggle,
  disabled = false,
  count,
  action,
}: {
  readonly label: string
  /** Present only for a section that folds; the header then is the disclosure button. */
  readonly open?: boolean
  readonly onToggle?: () => void
  readonly disabled?: boolean
  /** A count badge beside the label. */
  readonly count?: number
  readonly action?: ReactNode
}) => {
  const trailing = (
    <>
      {onToggle && <PixelIcon className="portal-section-chevron" name="chevron-down" />}
      {count !== undefined && count > 0 && (
        <span aria-hidden className="portal-section-count">
          {count}
        </span>
      )}
    </>
  )
  return (
    <div className="portal-section-header" data-slot="sidebar-section-label">
      {onToggle ? (
        <button
          aria-expanded={open}
          className="portal-section-title"
          data-slot="row-button"
          disabled={disabled}
          onClick={onToggle}
          type="button"
        >
          <span className="portal-section-label">{label}</span>
          {trailing}
        </button>
      ) : (
        <span className="portal-section-title">
          <span className="portal-section-label">{label}</span>
          {trailing}
        </span>
      )}
      {action}
    </div>
  )
}
