/**
 * What a newcomer's empty chat says above its composer (main app/discovery/starter-ideas.tsx
 * LandingGreeting, check-in.tsx): "Welcome to Hermes Agent" before a first task, "Welcome back." after
 * one, "Good to see you again." after a month away, and "How's Hermes going so far?" in its place
 * while the check-in is due. Nothing for anyone who is not a newcomer. Rules: landing.ts.
 */

import { useServices } from '../app/services'
import { useChatTab } from '../app/chat-profile'
import { draftLength, insertText } from '../composer/draft'
import { useStore } from '../core/react'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import { useLoadedChats } from './chats'
import { LEDGER_KEY } from './guidance'
import { checkInDue, landingMoment, withCheckIn, type CheckInMark } from './landing'
import './splash.css'

/** Write the check-in's mark (an answer or Dismiss) and end this window's reopening. */
const useCheckInMark = (): ((mark: CheckInMark) => void) => {
  const { prefs, writePrefs, checkInReopened } = useServices()
  return mark => {
    checkInReopened.set(false)
    const before = prefs.get()[LEDGER_KEY] ?? null
    const next = withCheckIn(before ?? undefined, mark)
    if (next !== null)
      void writePrefs({ [LEDGER_KEY]: next }, { [LEDGER_KEY]: before }).catch(() => undefined)
  }
}

/** "How's Hermes going so far?": two tasks to try (they wait in this chat's composer), the tour again,
 *  an answer, or Dismiss (the tray offers it again). */
const CheckIn = () => {
  const { t, splash } = useServices()
  const tab = useChatTab()
  const mark = useCheckInMark()
  const copy = 'features.firstTime.checkIn'
  const offer = (text: string) => {
    const { draft } = tab.buffer.state.get()
    tab.buffer.edit(insertText(draft, draftLength(draft), text))
    requestAnimationFrame(() => document.querySelector<HTMLElement>('[data-composer-input]')?.focus())
  }
  const rows = [
    {
      id: 'try_video',
      glyph: 'file',
      title: t.t(`${copy}.video`),
      line: t.t(`${copy}.videoLine`),
      action: t.t(`${copy}.try`),
      run: () => offer(t.t(`${copy}.video`)),
    },
    {
      id: 'try_weekly',
      glyph: 'zap',
      title: t.t(`${copy}.weekly`),
      line: t.t(`${copy}.weeklyLine`),
      action: t.t(`${copy}.try`),
      run: () => offer(t.t(`${copy}.weekly`)),
    },
    {
      id: 'open_tour',
      glyph: 'redo',
      title: t.t(`${copy}.tour`),
      line: t.t(`${copy}.tourLine`),
      action: t.t(`${copy}.open`),
      run: () => splash.set({ kind: 'first-time', reason: 'reopened' }),
    },
  ]
  return (
    <section aria-label={t.t(`${copy}.title`)} className="discovery-check-in" data-slot="check-in">
      <p className="discovery-welcome-eyebrow">{t.t(`${copy}.eyebrow`)}</p>
      <div className="discovery-landing-heading">
        <h1 className="discovery-welcome-title">{t.t(`${copy}.title`)}</h1>
        <p className="discovery-landing-subtitle">{t.t(`${copy}.subtitle`)}</p>
      </div>
      <ul aria-label={t.t(`${copy}.listLabel`)} className="discovery-welcome-card discovery-check-in-rows">
        {rows.map(row => (
          <li key={row.id}>
            <button className="discovery-check-in-row" onClick={row.run} type="button">
              <Codicon aria-hidden className="discovery-welcome-glyph" name={row.glyph} />
              <span className="discovery-welcome-place-text">
                <span className="discovery-welcome-place-name">{row.title}</span>
                <span className="discovery-welcome-place-line">{row.line}</span>
              </span>
              <span aria-hidden className="discovery-check-in-action">
                {row.action}
                <Codicon className="discovery-check-in-chevron" name="chevron-right" />
              </span>
            </button>
          </li>
        ))}
      </ul>
      <div className="discovery-check-in-answers">
        <Button className="discovery-landing-action" onClick={() => mark('answered')}>
          {t.t(`${copy}.goingWell`)}
        </Button>
        <Button className="discovery-landing-action" onClick={() => mark('answered')} variant="secondary">
          {t.t(`${copy}.couldBeBetter`)}
        </Button>
      </div>
      <Button
        className="discovery-ideas-toggle"
        onClick={() => mark('dismissed')}
        size="inline"
        variant="text"
      >
        {t.t(`${copy}.dismiss`)}
        <Codicon aria-hidden name="close" />
      </Button>
    </section>
  )
}

export const LandingGreeting = () => {
  const { t, prefs, clock, checkInReopened } = useServices()
  const raw = useStore(prefs, values => values[LEDGER_KEY])
  const reopened = useStore(checkInReopened)
  const chats = useLoadedChats()
  // The person's own chats: a routine's runs are not them.
  const times = chats.rows.filter(row => row.source !== 'cron').map(row => row.last_active_at * 1000)
  const moment = landingMoment(raw, times.length > 0 ? Math.max(...times) : null, clock())
  if (moment === null) return null
  if (checkInDue(raw, reopened) && moment !== 'first')
    return (
      <div className="discovery-landing-greeting">
        <CheckIn />
      </div>
    )
  const copy = 'features.firstTime.landing'
  const heading = {
    first: { title: t.t(`${copy}.title`), line: t.t(`${copy}.subtitleRetired`) },
    back: { title: t.t(`${copy}.back`), line: t.t(`${copy}.subtitleRetired`) },
    away: { title: t.t(`${copy}.awayTitle`), line: t.t(`${copy}.awayLine`) },
  }[moment]
  return (
    <div className="discovery-landing-greeting" data-moment={moment}>
      <div className="discovery-landing-heading">
        <h1 className="discovery-welcome-title">{heading.title}</h1>
        <p className="discovery-landing-subtitle">{heading.line}</p>
      </div>
    </div>
  )
}
