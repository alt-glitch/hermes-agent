/**
 * Which splash greets a first launch (main `lib/existing-user.ts`, `store/rename-splash.ts`,
 * `store/first-time-splash.ts`, `app/discovery/splash-layer.tsx`): someone who used Hermes before (a
 * chat, a second agent or a routine is prior use) meets "Hermes got a new look", someone new meets
 * "Welcome to Hermes". The verdict waits for the machine to answer; main also waits for its onboarding
 * chat run and setup guide, which this version does not have, and never for the provider setup card
 * (main draws the splash under it). Each splash has its own topic in the guidance ledger
 * (`hermes.desktop.guidance.v1`, main's `renameSplash` / `firstTimeSplash`):
 *
 * - The verdict settles the rename topic first: `fresh` marks it `not_applicable` (a new install never
 *   gets it, even after it gains chats), `existing` opens it.
 * - The first-time splash opens for a `fresh` verdict or a recorded newcomer (`renameSplash:
 *   not_applicable`), so a newcomer who left without closing it still gets it after a first chat;
 *   anyone else has it marked `not_applicable`.
 * - Only a close marks a splash `seen`: a window that quits while one is up shows it again next launch.
 * - The tray offers a splash again once it is `seen`.
 */

import { s } from '@hermes/desktop-ipc'

/** The machine's guidance ledger (main `hermes.desktop.guidance.v1`): one mark per topic. */
export const LEDGER_KEY = 'hermes.desktop.guidance.v1'

/** The chats a finished task is counted in (main `FINISHED_TASK_CHATS_KEPT`). */
export const FINISHED_TASK_CHATS_KEPT = 2

/** Each topic and the marks it takes (main store/guidance-ledger.ts `TOPIC_MARKS`). */
const markOrNone = <const V extends readonly string[]>(...marks: V) =>
  s.withDefault(s.nullable(s.literal(...marks)), null)

/**
 * The ledger as main's `sanitize` reads it: a topic holding anything but one of its marks has no
 * mark, unknown keys are dropped, and the finished-task chats are distinct non-empty ids.
 */
const LEDGER = s.looseObject({
  renameSplash: markOrNone('not_applicable', 'seen'),
  firstTimeSplash: markOrNone('not_applicable', 'seen'),
  starterIdeas: markOrNone('hidden', 'wanted'),
  usageStatsOffer: markOrNone('cleared', 'deferred'),
  checkIn: markOrNone('answered', 'dismissed'),
  developerViewOffer: markOrNone('accepted', 'declined'),
  finishedTaskChats: s.withDefault(s.someOf(s.string({ min: 1 })), []),
})

export type Ledger = s.Infer<typeof LEDGER>
type Topic = Exclude<keyof Ledger, 'finishedTaskChats'>
type MarkOf<T extends Topic> = NonNullable<Ledger[T]>

const EMPTY: Ledger = {
  renameSplash: null,
  firstTimeSplash: null,
  starterIdeas: null,
  usageStatsOffer: null,
  checkIn: null,
  developerViewOffer: null,
  finishedTaskChats: [],
}

/** The stored ledger; anything unreadable is an empty one (a first launch). */
export const readLedger = (raw: string | undefined): Ledger => {
  const parsed = s.parseJsonText(LEDGER, raw ?? '')
  if (!parsed.ok) return EMPTY
  const chats = [...new Set(parsed.value.finishedTaskChats)].slice(0, FINISHED_TASK_CHATS_KEPT)
  return { ...parsed.value, finishedTaskChats: chats }
}

/** The text to store: topics with a mark, and the chats once there are any (main's shape). */
export const ledgerText = (ledger: Ledger): string =>
  JSON.stringify(
    Object.fromEntries(
      Object.entries(ledger).filter(
        ([, value]) => value !== null && !(Array.isArray(value) && value.length === 0),
      ),
    ),
  )

/** Records a topic's mark; `seen` is final (main `markGuidance`). */
export const withGuidanceMark = <T extends Topic>(ledger: Ledger, topic: T, mark: MarkOf<T>): Ledger =>
  ledger[topic] === 'seen' ? ledger : { ...ledger, [topic]: mark }

export interface Evidence {
  readonly chats: number
  /** Every agent the machine lists, the default one included. */
  readonly agents: number
  readonly routines: number
}

export type Verdict = 'existing' | 'fresh'

export const verdictOf = ({ chats, agents, routines }: Evidence): Verdict =>
  chats > 0 || agents > 1 || routines > 0 ? 'existing' : 'fresh'

export type Splash = 'rename' | 'first-time'
type SplashMark = MarkOf<'renameSplash'>
const TOPIC = { rename: 'renameSplash', 'first-time': 'firstTimeSplash' } as const satisfies Record<
  Splash,
  Topic
>

/** The ledger with one splash's mark set, every other topic untouched. */
export const withSplashMark = (raw: string | undefined, splash: Splash, mark: SplashMark): string =>
  ledgerText(withGuidanceMark(readLedger(raw), TOPIC[splash], mark))

/** Both topics decided: no verdict can open anything. */
export const splashesSettled = (raw: string | undefined): boolean => {
  const ledger = readLedger(raw)
  return ledger.renameSplash !== null && ledger.firstTimeSplash !== null
}

/** The tray offers a splash again only once it has been seen. */
export const reopenable = (raw: string | undefined, splash: Splash): boolean =>
  readLedger(raw)[TOPIC[splash]] === 'seen'

/**
 * Settle both splashes on a verdict, rename first (its `fresh` mark records the newcomer the
 * first-time splash reads). Returns the splash to open (at most one) and the ledger to store, null
 * when nothing changed.
 */
export const considerSplashes = (
  raw: string | undefined,
  verdict: Verdict,
): { readonly open: Splash | null; readonly ledger: string | null } => {
  const before = readLedger(raw)
  let ledger = before
  let open: Splash | null = null
  if (ledger.renameSplash === null) {
    if (verdict === 'fresh') ledger = withGuidanceMark(ledger, 'renameSplash', 'not_applicable')
    else open = 'rename'
  }
  if (ledger.firstTimeSplash === null) {
    const newcomer = ledger.renameSplash === 'not_applicable'
    if (verdict === 'fresh' || newcomer) open = 'first-time'
    else ledger = withGuidanceMark(ledger, 'firstTimeSplash', 'not_applicable')
  }
  return { open, ledger: ledger === before ? null : ledgerText(ledger) }
}

/** The splash over the chat area and why it is there: it showed itself, or the tray reopened it. */
export interface ShownSplash {
  readonly kind: Splash
  readonly reason: 'shown' | 'reopened'
}
