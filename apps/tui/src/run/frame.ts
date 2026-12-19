/**
 * The parts of a frame that are not the transcript: what the Solid views draw over the rows `views/screen.ts`
 * leaves them (the work panel, the switcher, the prompt card, the `?` quick help), and the notices above the composer. Pure: the
 * app gathers its state, these say what is drawn from it.
 */

import type { Prompt } from '@hermes/wire'
import type { Connection } from '../wire/backend'
import type { SessionState } from '../state/session'
import type { Over } from '../ui/root'
import type { Strings } from '../strings'
import type { Theme } from '../view/theme'
import { helpRows } from '../views/help'
import type { Screen } from '../views/screen'
import type { Asked } from './asking'
import type { SwitcherView } from './switcher'
import type { WorkView } from './work'

type Level = 'info' | 'warning' | 'error'
export interface Notice {
  readonly level: Level
  readonly text: string
}

/** The panels and the card over the screen just laid out. */
export function over(
  s: Screen,
  f: {
    readonly cols: number
    readonly rows: number
    readonly now: number
    readonly theme: Theme
    readonly session: SessionState
    readonly work: WorkView | null
    readonly sessions: SwitcherView | null
    readonly asked: (prompt: Prompt) => Asked
    /** The profile's words when the `?` quick help is open, else null. */
    readonly help: Strings | null
  },
): Over {
  const width = Math.max(1, f.cols - 1)
  const prompt = f.session.prompts[0]
  const { theme, now, session } = f
  // Never over the composer: a body shorter than the box shows its top rows, as the transcript's rows did.
  const help = f.help === null ? null : helpRows(theme, f.help, width, s.body.height).slice(0, s.body.height)
  return {
    top: s.body.top,
    // Over the bottom of the transcript, just above the composer.
    help:
      help === null
        ? null
        : { top: s.body.top + Math.max(0, s.body.height - help.length), frame: { lines: help } },
    sessions: f.sessions === null ? null : { view: f.sessions, theme, now, width, height: s.body.height },
    card:
      prompt === undefined || s.card === undefined || s.card.height === 0
        ? null
        : {
            top: s.card.top,
            frame: {
              prompt,
              asked: f.asked(prompt),
              theme,
              now,
              width: Math.max(20, f.cols - 1),
              rows: f.rows,
            },
          },
    work:
      f.work === null
        ? null
        : {
            view: f.work,
            theme,
            now,
            width,
            height: s.body.height,
            model: session.info?.model ?? null,
            outputAt: id => session.outputAt.get(id),
          },
  }
}

const one = (level: Level, text: string | null): Notice[] => (text ? [{ level, text }] : [])

/**
 * The notices above the composer, oldest first: the conversation's newest three, then what holds now (the
 * double-Esc hint, a refused stream, a draft that could not be kept, the disk reminder, a recording).
 */
export function notices(n: {
  readonly recent: readonly Notice[]
  readonly armed: string | null
  readonly problem: string | null
  readonly error: string | null
  readonly reminder: string | null
  readonly hint: string | null
  readonly recording: string | null
}): Notice[] {
  return [
    ...n.recent.slice(-3),
    ...one('info', n.armed),
    ...one('error', n.problem),
    ...one('error', n.error),
    ...one('warning', n.reminder),
    ...one('warning', n.hint),
    ...one('warning', n.recording),
  ]
}

/** What the notices say when the backend stops: that it is restarting, and a turn it took with it (designer #28). */
export function backendLost(code: number | null, turnLost: boolean): string[] {
  return [
    `Hermes's backend stopped (${code === null ? 'a signal' : `exit ${code}`}); restarting…`,
    ...(turnLost
      ? ['■ the running turn was lost with the backend · ↑ then enter sends your message again']
      : []),
  ]
}

/** What the notices say as the backend's connection moves: back, lost (and a turn lost with it), or given up. */
export function connectionNotes(
  c: Connection,
  everReady: boolean,
  turnLost: () => boolean,
): readonly (readonly ['info' | 'warning' | 'error', string])[] {
  switch (c.s) {
    case 'ready':
      return everReady ? [['info', 'Hermes is back']] : []
    case 'lost':
      return backendLost(c.code, turnLost()).map(text => ['warning', text] as const)
    case 'failed':
      return [['error', `${c.reason}. /logs shows what it said; restart hermes to try again`]]
    case 'starting':
      return []
    default: {
      const _exhaustive: never = c
      return _exhaustive
    }
  }
}
