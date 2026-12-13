/**
 * The usage-stats offer, as `main`'s portal asks it (Figma 1335:32952, 1365:34379):
 *
 * - `UsageStatsCard`, at the foot of the chat sidebar: two answers, neither focused; Details opens
 *   the short explainer; × moves the question to the notifications tray, unanswered.
 * - `UsageStatsTrayItem`, in the notifications tray once the card was put away: Review opens the
 *   explainer, Clear stops offering it here (Settings still holds the switch).
 * - `UsageStatsDialog`, "Help improve Hermes": Share stats / No thanks / Not now; closing it decides
 *   nothing; an off answer an older build may have saved unseen says why it asks again.
 *
 * Every answer goes through `shared_metrics.set` with `first_run` (the backend counts the finished
 * setup once) and is also the Desktop's `consent` onboarding step. Markup, classes and copy are
 * `main`'s (`usage-stats-card.tsx`, `usage-stats-dialog.tsx`, `tray-items.tsx`).
 */

import { openLink } from '../app/open-link'
import { useId, useRef, useState, type ReactNode } from 'react'

import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '../ui/dialog'
import { PixelIcon } from '../ui/pixel-icon'
import {
  CHOICES,
  DOCS_URL,
  offerPlace,
  useConsent,
  useOfferMark,
  useOnboardingSettled,
  type Choice,
  type ConsentState,
} from './consent'
import { reportOnboarding } from './reports'
import './usage-offer.css'

/** Answer the offer for the window's home agent; true once stored. */
const useAnswer = (state: ConsentState) => {
  const { backends } = useServices()
  return async (choice: Choice): Promise<boolean> => {
    const saved = await state.answer(CHOICES[choice], true)
    if (saved) void reportOnboarding(backends, 'consent', 'completed')
    return saved
  }
}

/** The home agent's offer: its answer, where it shows, and the explainer's open state. */
const useOffer = () => {
  const { backends } = useServices()
  const settled = useOnboardingSettled()
  const state = useConsent(backends.home(), settled)
  const [mark, setMark] = useOfferMark()
  return { state, place: offerPlace(state.consent, mark), setMark, choose: useAnswer(state) }
}

/** Where focus goes when the card leaves from under it: the sidebar's New chat, when focus was inside. */
const landingAfter = (card: HTMLElement | null): HTMLElement | null =>
  card?.contains(document.activeElement)
    ? (card.closest<HTMLElement>('.portal-sidebar')?.querySelector<HTMLElement>('button') ?? null)
    : null

export const UsageStatsDialog = ({
  choose,
  onClose,
  reask,
  saving,
}: {
  readonly choose: (choice: Choice) => Promise<boolean>
  readonly onClose: () => void
  /** An earlier build could save "No thanks" unseen: say why it asks again. */
  readonly reask: boolean
  readonly saving: boolean
}) => {
  const services = useServices()
  const { t } = services
  return (
    <Dialog onOpenChange={open => !open && onClose()} open>
      <DialogContent
        className="max-w-md"
        closeLabel={t.t('common.close')}
        onOpenAutoFocus={event => {
          // Neither answer is focused for the person: the dialog itself takes focus.
          event.preventDefault()
          if (event.target instanceof HTMLElement) event.target.focus()
        }}
      >
        <DialogHeader>
          <DialogTitle>{t.t('features.usageStats.dialog.title')}</DialogTitle>
        </DialogHeader>
        <div className="grid gap-3 text-ds-body text-ds-text-2">
          {reask && <p>{t.t('sharedMetrics.stripReaskBody')}</p>}
          <p>{t.t('features.usageStats.dialog.intro')}</p>
          <p>{t.t('features.usageStats.dialog.sending')}</p>
          <p>
            <Button asChild size="inline" variant="link">
              <a
                href={DOCS_URL}
                onClick={event => {
                  event.preventDefault()
                  openLink(services, DOCS_URL)
                }}
                rel="noreferrer"
                target="_blank"
              >
                {t.t('features.usageStats.dialog.seeShared')}
              </a>
            </Button>
          </p>
        </div>
        <DialogFooter>
          <Button
            disabled={saving}
            onClick={() => void choose('share').then(done => done && onClose())}
            type="button"
            variant="secondary"
          >
            {t.t('features.usageStats.dialog.share')}
          </Button>
          <Button
            disabled={saving}
            onClick={() => void choose('off').then(done => done && onClose())}
            type="button"
            variant="secondary"
          >
            {t.t('features.usageStats.card.decline')}
          </Button>
          <Button onClick={onClose} type="button" variant="ghost">
            {t.t('features.usageStats.dialog.notNow')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/**
 * The offer at the foot of the chat sidebar, shown wherever the sidebar is and nowhere else; the
 * shell renders it under the list.
 */
export const UsageStatsCard = () => {
  const { t } = useServices()
  const { state, place, setMark, choose } = useOffer()
  const [details, setDetails] = useState(false)
  const titleId = useId()
  const card = useRef<HTMLElement>(null)
  if (place !== 'card') return null
  const answer = async (choice: Choice): Promise<boolean> => {
    const landing = landingAfter(card.current)
    const saved = await choose(choice)
    if (saved) landing?.focus()
    return saved
  }
  const putAway = () => {
    const landing = landingAfter(card.current)
    setMark('deferred')
    landing?.focus()
  }
  const later = t.t('features.usageStats.card.later')
  return (
    <section
      aria-labelledby={titleId}
      className="portal-usage-offer"
      data-slot="usage-stats-offer"
      ref={card}
    >
      <h2 className="portal-usage-offer-title" id={titleId}>
        {t.t('features.usageStats.card.title')}
      </h2>
      <p className="portal-usage-offer-body">
        {t.t('features.usageStats.card.body')}{' '}
        <button className="portal-usage-offer-link" onClick={() => setDetails(true)} type="button">
          {t.t('features.usageStats.card.details')}
        </button>
      </p>
      <div className="portal-usage-offer-actions">
        <button
          className="portal-usage-offer-action"
          data-tone="primary"
          disabled={state.saving}
          onClick={() => void answer('share')}
          type="button"
        >
          {t.t('features.usageStats.card.share')}
        </button>
        <button
          className="portal-usage-offer-action"
          disabled={state.saving}
          onClick={() => void answer('off')}
          type="button"
        >
          {t.t('features.usageStats.card.decline')}
        </button>
      </div>
      <Button
        aria-label={later}
        className="portal-usage-offer-close"
        onClick={putAway}
        size="icon-xs"
        title={later}
        variant="ghost"
      >
        <PixelIcon className="size-4" height={24} name="close" width={24} />
      </Button>
      {details && (
        <UsageStatsDialog
          choose={answer}
          onClose={() => setDetails(false)}
          reask={state.consent?.reask === true}
          saving={state.saving}
        />
      )}
    </section>
  )
}

/** A notice the notifications tray lists: the offer, once the card's × moved it there. */
export interface UsageStatsNotice {
  readonly id: 'usage-stats'
  readonly glyph: string
  readonly title: string
  readonly description: string
  readonly action: string
  /** Review: the explainer, which can answer. */
  open(): void
  /** Clear: not offered here again (Settings keeps the switch). */
  clear(): void
}

/** The offer as a tray notice (null when it is not the tray's), and its explainer to render. */
export const useUsageStatsNotice = (): {
  readonly notice: UsageStatsNotice | null
  readonly dialog: ReactNode
} => {
  const { t } = useServices()
  const { state, place, setMark, choose } = useOffer()
  const [details, setDetails] = useState(false)
  const dialog = details && (
    <UsageStatsDialog
      choose={choose}
      onClose={() => setDetails(false)}
      reask={state.consent?.reask === true}
      saving={state.saving}
    />
  )
  if (place !== 'tray') return { notice: null, dialog }
  return {
    notice: {
      id: 'usage-stats',
      glyph: 'graph',
      title: t.t('features.usageStats.tray.title'),
      description: t.t('features.usageStats.tray.description'),
      action: t.t('features.usageStats.tray.action'),
      open: () => setDetails(true),
      clear: () => setMark('cleared'),
    },
    dialog,
  }
}
