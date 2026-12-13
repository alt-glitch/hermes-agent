/** Portal pages take focus so Tab starts inside the page. The rail stays available. */

import { useEffect, useRef, type ReactNode } from 'react'

import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import './frame.css'

export interface OverlayFrameProps {
  /** The close button's name (`Close profiles`). */
  readonly closeLabel: string
  readonly onClose?: () => void
  /** Portal only: a rail destination (Routines, Agents) has no Close of its own. */
  readonly hideClose?: boolean
  /** Controls on the close button's row, to its left (Session import's Refresh). */
  readonly actions?: ReactNode
  /** The card's own surface variant (`elevated`: Session import's raised ground). */
  readonly surface?: 'chat' | 'elevated'
  readonly children: ReactNode
}

/** True while a menu or dialog of the page is open: Escape belongs to it, not to the page. */
const layerAbove = (): boolean =>
  document.querySelector('[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]') !== null

export const OverlayFrame = ({
  closeLabel,
  onClose,
  hideClose = false,
  actions,
  surface = 'chat',
  children,
}: OverlayFrameProps) => {
  const { chat, navigate } = useServices()
  const page = useRef<HTMLDivElement>(null)
  const close = onClose ?? (() => navigate(chat.get()))
  const closeRef = useRef(close)
  closeRef.current = close

  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape' || event.defaultPrevented || layerAbove()) return
      event.preventDefault()
      closeRef.current()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    const root = page.current
    if (root !== null && !root.contains(document.activeElement)) root.focus({ preventScroll: true })
  }, [])

  const closeButton = (
    <button aria-label={closeLabel} className="overlay-close" onClick={close} type="button">
      <Codicon name="close" />
    </button>
  )

  return (
    <div
      className="overlay-page"
      data-overlay-surface=""
      data-page-surface=""
      data-surface={surface}
      ref={page}
      tabIndex={-1}
    >
      <div className="overlay-page-content">{children}</div>
      {(actions !== undefined || !hideClose) && (
        <div className="overlay-page-chrome">
          {actions}
          {!hideClose && closeButton}
        </div>
      )}
    </div>
  )
}
