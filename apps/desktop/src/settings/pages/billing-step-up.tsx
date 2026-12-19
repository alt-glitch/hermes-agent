/**
 * Allowing Remote Spending (`billing:manage`) on this machine: a Nous sign-in that asks for the scope
 * (`providers.login` with `step_up`), polled until it ends; the browser opens once, when its page is known
 * (main's `settings/billing/use-step-up.ts`). A Portal that narrows the grant reads as not approved.
 *
 * `StepUpAction` is main's StepUpInlineAction: the "Verify to continue" next step of an
 * `insufficient_scope` refusal. The person tries the refused change again themselves once it is approved
 * (main never replays a billing write on its own).
 */
import type { LoginProgress, WireClient } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { Button } from '../blocks'

export type Approval =
  | { readonly phase: 'waiting'; readonly attempt: string | null }
  | {
      readonly phase: 'browser'
      readonly attempt: string
      readonly url: string
      readonly code: string | null
    }

/** `message` null: abandoned (nothing to say); "" approved without the scope; else the sign-in's failure. */
export type Ended = { readonly granted: true } | { readonly granted: false; readonly message: string | null }

const POLL_MS = 1000

export const approveRemoteSpending = async ({
  client,
  open,
  show,
  live,
}: {
  readonly client: WireClient
  readonly open: (url: string) => void
  readonly show: (approval: Approval) => void
  /** False once the person moved on: the attempt is cancelled and nothing more is shown. */
  readonly live: () => boolean
}): Promise<Ended> => {
  let opened = false
  const follow = async (progress: LoginProgress): Promise<Ended> => {
    if (!live()) {
      await client.call('providers.cancel', { attempt: progress.attempt }).catch(() => undefined)
      return { granted: false, message: null }
    }
    const { step } = progress
    if (step.kind === 'done')
      return step.remote_spending ? { granted: true } : { granted: false, message: '' }
    if (step.kind === 'failure') return { granted: false, message: step.message }
    if (step.kind === 'browser') {
      show({ phase: 'browser', attempt: progress.attempt, url: step.url, code: step.code })
      if (!opened) {
        opened = true
        open(step.url)
      }
    } else show({ phase: 'waiting', attempt: progress.attempt })
    await new Promise(resolve => setTimeout(resolve, POLL_MS))
    return follow(await client.call('providers.poll', { attempt: progress.attempt }))
  }
  return follow(await client.call('providers.login', { id: 'nous', step_up: true }))
}

type Outcome = { readonly granted: true } | { readonly granted: false; readonly message: string }

export const StepUpAction = ({ hold }: { readonly hold?: ((held: boolean) => void) | undefined }) => {
  const { t, backends, bridge } = useServices()
  const [approval, setApproval] = useState<Approval | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const run = useRef(0)
  useEffect(
    () => () => {
      run.current += 1
    },
    [],
  )
  const open = (url: string) => void bridge.invoke('shell.openExternal', { url }).catch(() => undefined)
  const start = async () => {
    run.current += 1
    const id = run.current
    const live = () => id === run.current
    setOutcome(null)
    setApproval({ phase: 'waiting', attempt: null })
    hold?.(true)
    const ended = await backends
      .client(backends.home())
      .then(client => approveRemoteSpending({ client, open, show: setApproval, live }))
      .catch((error: unknown): Ended => ({
        granted: false,
        message: error instanceof Error ? error.message : String(error),
      }))
      .finally(() => hold?.(false))
    if (!live()) return
    setApproval(null)
    if (ended.granted) setOutcome({ granted: true })
    else if (ended.message !== null)
      setOutcome({ granted: false, message: ended.message || t.t('settings.billing.stepUp.deniedBody') })
  }
  if (approval?.phase === 'browser')
    return (
      <span className="s-billing-line" data-step-up="browser">
        {approval.code && <code>{approval.code}</code>}
        <Button size="sm" onClick={() => open(approval.url)}>
          {t.t('settings.billing.stepUp.openVerification')}
        </Button>
      </span>
    )
  if (approval) return <span data-step-up="waiting">{t.t('settings.billing.stepUp.waiting')}</span>
  if (outcome)
    return (
      <span className="s-billing-line" data-step-up={outcome.granted ? 'granted' : 'denied'}>
        <span>
          <strong>
            {t.t(
              outcome.granted
                ? 'settings.billing.stepUp.successTitle'
                : 'settings.billing.stepUp.deniedTitle',
            )}
            :
          </strong>{' '}
          {outcome.granted ? t.t('settings.billing.stepUp.successBody') : outcome.message}
        </span>
        <Button size="sm" tone="ghost" onClick={() => setOutcome(null)}>
          {t.t('settings.billing.stepUp.dismiss')}
        </Button>
      </span>
    )
  return (
    <Button size="sm" onClick={() => void start()}>
      {t.t('settings.billing.stepUp.verify')}
    </Button>
  )
}
