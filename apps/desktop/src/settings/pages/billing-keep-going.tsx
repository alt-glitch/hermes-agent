/**
 * Plans with usage windows: "Keep going on credits", the same account setting as the Portal's switch (main's
 * `settings/billing/keep-going-on-credits-row.tsx`). Optimistic like the Portal switch.
 *
 * Changing it needs Remote Spending (`billing:manage`) on this machine. Without it, the click starts the approval
 * itself: a Nous sign-in asking for the scope (`providers.login` step_up), the browser opens once, the switch holds
 * the requested position, one line under it says what to do, and the change applies on its own once approved. A
 * Portal that narrows the grant reads as not approved; an approval the Portal still refuses offers a plain retry.
 * Each click is a new attempt: one that resolves late never moves the switch back under a newer one.
 */
import type { BillingRefusal, LoginProgress } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { Button } from '../blocks'
import { Toggle } from '../controls'
import { SettingRow } from '../row'
import { RefusalLine } from './billing-refusal'

type Approval =
  | { readonly phase: 'waiting'; readonly attempt: string | null }
  | {
      readonly phase: 'browser'
      readonly attempt: string
      readonly url: string
      readonly code: string | null
    }

type Ended = { readonly granted: true } | { readonly granted: false; readonly message: string | null }

const POLL_MS = 1000

export const KeepGoingRow = ({
  enabled,
  reload,
  hold,
}: {
  readonly enabled: boolean
  readonly reload: () => void
  /** Pauses the page's background reads while an approval swaps the login. */
  readonly hold: (held: boolean) => void
}) => {
  const { t, backends, bridge } = useServices()
  const copy = (
    key: 'title' | 'description' | 'approveInBrowser' | 'openAgain' | 'cancel' | 'approvedRetry' | 'tryAgain',
  ) => t.t(`settings.billing.keepGoingOnCredits.${key}`)
  const [optimistic, setOptimistic] = useState<boolean | null>(null)
  const [refusal, setRefusal] = useState<BillingRefusal | null>(null)
  const [approval, setApproval] = useState<Approval | null>(null)
  const [retryValue, setRetryValue] = useState<boolean | null>(null)
  const [denied, setDenied] = useState<string | null>(null)
  const run = useRef(0)
  const live = useRef(true)
  useEffect(
    () => () => {
      live.current = false
      run.current += 1
    },
    [],
  )
  const current = (id: number) => live.current && id === run.current

  const settle = (id: number) => {
    if (!current(id)) return
    setOptimistic(null)
    reload()
  }

  /** The Remote Spending sign-in, polled until it ends; the browser opens once, when its page is known. */
  const approve = async (id: number): Promise<Ended> => {
    const client = await backends.client(backends.home())
    let opened = false
    const follow = async (progress: LoginProgress): Promise<Ended> => {
      if (!current(id)) {
        await client.call('providers.cancel', { attempt: progress.attempt }).catch(() => undefined)
        return { granted: false, message: null }
      }
      const { step } = progress
      if (step.kind === 'done')
        return step.remote_spending ? { granted: true } : { granted: false, message: '' }
      if (step.kind === 'failure') return { granted: false, message: step.message }
      if (step.kind === 'browser') {
        setApproval({ phase: 'browser', attempt: progress.attempt, url: step.url, code: step.code })
        if (!opened) {
          opened = true
          void bridge.invoke('shell.openExternal', { url: step.url })
        }
      } else setApproval({ phase: 'waiting', attempt: progress.attempt })
      await new Promise(resolve => setTimeout(resolve, POLL_MS))
      return follow(await client.call('providers.poll', { attempt: progress.attempt }))
    }
    return follow(await client.call('providers.login', { id: 'nous', step_up: true }))
  }

  const apply = async (next: boolean, id: number, afterApproval = false): Promise<void> => {
    const client = await backends.client(backends.home())
    const { refusal: refused } = await client.call('billing.keep_going_on_credits', { enabled: next })
    if (!current(id)) return
    if (refused === null) {
      setRetryValue(null)
      return settle(id)
    }
    if (refused.error === 'insufficient_scope' && afterApproval) {
      // Never the generic copy here: the person just approved. Offer a plain retry.
      setRetryValue(next)
      return settle(id)
    }
    if (refused.error === 'insufficient_scope') {
      setApproval({ phase: 'waiting', attempt: null })
      hold(true)
      const ended = await approve(id)
        .catch((error: unknown): Ended => ({
          granted: false,
          message: error instanceof Error ? error.message : String(error),
        }))
        .finally(() => hold(false))
      if (!current(id)) return
      setApproval(null)
      if (ended.granted) return apply(next, id, true)
      // Denied, failed or narrowed: the switch goes back; the reason stays below it.
      if (ended.message !== null) setDenied(ended.message || t.t('settings.billing.stepUp.deniedBody'))
      return settle(id)
    }
    setRefusal(refused)
    return settle(id)
  }

  const start = (next: boolean, afterApproval = false) => {
    run.current += 1
    const id = run.current
    setOptimistic(next)
    setRefusal(null)
    setRetryValue(null)
    setDenied(null)
    void apply(next, id, afterApproval).catch((error: unknown) => {
      if (!current(id)) return
      setRefusal({
        kind: 'refused',
        error: 'network_error',
        message: error instanceof Error ? error.message : String(error),
        portal_url: '',
        retry_after: null,
        actor: '',
        code: '',
        recovery: '',
      })
      settle(id)
    })
  }

  const cancel = () => {
    const attempt = approval?.attempt
    run.current += 1
    setApproval(null)
    if (attempt)
      void backends
        .client(backends.home())
        .then(client => client.call('providers.cancel', { attempt }))
        .catch(() => undefined)
    setOptimistic(null)
    reload()
  }

  const below =
    approval !== null ? (
      <span className="s-billing-line" data-step-up={approval.phase}>
        <span>{copy('approveInBrowser')}</span>
        {approval.phase === 'browser' && approval.code && <code>{approval.code}</code>}
        {approval.phase === 'browser' && (
          <Button size="sm" onClick={() => void bridge.invoke('shell.openExternal', { url: approval.url })}>
            {copy('openAgain')}
          </Button>
        )}
        <Button size="sm" tone="ghost" onClick={cancel}>
          {copy('cancel')}
        </Button>
      </span>
    ) : retryValue !== null ? (
      <span className="s-billing-line">
        <span>{copy('approvedRetry')}</span>
        <Button size="sm" onClick={() => start(retryValue, true)}>
          {copy('tryAgain')}
        </Button>
      </span>
    ) : denied !== null ? (
      <span className="s-billing-line" role="alert">
        <span>
          <strong>{t.t('settings.billing.stepUp.deniedTitle')}:</strong> {denied}
        </span>
        <Button size="sm" tone="ghost" onClick={() => setDenied(null)}>
          {t.t('settings.billing.stepUp.dismiss')}
        </Button>
      </span>
    ) : refusal !== null ? (
      <RefusalLine refusal={refusal} />
    ) : null
  return (
    <SettingRow
      control={
        <Toggle
          checked={optimistic ?? enabled}
          disabled={optimistic !== null}
          label={copy('title')}
          onChange={next => start(next)}
        />
      }
      description={copy('description')}
      kind="switch"
      label={copy('title')}
      status={below}
    />
  )
}
