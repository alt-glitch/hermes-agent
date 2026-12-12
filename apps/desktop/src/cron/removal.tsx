/** The server durably holds the record. This page owns only the Undo banner and its timer. */
import { newRequestId, type CronJob } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import { jobTitle } from './model'
import type { CronPage } from './store'

interface Hold {
  readonly page: CronPage
  readonly job: CronJob
  readonly token: string
  readonly revision: string
  readonly expires: number
}

export const useRemoval = () => {
  const { t, toasts } = useServices()
  const [pending, setPending] = useState<Hold | null>(null)
  const settling = useRef(false)
  const [busy, setBusy] = useState(false)

  const settle = async (held: Hold, action: 'undo' | 'commit') => {
    if (settling.current) return
    settling.current = true
    setBusy(true)
    try {
      const { page } = held
      const { id } = held.job
      const result = await (
        await page.client()
      ).call('cron.removal', {
        id,
        action,
        revision: held.revision,
        token: held.token,
      })
      if (action === 'undo' && result.status !== 'restored')
        toasts.show({
          kind: 'error',
          message: t.t('features.routines.deleted', { name: jobTitle(held.job) }),
        })
      setPending(current => (current === held ? null : current))
      await page.reload()
    } catch (error) {
      toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
      // An interrupted Undo is safe to resend until the hold expires.
      if (action === 'commit' || Date.now() >= held.expires)
        setPending(current => (current === held ? null : current))
    } finally {
      settling.current = false
      setBusy(false)
    }
  }

  useEffect(() => {
    if (!pending || busy) return
    const timer = setTimeout(() => void settle(pending, 'commit'), Math.max(0, pending.expires - Date.now()))
    return () => clearTimeout(timer)
  }, [pending, busy])

  const hold = async (page: CronPage, job: CronJob, revision: string) => {
    if (pending) await settle(pending, 'commit')
    const token = newRequestId()
    const result = await (
      await page.client()
    ).call('cron.removal', {
      id: job.id,
      action: 'hold',
      token,
      revision,
    })
    if (result.status === 'held') {
      setPending({ page, job, token, revision, expires: Date.now() + result.remaining_ms })
    }
    await page.reload()
  }
  const banner = pending && (
    <div className="routines-deleted" role="status">
      <span>{t.t('features.routines.deleted', { name: jobTitle(pending.job) })}</span>
      <button disabled={busy} onClick={() => void settle(pending, 'undo')} type="button">
        {t.t('features.routines.actions.undo')}
      </button>
      <button
        disabled={busy}
        aria-label={t.t('common.close')}
        onClick={() => void settle(pending, 'commit')}
        type="button"
      >
        <Codicon name="close" />
      </button>
    </div>
  )
  return { banner, hold }
}
