/**
 * OS notifications for the chats this window follows (main's `store/native-notifications.ts` and the
 * stream handlers that call it): an approval or a question the agent waits on, a turn that finished
 * or failed. Main shows them, shares one between windows and routes a click or a button back here
 * (`main/notify/notifier.ts`).
 *
 * What main's fixes decided, kept here:
 * - Only what just happened: a prompt the stream opened that the transcript did not hold, a turn the
 *   stream ended. A prompt that a reset (a first follow, a reconnect) brings is already known and stays
 *   quiet (e9bb4c3951). The wire delivers each event once and a reconnect resumes from the cursor, so a
 *   prompt opened while the window was offline is new to it and does notify; main held every
 *   notification for 4 s after a connect because its replays could not be told apart.
 * - Only chats this window follows: one the person opened, started or sent to here. A bot's, a
 *   schedule's or a messaging platform's runs never reach this window and stay quiet (964099c3a1).
 * - Approvals and questions break through while the window is in front when they are for another
 *   chat; finished and failed turns notify only while the person is away (hidden or another app in
 *   front).
 * - Blocking prompts name their chat in the title ("Approval needed — Fix the flaky test"), as the
 *   sidebar names it, else the id's tail (eb7687b995, 1879088d3f); a finished turn of a chat that is
 *   not on screen appends the name to the title.
 * - A finished turn's body is the reply (140 characters), else the generic phrase, never the chat's
 *   title (6086a87cc9).
 * - The app-sounds mute silences them (484de065a8).
 * - An approval carries Approve and Reject; a press answers the prompt through the chat's own backend,
 *   never whichever one is in front (09047ec69c), and only while it is still open.
 */

import type { Bridge } from '@hermes/desktop-ipc'
import type {
  Answer,
  ApprovalPrompt,
  ClarifyPrompt,
  Event,
  PromptId,
  SecretPrompt,
  SessionId,
} from '@hermes/wire'

import type { KeyValue } from '../core/kv'
import type { ReadStore } from '../core/store'
import type { Translator } from '../i18n/load'
import type { Transcript } from '../transcript/types'
import { ALERTS_KEY, LEGACY_ALERTS, MUTED_KEY, readAlerts, type Alerts } from './preferences'

/** Something that happened in a followed chat that may deserve an OS notification. */
export type ChatAlert =
  | { readonly kind: 'approval'; readonly prompt: ApprovalPrompt }
  | { readonly kind: 'input'; readonly prompt: ClarifyPrompt | SecretPrompt }
  | { readonly kind: 'turnDone'; readonly reply: string }
  | { readonly kind: 'turnError'; readonly error: string }

/** The reply text of `turn`: its last stored assistant message that says something. */
const replyOf = (t: Transcript, turn: string): string => {
  let reply = ''
  for (const [id, message] of t.stored) {
    if (message.role !== 'assistant' || t.turnOf.get(id) !== turn) continue
    const text = message.parts.flatMap(part => (part.kind === 'text' ? [part.text] : [])).join('')
    if (text.trim() !== '') reply = text
  }
  return reply
}

/** What `event` did to a followed chat, going from `before` to `after`; null: nothing to tell. */
export const chatAlert = (event: Event, before: Transcript, after: Transcript): ChatAlert | null => {
  if (event.kind === 'prompt.opened') {
    const id = event.prompt.id
    if (before.prompts.some(p => p.id === id)) return null
    const prompt = after.prompts.find(p => p.id === id)
    if (prompt === undefined) return null
    return prompt.kind === 'approval' ? { kind: 'approval', prompt } : { kind: 'input', prompt }
  }
  if (event.kind === 'turn.finished') {
    if (before.ended.has(event.turn) || !after.ended.has(event.turn)) return null
    if (event.outcome === 'interrupted') return null
    if (event.outcome === 'failed') return { kind: 'turnError', error: event.error ?? '' }
    return { kind: 'turnDone', reply: replyOf(after, event.turn) }
  }
  return null
}

/** Where the person is, at the moment an alert is weighed. */
export interface Moment {
  /** This window is hidden or another application is in front. */
  readonly away: boolean
  /** The chat on screen in this window, if any. */
  readonly active: SessionId | null
  readonly alerts: Alerts
  /** The app-sounds mute. */
  readonly muted: boolean
}

export interface ChatNotice {
  readonly kind: ChatAlert['kind']
  readonly title: string
  readonly body: string
  readonly silent: boolean
  readonly actions: readonly { readonly id: ApprovalButton; readonly text: string }[]
}

export type ApprovalButton = 'approve' | 'reject'

const NAME_MAX = 80
const BODY_MAX = 140

/** The chat as the sidebar names it, cut for a title; the id's tail when it has no name yet. */
const label = (session: SessionId, name: string | null): string => {
  const shown = name?.trim() || `#${session.slice(-6)}`
  return shown.length > NAME_MAX ? `${shown.slice(0, NAME_MAX).trimEnd()}…` : shown
}

/** main's `turnDoneNotificationBody`: the reply, else the generic phrase. */
const doneBody = (reply: string, fallback: string): string => {
  const source = reply.trim() || fallback.trim() || 'Message complete.'
  return source.length <= BODY_MAX ? source : source.slice(0, BODY_MAX)
}

/** The notification for `alert` in chat `session` named `name`, or null when it must not show now. */
export const chatNotice = (
  alert: ChatAlert,
  session: SessionId,
  name: string | null,
  moment: Moment,
  t: Translator,
): ChatNotice | null => {
  if (moment.alerts.all === false || moment.alerts[alert.kind] === false) return null
  const elsewhere = session !== moment.active
  const blocking = alert.kind === 'approval' || alert.kind === 'input'
  if (blocking ? !moment.away && !elsewhere : !moment.away) return null
  const named = { session: label(session, name) }
  const base = { kind: alert.kind, silent: moment.muted, actions: [] }
  switch (alert.kind) {
    case 'approval': {
      const { prompt } = alert
      const actions: ChatNotice['actions'][number][] = []
      if (prompt.choices.includes('once'))
        actions.push({ id: 'approve', text: t.t('notifications.native.approveAction') })
      if (prompt.choices.includes('deny'))
        actions.push({ id: 'reject', text: t.t('notifications.native.rejectAction') })
      return {
        ...base,
        title: t.t('notifications.native.approvalTitleNamed', named),
        body: prompt.detail.trim() || prompt.title,
        actions,
      }
    }
    case 'input': {
      const { prompt } = alert
      const body =
        prompt.kind === 'clarify'
          ? prompt.questions.map(q => q.question).join(' · ')
          : prompt.description.trim() || prompt.name
      return {
        ...base,
        title: t.t('notifications.native.inputTitleNamed', named),
        body: body || t.t('notifications.native.inputBody'),
      }
    }
    case 'turnDone':
    case 'turnError': {
      const title = t.t(
        alert.kind === 'turnDone'
          ? 'notifications.native.turnDoneTitle'
          : 'notifications.native.turnErrorTitle',
      )
      return {
        ...base,
        title: elsewhere ? `${title} — ${named.session}` : title,
        body:
          alert.kind === 'turnDone'
            ? doneBody(alert.reply, t.t('notifications.native.turnDoneBody'))
            : alert.error,
      }
    }
  }
}

/** Notifications this window keeps answers for: older ones' clicks and buttons do nothing. */
const KEPT = 100
const PREFIX = 'chat:'

interface Shown {
  readonly owner: string
  readonly session: SessionId
  readonly prompt: PromptId | null
}

export interface ChatAlertsDeps {
  readonly bridge: Pick<Bridge, 'invoke' | 'on' | 'send'>
  readonly translator: ReadStore<Translator>
  readonly prefs: ReadStore<Readonly<Record<string, string>>>
  readonly kv: KeyValue
  readonly active: () => SessionId | null
  readonly away: () => boolean
  /** This window's name for the chat (`chatName`), null when it has none yet. */
  readonly name: (owner: string, session: SessionId) => string | null
  /** Whether the prompt is still open in the chat (a button answers only an open one). */
  readonly open: (owner: string, session: SessionId, prompt: PromptId) => boolean
  readonly respond: (owner: string, session: SessionId, prompt: PromptId, answer: Answer) => Promise<unknown>
  /** Show the chat in this window (main already brought the window to the front). */
  readonly show: (owner: string, session: SessionId) => void
}

export interface ChatAlerts {
  /** A followed chat of `owner` received `event`, going from `before` to `after`. */
  observe(owner: string, session: SessionId, event: Event, before: Transcript, after: Transcript): void
  /** Answer clicks and buttons until the returned function is called. */
  listen(): () => void
}

export const createChatAlerts = (deps: ChatAlertsDeps): ChatAlerts => {
  const shown = new Map<string, Shown>()
  let next = 0
  const warn = (message: string): void =>
    deps.bridge.send('log.write', { level: 'warn', message, source: 'notify/chats' })
  return {
    observe: (owner, session, event, before, after) => {
      const alert = chatAlert(event, before, after)
      if (alert === null) return
      const prefs = deps.prefs.get()
      const moment: Moment = {
        away: deps.away(),
        active: deps.active(),
        alerts: readAlerts(prefs[ALERTS_KEY], deps.kv.get(LEGACY_ALERTS)),
        muted: prefs[MUTED_KEY] === 'true',
      }
      const notice = chatNotice(alert, session, deps.name(owner, session), moment, deps.translator.get())
      if (notice === null) return
      const id = `${PREFIX}${(next += 1)}`
      shown.set(id, { owner, session, prompt: alert.kind === 'approval' ? alert.prompt.id : null })
      for (const old of shown.keys()) {
        if (shown.size <= KEPT) break
        shown.delete(old)
      }
      deps.bridge
        .invoke('notify.show', {
          id,
          kind: notice.kind,
          sessionId: session,
          title: notice.title.slice(0, 500),
          body: notice.body.slice(0, 5000),
          silent: notice.silent,
          ...(notice.actions.length ? { actions: notice.actions } : {}),
        })
        // A machine that cannot show one answers false; a refusal is a bug worth a log line.
        .catch((error: unknown) => warn(`notify.show refused: ${String(error)}`))
    },
    listen: () => {
      const offClick = deps.bridge.on('notify.clicked', ({ id }) => {
        const chat = shown.get(id)
        if (chat !== undefined) deps.show(chat.owner, chat.session)
      })
      const offAction = deps.bridge.on('notify.action', ({ id, actionId }) => {
        const chat = shown.get(id)
        if (chat === undefined || chat.prompt === null) return
        if (!deps.open(chat.owner, chat.session, chat.prompt)) return
        const decision = actionId === 'approve' ? 'once' : actionId === 'reject' ? 'deny' : null
        if (decision === null) return
        // A failed answer leaves the prompt open in the chat, where the person can still answer it.
        deps
          .respond(chat.owner, chat.session, chat.prompt, { kind: 'approval', decision })
          .catch((error: unknown) => warn(`approval from a notification failed: ${String(error)}`))
      })
      return () => {
        offClick()
        offAction()
      }
    },
  }
}
