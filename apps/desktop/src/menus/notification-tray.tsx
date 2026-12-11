/**
 * The portal's notification tray behind the rail's Notifications row: the app's own notices
 * (main's introduction cards), each with Open and Dismiss. A notice is new until the tray has
 * been opened once with it listed; the rail counts the new ones. What was seen and dismissed is
 * kept in this machine's storage, so it stays read across restarts and windows.
 */

import { Popover } from 'radix-ui'
import { useEffect, useMemo, useState } from 'react'

import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { createStore, type ReadStore } from '../core/store'
import type { KeyValue } from '../core/kv'
import type { MessageKey } from '../i18n/types'
import { Codicon } from '../ui/icon'
import './notification-tray.css'

interface Notice {
  readonly id: string
  readonly glyph: string
  readonly title: MessageKey
  readonly description: MessageKey
  readonly action: MessageKey
}

/** Main's introduction notices, in its order. */
const NOTICES: readonly Notice[] = [
  {
    id: 'rename',
    glyph: 'robot',
    title: 'features.discovery.renameItem.title',
    description: 'features.discovery.renameItem.description',
    action: 'features.discovery.renameItem.action',
  },
  {
    id: 'first-time',
    glyph: 'sparkle',
    title: 'features.firstTime.tray.meet.title',
    description: 'features.firstTime.tray.meet.description',
    action: 'features.firstTime.tray.meet.action',
  },
  {
    id: 'check-in',
    glyph: 'comment',
    title: 'features.firstTime.tray.checkIn.title',
    description: 'features.firstTime.tray.checkIn.description',
    action: 'features.firstTime.tray.checkIn.action',
  },
]

const KEY = 'hermes.desktop.notificationTray.v1'

interface TrayRecord {
  readonly seen: readonly string[]
  readonly cleared: readonly string[]
}

const EMPTY: TrayRecord = { seen: [], cleared: [] }

const strings = (value: unknown): readonly string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []

const parse = (raw: string | null): TrayRecord => {
  if (raw === null) return EMPTY
  try {
    const value = JSON.parse(raw) as Record<string, unknown>
    return { seen: strings(value['seen']), cleared: strings(value['cleared']) }
  } catch {
    return EMPTY
  }
}

/** The tray's record on this machine; `follow` keeps it in step with other windows' writes. */
const trayStore = (
  kv: KeyValue,
): ReadStore<TrayRecord> & { write(next: TrayRecord): void; follow(): () => void } => {
  const store = createStore(parse(kv.get(KEY)))
  return {
    get: store.get,
    subscribe: store.subscribe,
    write: next => {
      kv.set(KEY, JSON.stringify(next))
      store.set(next)
    },
    follow: () => kv.subscribe(key => key === KEY && store.set(parse(kv.get(KEY)))),
  }
}

export const NotificationTray = () => {
  const { t, kv } = useServices()
  const { newChat } = useCommands()
  const tray = useMemo(() => trayStore(kv), [kv])
  useEffect(() => tray.follow(), [tray])
  const record = useStore(tray)
  const listed = NOTICES.filter(notice => !record.cleared.includes(notice.id))
  const unseen = listed.filter(notice => !record.seen.includes(notice.id))
  const [open, setOpen] = useState(false)
  // The notices that were new when the tray opened keep their badge until it closes.
  const [newOnOpen, setNewOnOpen] = useState<ReadonlySet<string>>(new Set())
  const title = t.t('features.discovery.tray.title')
  const onOpenChange = (next: boolean) => {
    if (next) {
      setNewOnOpen(new Set(unseen.map(notice => notice.id)))
      tray.write({ ...record, seen: [...new Set([...record.seen, ...listed.map(notice => notice.id)])] })
    }
    setOpen(next)
  }
  const clear = (id: string) => tray.write({ ...record, cleared: [...record.cleared, id] })
  const openNotice = () => {
    setOpen(false)
    newChat()
  }
  return (
    <Popover.Root onOpenChange={onOpenChange} open={open}>
      <Popover.Trigger
        aria-description={unseen.length > 0 ? t.t('features.discovery.tray.unseen') : undefined}
        aria-label={title}
        className="portal-nav-row"
        type="button"
      >
        <span aria-hidden className="portal-nav-row-icon">
          <Codicon name="bell" />
        </span>
        <span className="portal-nav-row-label">{title}</span>
        {unseen.length > 0 && (
          <span aria-hidden className="portal-nav-row-count">
            {unseen.length}
          </span>
        )}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content align="end" aria-label={title} className="tray" collisionPadding={8} side="right">
          <h2 className="tray-heading">{t.t('features.discovery.tray.heading')}</h2>
          {listed.length === 0 ? (
            <p className="tray-empty">{t.t('features.discovery.tray.empty')}</p>
          ) : (
            <ul className="tray-items">
              {listed.map(notice => (
                <li key={notice.id}>
                  <article className="tray-card">
                    <Codicon className="tray-glyph" name={notice.glyph} />
                    <div className="tray-card-text">
                      <h3 className="tray-card-title">
                        {t.t(notice.title)}
                        {newOnOpen.has(notice.id) && (
                          <span className="tray-badge">{t.t('features.discovery.tray.newBadge')}</span>
                        )}
                      </h3>
                      <p className="tray-card-line">{t.t(notice.description)}</p>
                    </div>
                    <button className="tray-card-action" onClick={openNotice} type="button">
                      {t.t(notice.action)}
                      <Codicon name="chevron-right" />
                    </button>
                    <button
                      aria-label={t.t('features.discovery.tray.dismiss')}
                      className="tray-card-clear"
                      onClick={() => clear(notice.id)}
                      type="button"
                    >
                      <Codicon name="close" />
                    </button>
                  </article>
                </li>
              ))}
            </ul>
          )}
          <div className="tray-actions">
            <button className="tray-primary" onClick={openNotice} type="button">
              {t.t('features.discovery.tray.openIntroduction')}
            </button>
            {listed.some(notice => newOnOpen.has(notice.id)) && (
              <button className="tray-secondary" onClick={() => setNewOnOpen(new Set())} type="button">
                {t.t('features.discovery.tray.markAllRead')}
              </button>
            )}
          </div>
          <p className="tray-footnote">{t.t('features.discovery.tray.footnote')}</p>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}
