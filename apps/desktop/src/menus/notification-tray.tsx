/**
 * The portal's notification tray behind the rail's Notifications row: the app's own notices
 * and the latest finished routine with a result, each with Open and Dismiss. A notice is new until the tray has
 * been opened once with it listed; the rail counts the new ones. What was seen and dismissed is
 * kept in this machine's storage, so it stays read across restarts and windows.
 */

import { Popover } from 'radix-ui'
import { useEffect, useMemo, useState } from 'react'

import { useServices } from '../app/services'
import { useReopenableSplash } from '../onboarding/first-splash'
import { reopenable, type Splash } from '../onboarding/guidance'
import { checkInMark } from '../onboarding/landing'
import { LEDGER_KEY } from '../telemetry/consent'
import { useStore } from '../core/react'
import { createResource } from '../core/latest'
import { NONE } from '../core/store'
import { profileLabel } from '../profiles/label'
import { clockTime } from '../ui/time'
import { latestResult, trayStore } from './tray'
import type { MessageKey } from '../i18n/types'
import { Codicon } from '../ui/icon'
import './notification-tray.css'
import { useUsageStatsNotice } from '../telemetry/usage-offer'

interface Notice {
  readonly id: Splash | 'check-in'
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

// The scheduler can run outside this process, without a wire event. Read
// each agent's snapshot through the active gateway, never start its peer.
const useRoutineResult = () => {
  const { profiles, backends } = useServices()
  const agents = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  const results = useMemo(
    () =>
      createResource(async () => {
        const client = await backends.client()
        const names = new Set([backends.home(), ...agents.map(agent => agent.name)])
        const rows = await Promise.allSettled(
          [...names].map(async profile => ({
            profile,
            data: await client.call('cron.profile', { name: profile }),
          })),
        )
        return latestResult(
          backends.connection,
          rows.flatMap(row => (row.status === 'fulfilled' ? [row.value] : [])),
        )
      }),
    [agents, backends],
  )
  useEffect(() => {
    const refresh = () => void results.load(backends.connection)
    refresh()
    const timer = setInterval(refresh, 60_000)
    return () => clearInterval(timer)
  }, [results, backends])
  const result = useStore(results.state, state => state.value)
  const profile = result?.query.profile ?? ''
  const agent = profileLabel(
    agents.find(item => item.name === profile) ?? { name: profile, display_name: null },
  )
  return { result, agent, refresh: () => void results.load(backends.connection) }
}

export const NotificationTray = () => {
  const { t, kv, navigate, clock, splash, prefs, checkInReopened } = useServices()
  const { result, agent, refresh } = useRoutineResult()
  const usage = useUsageStatsNotice()
  const ledger = useStore(prefs, values => values[LEDGER_KEY])
  // Main reopens a splash over a new chat (tray-items.tsx), and only once it has been seen.
  const reopen = (kind: Splash) => {
    splash.set({ kind, reason: 'reopened' })
    navigate({ kind: 'new-chat' })
  }
  const introduction = useReopenableSplash()
  const tray = useMemo(() => trayStore(kv), [kv])
  useEffect(() => tray.follow(), [tray])
  const record = useStore(tray)
  // Main lists a splash once it has been seen, and the check-in once Dismiss put it away (tray-items.tsx).
  const offered = NOTICES.filter(item =>
    item.id === 'check-in' ? checkInMark(ledger) === 'dismissed' : reopenable(ledger, item.id),
  )
  // The check-in comes back on a new chat's landing for this window (main store/check-in.ts reopenCheckIn).
  const reopenCheckIn = () => {
    checkInReopened.set(true)
    navigate({ kind: 'new-chat' })
  }
  const introductions = offered.map(item => ({
    id: item.id,
    glyph: item.glyph,
    title: t.t(item.title),
    description: t.t(item.description),
    action: t.t(item.action),
    open: () => (item.id === 'check-in' ? reopenCheckIn() : reopen(item.id)),
  }))
  const notices = [
    ...(usage.notice ? [usage.notice] : []),
    ...(result
      ? [
          {
            id: result.id,
            title: result.title,
            glyph: 'clock',
            description: t.t('features.discovery.routineResult.description', {
              agent,
              when: clockTime(result.at, t.locale, clock()),
            }),
            action: t.t('features.discovery.routineResult.action'),
            open: () => navigate({ kind: 'page', page: 'cron', query: result.query }),
          },
          ...introductions,
        ]
      : introductions),
  ]
  const listed = notices.filter(notice => !record.cleared.includes(notice.id))
  const unseen = listed.filter(notice => !record.seen.includes(notice.id))
  const [open, setOpen] = useState(false)
  // The notices that were new when the tray opened keep their badge until it closes.
  const [newOnOpen, setNewOnOpen] = useState<ReadonlySet<string>>(new Set())
  const title = t.t('features.discovery.tray.title')
  const isNew = (id: string) => newOnOpen.has(id) || !record.seen.includes(id)
  const onOpenChange = (next: boolean) => {
    if (next) {
      setNewOnOpen(new Set(unseen.map(notice => notice.id)))
      refresh()
    }
    if (unseen.length) tray.see(unseen.map(notice => notice.id))
    setOpen(next)
  }
  const openIntroduction = () => {
    onOpenChange(false)
    if (introduction !== null) reopen(introduction)
  }
  return (
    <Popover.Root onOpenChange={onOpenChange} open={open}>
      {usage.dialog}
      <Popover.Trigger
        aria-description={unseen.length > 0 ? t.t('features.discovery.tray.unseen') : undefined}
        aria-label={title}
        className="portal-nav-row"
        data-nav-spot="notifications"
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
                  <article className="tray-card" data-routine={notice.id === result?.id || undefined}>
                    <Codicon className="tray-glyph" name={notice.glyph} />
                    <div className="tray-card-text">
                      <h3 className="tray-card-title">
                        {notice.title}
                        {isNew(notice.id) && (
                          <span className="tray-badge">{t.t('features.discovery.tray.newBadge')}</span>
                        )}
                      </h3>
                      <p className="tray-card-line">{notice.description}</p>
                    </div>
                    <button
                      className="tray-card-action"
                      onClick={() => {
                        onOpenChange(false)
                        notice.open()
                      }}
                      type="button"
                    >
                      {notice.action}
                      <Codicon name="chevron-right" />
                    </button>
                    <button
                      aria-label={t.t('features.discovery.tray.dismiss')}
                      className="tray-card-clear"
                      onClick={() =>
                        notice.id === usage.notice?.id ? usage.notice.clear() : tray.clear(notice.id)
                      }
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
            {introduction !== null && (
              <button className="tray-primary" onClick={openIntroduction} type="button">
                {t.t('features.discovery.tray.openIntroduction')}
              </button>
            )}
            {listed.some(notice => isNew(notice.id)) && (
              <button
                className="tray-secondary"
                onClick={() => {
                  tray.see(listed.map(notice => notice.id))
                  setNewOnOpen(new Set())
                }}
                type="button"
              >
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
