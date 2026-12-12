/** The current machine supplies a lightweight snapshot per agent. Attach to a
 * peer's own server only for a deliberate action, editor or history request. */
import { useEffect, useMemo, useRef, useState } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { combine, derive, NONE } from '../core/store'
import type { PageOutcome } from '../overlay/panel'
import { profileLabel } from '../profiles/label'
import { createCronPage, type CronPage } from './store'

/** The current agent owns its jobs. The home gateway supplies the roster and all passive reads. */
export const offlineReaders = (
  roster: { profile: string; online: boolean; failed: boolean },
  active: { profile: string; online: boolean },
  failed: readonly string[],
) => {
  const readers = new Set<string>()
  if (!roster.online && (roster.failed || failed.some(name => name !== active.profile)))
    readers.add(roster.profile)
  if (!active.online && failed.includes(active.profile)) readers.add(active.profile)
  return [...readers]
}

export const useRoutineSources = (page: CronPage) => {
  const { backends, profiles, t } = useServices()
  const agents = useStore(profiles.state)
  const list = agents.value?.profiles ?? NONE
  const owners = useMemo(() => {
    const current = list.find(item => item.name === page.profile)
    const result = [{ page, label: profileLabel(current ?? { name: page.profile, display_name: null }) }]
    for (const profile of list) {
      const name = profile.name
      if (name === page.profile) continue
      result.push({
        label: profileLabel(profile),
        page: createCronPage({
          profile: name,
          t,
          overview: async () => (await backends.client()).call('cron.profile', { name }),
          client: () => backends.client(name),
        }),
      })
    }
    return result
  }, [backends, list, page, t])

  const store = useMemo(
    () => combine(owners.map(owner => derive(owner.page.listing, state => ({ ...owner, state })))),
    [owners],
  )
  const snapshots = useStore(store)
  const [outcome, setOutcome] = useState<PageOutcome | null>(null)
  useEffect(() => {
    const stops: Array<() => void> = []
    for (const owner of owners) {
      if (owner.page !== page) stops.push(owner.page.watch())
      stops.push(
        owner.page.outcome.subscribe(() => {
          const result = owner.page.outcome.get()
          if (!result || owners.length === 1) setOutcome(result)
          else setOutcome({ ...result, detail: [owner.label, result.detail].filter(Boolean).join(' · ') })
        }),
      )
    }
    return () => stops.forEach(stop => stop())
  }, [owners, page])

  const failed = snapshots.filter(item => item.state.status === 'failed')
  const disconnected = offlineReaders(
    { profile: backends.home(), online: useStore(backends.connected), failed: agents.status === 'failed' },
    { profile: page.profile, online: useStore(backends.attached(page.profile)) },
    failed.map(item => item.page.profile),
  )
  const attempt = useRef<AbortController | null>(null)
  const [retrying, setRetrying] = useState(false)
  useEffect(() => () => attempt.current?.abort(), [page, backends])
  const retry = async () => {
    if (attempt.current) return
    const controller = new AbortController()
    attempt.current = controller
    setRetrying(true)
    try {
      await Promise.allSettled(disconnected.map(name => backends.reconnect(name)))
      if (controller.signal.aborted) return
      const reads = failed.map(item => item.page.reload())
      if (agents.status === 'failed') reads.push(profiles.load(backends.home()))
      await Promise.all(reads)
    } finally {
      attempt.current = null
      setRetrying(false)
    }
  }
  return {
    owners,
    snapshots,
    outcome,
    retry,
    retrying,
    reconnect: disconnected.length > 0,
    failed: failed.length > 0 || agents.status === 'failed',
    failureLabels: failed.map(item => item.label).join(', '),
    loading: snapshots.some(item => !item.state.value && item.state.status !== 'failed'),
  }
}
