/**
 * A Portal refusal of a billing change, in main's words (`settings/billing/errors.ts` resolveRefusal and
 * `inline-feedback.tsx` BillingRefusalInline): a title, a sentence, and the one next step it offers (the Portal's
 * own page, allowing Remote Spending, or trying again later).
 */
import type { BillingRefusal } from '@hermes/wire'

import { useServices } from '../../app/services'
import type { MessageArgs } from '../../i18n/format'
import type { Translator } from '../../i18n/load'
import type { MessageKey } from '../../i18n/types'
import { Button } from '../blocks'
import { StepUpAction } from './billing-step-up'

export type RefusalAction = 'portal' | 'step_up' | 'retry' | 'none'

export interface RefusalView {
  readonly title: string
  readonly message: string
  readonly action: RefusalAction
}

const minutes = (refusal: BillingRefusal): number =>
  refusal.retry_after ? Math.max(1, Math.round(refusal.retry_after / 60)) : 0

/** main's resolveRefusal, keyed by the refusal's `error` (main's `kind`). */
export const refusalView = (refusal: BillingRefusal, t: Translator): RefusalView => {
  const view = (title: MessageKey, message: MessageKey, action: RefusalAction, args?: MessageArgs) => ({
    title: t.t(title),
    message: t.t(message, args),
    action,
  })
  const e = 'settings.billing.errors'
  switch (refusal.error) {
    case 'consent_required':
      return view(`${e}.consentRequired.title`, `${e}.consentRequired.message`, 'portal')
    case 'insufficient_scope':
      return view(`${e}.insufficientScope.title`, `${e}.insufficientScope.message`, 'step_up')
    case 'remote_spending_revoked':
      return {
        title: t.t(`${e}.remoteSpendingRevoked.title`),
        message: t.t(`${e}.remoteSpendingReconnect`, {
          who: t.t(
            refusal.actor === 'admin'
              ? `${e}.remoteSpendingRevoked.messageByAdmin`
              : `${e}.remoteSpendingRevoked.messageBySelf`,
          ),
        }),
        action: 'portal',
      }
    case 'session_revoked':
      return view(`${e}.sessionRevoked.title`, `${e}.sessionRevoked.message`, 'portal')
    case 'cli_billing_disabled':
    case 'remote_spending_disabled':
      return view(`${e}.cliBillingDisabled.title`, `${e}.cliBillingDisabled.message`, 'portal')
    case 'role_required':
      return view(`${e}.roleRequired.title`, `${e}.roleRequired.message`, 'portal')
    case 'idempotency_conflict':
      return view(`${e}.idempotencyConflict.title`, `${e}.idempotencyConflict.message`, 'none')
    case 'no_payment_method':
      return view(`${e}.noPaymentMethod.title`, `${e}.noPaymentMethod.message`, 'portal')
    case 'org_access_denied':
      return view(`${e}.orgAccessDenied.title`, `${e}.orgAccessDenied.message`, 'none')
    case 'monthly_cap_exceeded':
      return view(`${e}.monthlyCapExceeded.title`, `${e}.monthlyCapExceeded.messageReached`, 'portal')
    case 'rate_limited':
    case 'temporarily_unavailable':
      return view(`${e}.rateLimited.title`, `${e}.rateLimited.message`, 'retry', { mins: minutes(refusal) })
    case 'stripe_unavailable':
      return view(`${e}.stripeUnavailable.title`, `${e}.stripeUnavailable.message`, 'retry', {
        mins: minutes(refusal),
      })
    case 'upgrade_cap_exceeded':
      return view(`${e}.upgradeCapExceeded.title`, `${e}.upgradeCapExceeded.message`, 'none')
    case 'endpoint_unavailable':
      return { title: t.t(`${e}.endpointUnavailable.title`), message: refusal.message, action: 'retry' }
    case 'network_error':
      return { title: t.t(`${e}.transport.title`), message: refusal.message, action: 'retry' }
    default:
      return { title: t.t(`${e}.default.title`), message: refusal.message, action: 'none' }
  }
}

/** One line under the control that was refused, with its next step: the Portal page the refusal names, or
 *  allowing Remote Spending (`hold` pauses the page's background reads while the login is swapped). */
export const RefusalLine = ({
  refusal,
  hold,
}: {
  readonly refusal: BillingRefusal
  readonly hold?: (held: boolean) => void
}) => {
  const { t, bridge } = useServices()
  const view = refusalView(refusal, t)
  const portal = view.action === 'portal' ? refusal.portal_url : null
  return (
    <span className="s-billing-line" data-refusal={refusal.error} role="alert">
      <span>
        <strong>{view.title}:</strong> {view.message}
      </span>
      {view.action === 'step_up' && <StepUpAction hold={hold} />}
      {portal && (
        <Button size="sm" onClick={() => void bridge.invoke('shell.openExternal', { url: portal })}>
          {t.t('settings.billing.buyCredits.openPortal')}
        </Button>
      )}
    </span>
  )
}
