/**
 * The HUD's notices: a short warning the HUD raises itself (voice unavailable), shown in its
 * Notifications region at the bottom and gone after a few seconds or on Dismiss. One notice per
 * key: raising it again restarts its time rather than stacking a copy.
 */

import { useServices } from '../app/services'
import { createStore, type ReadStore } from '../core/store'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'

export interface Notice {
  readonly key: string
  readonly title: string
  readonly body: string
}

export interface HudNotices {
  readonly list: ReadStore<readonly Notice[]>
  show(notice: Notice): void
  dismiss(key: string): void
}

const SHOWN_MS = 6000

export const createHudNotices = (): HudNotices => {
  const list = createStore<readonly Notice[]>([])
  const timers = new Map<string, ReturnType<typeof setTimeout>>()
  const dismiss = (key: string): void => {
    clearTimeout(timers.get(key))
    timers.delete(key)
    list.update(current => current.filter(notice => notice.key !== key))
  }
  return {
    list,
    dismiss,
    show: notice => {
      clearTimeout(timers.get(notice.key))
      list.update(current => [...current.filter(shown => shown.key !== notice.key), notice])
      timers.set(
        notice.key,
        setTimeout(() => dismiss(notice.key), SHOWN_MS),
      )
    },
  }
}

export const NoticeRegion = ({
  notices,
  className,
}: {
  readonly notices: HudNotices
  readonly className: string
}) => {
  const { t } = useServices()
  const list = useStore(notices.list)
  return (
    <section aria-label={t.t('notifications.region')} className={className}>
      {list.map(notice => (
        <div className="hud-notice" key={notice.key} role="status">
          <Codicon className="hud-notice-icon" name="warning" />
          <div className="hud-notice-text">
            <div className="hud-notice-title">{notice.title}</div>
            <div className="hud-notice-body">{notice.body}</div>
          </div>
          <button
            aria-label={t.t('notifications.dismiss')}
            className="hud-notice-close"
            onClick={() => notices.dismiss(notice.key)}
            type="button"
          >
            <Codicon name="close" />
          </button>
        </div>
      ))}
    </section>
  )
}
