/**
 * The usage-stats question in the app: the profile's answer as its backend reads it from
 * `config.yaml` (`shared_metrics.status`), the one way to answer it (`shared_metrics.set`, which
 * writes both opt-ins exactly as `hermes setup` does), and where the offer shows.
 *
 * The backend's `decided` is the only latch: nothing about the answer is kept in the renderer, so
 * an answer given in the terminal and one given here are the same answer (`main`'s
 * `store/shared-metrics.ts`). Where an unanswered offer shows is the machine's guidance ledger
 * (`main`'s `hermes.desktop.guidance.v1`, topic `usageStatsOffer`): no mark is the sidebar card,
 * `deferred` (the card's ×) is the notifications tray, `cleared` (the tray's Clear) is nowhere;
 * Settings keeps the switch either way.
 */

import type { SharedMetricsConsent } from '@hermes/wire'
import { isJsonObject, parseJson } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { needsRouteCheck, SKIPPED_KEY } from '../onboarding/flow'

export const DOCS_URL = 'https://hermes-agent.nousresearch.com/docs/developer-guide/relay-shared-metrics'
export const LEDGER_KEY = 'hermes.desktop.guidance.v1'

/** The offer's two answers, each the two opt-ins `hermes setup` writes. */
export type Choice = 'share' | 'off'
export const CHOICES: Readonly<Record<Choice, { readonly enabled: boolean; readonly send: boolean }>> = {
  share: { enabled: true, send: true },
  off: { enabled: false, send: false },
}

export type OfferMark = 'deferred' | 'cleared'
export type OfferPlace = 'card' | 'tray' | null

/** The offer's mark in the guidance ledger (other topics' marks are kept as they are). */
export const offerMark = (prefs: Readonly<Record<string, string>>): OfferMark | null => {
  const ledger = parseJson(prefs[LEDGER_KEY] ?? '')
  const mark = isJsonObject(ledger) ? ledger['usageStatsOffer'] : undefined
  return mark === 'deferred' || mark === 'cleared' ? mark : null
}

/** The ledger with the offer's mark set, every other topic untouched. */
export const withMark = (raw: string | undefined, mark: OfferMark): string => {
  const ledger = parseJson(raw ?? '')
  return JSON.stringify({ ...(isJsonObject(ledger) ? ledger : {}), usageStatsOffer: mark })
}

/** Where an unanswered offer shows; null when there is nothing to ask (or the backend could not say). */
export const offerPlace = (consent: SharedMetricsConsent | null, mark: OfferMark | null): OfferPlace => {
  if (consent?.decided !== false) return null
  return mark === null ? 'card' : mark === 'deferred' ? 'tray' : null
}

/**
 * The question belongs to the moment after setup: never while the first-run provider setup is on
 * screen (`main` 90c5e8c7ab). Settled once the home catalog has a usable route, or the person chose
 * to set one up later.
 */
export const useOnboardingSettled = (): boolean => {
  const { models, kv } = useServices()
  const catalog = useStore(models.state, state => state.value)
  return catalog !== null && (kv.get(SKIPPED_KEY) === '1' || !needsRouteCheck(catalog))
}

export interface ConsentState {
  /** The answer as the backend read it; null while unread, or when the backend could not say. */
  readonly consent: SharedMetricsConsent | null
  readonly loaded: boolean
  readonly saving: boolean
  /** Save an answer; resolves true once the backend stored it. `firstRun`: the offer's answer. */
  answer(flags: { readonly enabled: boolean; readonly send: boolean }, firstRun: boolean): Promise<boolean>
}

/** One profile's answer, read when `ready` (and again when the profile changes). */
export const useConsent = (profile: string, ready: boolean): ConsentState => {
  const { backends, toasts, t } = useServices()
  const [consent, setConsent] = useState<SharedMetricsConsent | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    setConsent(null)
    setLoaded(false)
    if (!ready) return
    let live = true
    void backends
      .client(profile)
      .then(client => client.call('shared_metrics.status', {}))
      .then(
        next => live && (setConsent(next), setLoaded(true)),
        // An older backend without the method, or a flap: the question is not asked.
        () => live && setLoaded(true),
      )
    return () => {
      live = false
    }
  }, [backends, profile, ready])
  const answer = async (flags: { readonly enabled: boolean; readonly send: boolean }, firstRun: boolean) => {
    setSaving(true)
    try {
      const client = await backends.client(profile)
      setConsent(await client.call('shared_metrics.set', { ...flags, first_run: firstRun }))
      return true
    } catch {
      toasts.show({ kind: 'error', message: t.t('sharedMetrics.saveFailed') })
      return false
    } finally {
      setSaving(false)
    }
  }
  return { consent, loaded, saving, answer }
}

/** The offer's mark, and a way to set it, through the machine's preferences. */
export const useOfferMark = (): readonly [OfferMark | null, (mark: OfferMark) => void] => {
  const { prefs, writePrefs } = useServices()
  const values = useStore(prefs)
  const mark = offerMark(values)
  const set = (next: OfferMark) => {
    const before = prefs.get()[LEDGER_KEY] ?? null
    void writePrefs({ [LEDGER_KEY]: withMark(before ?? undefined, next) }, { [LEDGER_KEY]: before }).catch(
      () => undefined,
    )
  }
  return [mark, set] as const
}
