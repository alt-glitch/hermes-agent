/**
 * A newcomer's landing (main store/starter-ideas.ts, store/check-in.ts, store/guidance-ledger.ts): what
 * an empty chat says above the composer, and when it asks how Hermes is going. Everything lives in the
 * guidance ledger beside the splashes' marks.
 *
 * - Newcomer: the first settled look found nothing (`renameSplash: not_applicable`); everyone else's
 *   empty chat is the ordinary one.
 * - A chat in which a task finished: a turn of it ended answered (not failed, not stopped). Counted for
 *   a newcomer only, each chat once, up to {@link FINISHED_TASK_CHATS_KEPT} (`finishedTaskChats`).
 * - The greeting: `first` before any task finished, `back` after one, `away` once their newest chat has
 *   been still for {@link AWAY_AFTER_MS}.
 * - The check-in: due once two chats have had a task finish and it has no mark; it retires on an answer
 *   (`answered`) or on Dismiss (`dismissed`, after which the tray offers it again for this window).
 */

import { ledgerOf } from './guidance'

export const FINISHED_TASK_CHATS_KEPT = 2
export const AWAY_AFTER_MS = 30 * 24 * 60 * 60 * 1000

export type LandingMoment = 'first' | 'back' | 'away'
export type CheckInMark = 'answered' | 'dismissed'

export const isNewcomer = (raw: string | undefined): boolean =>
  ledgerOf(raw)['renameSplash'] === 'not_applicable'

/** The stored chats, as main's sanitize reads them: distinct non-empty ids, at most two. */
const finishedOf = (ledger: Readonly<Record<string, unknown>>): readonly string[] => {
  const chats = ledger['finishedTaskChats']
  if (!Array.isArray(chats)) return []
  const ids = chats.filter((id): id is string => typeof id === 'string' && id.length > 0)
  return [...new Set(ids)].slice(0, FINISHED_TASK_CHATS_KEPT)
}

export const finishedChats = (raw: string | undefined): number => finishedOf(ledgerOf(raw)).length

/** The ledger with `chat` counted, or null when it does not move the count. */
export const withFinishedChat = (raw: string | undefined, chat: string): string | null => {
  const ledger = ledgerOf(raw)
  const chats = finishedOf(ledger)
  if (!isNewcomer(raw) || !chat || chats.includes(chat) || chats.length >= FINISHED_TASK_CHATS_KEPT)
    return null
  return JSON.stringify({ ...ledger, finishedTaskChats: [...chats, chat] })
}

/** What a newcomer's empty chat says; null for anyone else. `lastActivity` is the newest chat's last
 *  activity in milliseconds, null with no chats. */
export const landingMoment = (
  raw: string | undefined,
  lastActivity: number | null,
  now: number,
): LandingMoment | null => {
  if (!isNewcomer(raw)) return null
  if (finishedChats(raw) === 0) return 'first'
  return lastActivity !== null && now - lastActivity >= AWAY_AFTER_MS ? 'away' : 'back'
}

export const checkInMark = (raw: string | undefined): CheckInMark | null => {
  const mark = ledgerOf(raw)['checkIn']
  return mark === 'answered' || mark === 'dismissed' ? mark : null
}

/** Due for a newcomer with two finished-task chats and no mark, or brought back from the tray. */
export const checkInDue = (raw: string | undefined, reopened: boolean): boolean =>
  reopened || (isNewcomer(raw) && finishedChats(raw) >= FINISHED_TASK_CHATS_KEPT && checkInMark(raw) === null)

/** An answer retires it for good; Dismiss puts it in the tray unless it was answered already. */
export const withCheckIn = (raw: string | undefined, mark: CheckInMark): string | null => {
  const ledger = ledgerOf(raw)
  const before = checkInMark(raw)
  if (before === mark || (mark === 'dismissed' && before === 'answered')) return null
  return JSON.stringify({ ...ledger, checkIn: mark })
}
