/**
 * The frame every overlay page (Profiles, Agents, Cron, Webhooks, Session import, Starmap) is drawn
 * in. Classic: a card over the whole dimmed window, a Close in its top-right corner; Escape or a
 * click on the dimmed edge closes it, and focus stays where it was (the shell behind stays usable).
 * Portal: the workspace card beside the rail; the page takes focus so Tab enters it, and a quiet
 * Close floats at its top-end corner unless the page is a rail destination of its own.
 */

import { useEffect, useRef, type ReactNode } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import './frame.css'

export interface OverlayFrameProps {
  /** The close button's name (`Close profiles`). */
  readonly closeLabel: string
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
  hideClose = false,
  actions,
  surface = 'chat',
  children,
}: OverlayFrameProps) => {
  const { look, navigate } = useServices()
  const shell = useStore(look, value => value.shell)
  const page = useRef<HTMLDivElement>(null)
  const close = (): void => navigate({ kind: 'new-chat' })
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

  // The portal page takes focus so Tab enters it rather than the rail behind it; classic's card
  // leaves the shell usable and focus where it was.
  useEffect(() => {
    if (shell !== 'portal') return
    const root = page.current
    if (root !== null && !root.contains(document.activeElement)) root.focus({ preventScroll: true })
  }, [shell])

  const closeButton = (
    <button aria-label={closeLabel} className="overlay-close" onClick={close} type="button">
      <Codicon name="close" />
    </button>
  )

  if (shell === 'portal')
    return (
      <div className="overlay-page" data-surface={surface} ref={page} tabIndex={-1}>
        <div className="overlay-page-content">{children}</div>
        {(actions !== undefined || !hideClose) && (
          <div className="overlay-page-chrome">
            {actions}
            {!hideClose && closeButton}
          </div>
        )}
      </div>
    )

  return (
    <div
      className="overlay-backdrop"
      data-overlay-surface=""
      onClick={event => {
        if (event.target === event.currentTarget) close()
      }}
      role="presentation"
    >
      <div className="overlay-card" data-glass-raised="" data-surface={surface}>
        <div className="overlay-card-band">
          <div className="overlay-card-tools">
            {actions}
            {closeButton}
          </div>
        </div>
        <div className="overlay-card-content">{children}</div>
      </div>
    </div>
  )
}
