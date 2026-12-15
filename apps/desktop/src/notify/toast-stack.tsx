/**
 * The toasts of one corner, drawn as main's notification stack: the newest on top, the older ones
 * folded behind "N more notifications" with Clear all; each toast its kind's icon, title, words,
 * an action button and a dismiss button. An action runs once and the toast leaves with it.
 */

import { CircleAlert, CircleCheck, Info, TriangleAlert } from 'lucide-react'
import { useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import type { Toast, ToastKind } from './toasts'
import './toasts.css'

const ICONS = {
  error: CircleAlert,
  warning: TriangleAlert,
  info: Info,
  success: CircleCheck,
} as const satisfies Record<ToastKind, unknown>

const ToastCard = ({ toast }: { readonly toast: Toast }) => {
  const { t, toasts } = useServices()
  const Icon = ICONS[toast.kind]
  return (
    <div
      aria-live={toast.kind === 'error' ? 'assertive' : 'polite'}
      className="toast"
      data-kind={toast.kind}
      role={toast.kind === 'error' ? 'alert' : 'status'}
    >
      <Icon aria-hidden className="toast-icon" size={16} />
      <div className="toast-body">
        {toast.title !== null && (
          <div className="toast-title" title={toast.title}>
            {toast.title}
          </div>
        )}
        <p className="toast-message">{toast.message}</p>
        {(toast.action !== null || toast.secondary !== null) && (
          <div className="toast-actions">
            {[toast.action, toast.secondary].map(
              (action, index) =>
                action !== null && (
                  <button
                    className="toast-action"
                    data-secondary={index === 1 || undefined}
                    key={action.label}
                    onClick={() => {
                      toasts.dismiss(toast.id)
                      action.run()
                    }}
                    type="button"
                  >
                    {action.label}
                  </button>
                ),
            )}
          </div>
        )}
      </div>
      <button
        aria-label={t.t('notifications.dismiss')}
        className="toast-dismiss"
        onClick={() => toasts.dismiss(toast.id)}
        type="button"
      >
        <Codicon name="close" />
      </button>
    </div>
  )
}

/** The toasts placed in `where` (null: every toast, the portal's single corner). */
export const ToastStack = ({ where }: { readonly where: Toast['placement'] | null }) => {
  const { t, toasts } = useServices()
  const all = useStore(toasts.state)
  const [expanded, setExpanded] = useState(false)
  const shown = where === null ? all : all.filter(toast => toast.placement === where)
  const [newest, ...older] = shown
  if (newest === undefined) return null
  return (
    <>
      <div className="toast-surface">
        <ToastCard toast={newest} />
      </div>
      {expanded &&
        older.map(toast => (
          <div className="toast-surface" key={toast.id}>
            <ToastCard toast={toast} />
          </div>
        ))}
      {older.length > 0 && (
        <div className="toast-controls">
          <button className="toast-text-button" onClick={() => setExpanded(!expanded)} type="button">
            {expanded ? t.t('notifications.hide') : t.t('notifications.show')}{' '}
            {t.t('notifications.more', { count: older.length })}
          </button>
          <button
            className="toast-text-button"
            onClick={() => toasts.clear(shown.map(toast => toast.id))}
            type="button"
          >
            {t.t('notifications.clearAll')}
          </button>
        </div>
      )}
    </>
  )
}
