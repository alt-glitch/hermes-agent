/**
 * The UI without a terminal: a recording (stored messages, then wire events, then keys) is run
 * through the same state and views as the live UI, and each requested state is written as a frame,
 * as plain text and as ANSI. Tests snapshot these frames; a person or an agent looks at any state
 * of the UI without running it; the screens shown to the operator are made from them.
 */

import {
  decode,
  isJsonObject,
  parseId,
  parseJson,
  type Event,
  type Message,
  type SessionId,
} from '@hermes/wire'
import { Draft } from '../model/composer'
import { SessionState } from '../state/session'
import { Frame, rowBytes } from '../term/screen'
import type { Line } from '../text/styled'
import { Viewport } from '../transcript/viewport'
import { screen, type Look, type Picker, type Screen } from '../views/screen'

export interface Recording {
  readonly messages: readonly Message[]
  readonly events: readonly Event[]
  /** The clock the frames are drawn at (Unix seconds), so elapsed times are stable. */
  readonly now: number
}

/** The one entrance for recording files: decoded against the wire's own shapes. */
export function parseRecording(text: string): Recording {
  const value = parseJson(text)
  if (!isJsonObject(value)) throw new Error('a recording is a JSON object')
  const list = (key: string): readonly unknown[] => {
    const v = value[key]
    return Array.isArray(v) ? v : []
  }
  const messages = list('messages').map(m => decode('Message', m))
  const events = list('events').map(e => decode('Event', e))
  const at = value['now']
  const now = typeof at === 'number' ? at : 0
  return { messages, events, now }
}

export interface FrameOptions {
  readonly cols: number
  readonly rows: number
  readonly look: Look
  /** Rows to scroll up from the bottom before drawing (0: the live edge). */
  readonly scroll?: number
  readonly draft?: string
  readonly picker?: Picker | null
  readonly completions?: readonly { readonly name: string; readonly description: string }[]
  readonly title?: string
  readonly notices?: readonly { readonly level: 'info' | 'warning' | 'error'; readonly text: string }[]
}

/** Run a recording into a session state and draw one screen. */
export function render(rec: Recording, o: FrameOptions): Screen {
  const session = new SessionState(headlessId())
  session.page(rec.messages, false, false)
  for (const e of rec.events) session.apply(e, rec.now)
  const viewport = new Viewport(session.store, {
    tool: call => session.tool(call, rec.now),
    calls: id => session.callsOf(id),
    delegated: call => session.delegated(call, rec.now),
    ended: message => session.endOf(message),
  })
  const draft = new Draft()
  if (o.draft !== undefined) draft.set(o.draft)
  const input = {
    cols: o.cols,
    rows: o.rows,
    now: rec.now,
    look: o.look,
    session,
    viewport,
    expanded: new Set<string>(),
    draft: { units: draft.view(), cursor: draft.cursor },
    completions: o.completions ?? [],
    completion: 0,
    picker: o.picker ?? null,
    connection: 'ready',
    model: 'claude-opus-4.5',
    cwd: '~/src/hermes-agent (main)',
    placeholder: '',
    notices: o.notices ?? [],
  } as const
  if (o.scroll !== undefined && o.scroll > 0) {
    viewport.scroll(
      o.scroll,
      Math.max(1, o.rows - 4),
      {
        width: o.cols - 1,
        theme: o.look.theme,
        density: o.look.density,
        toolLines: o.look.toolLines,
        expanded: input.expanded,
      },
      `${o.look.theme.name}|${o.look.density}|${o.look.toolLines}`,
    )
  }
  return screen(input)
}

/** Headless frames are not tied to a stored session; any well-formed id will do. */
function headlessId(): SessionId {
  const id = parseId('SessionId', 'local-headless')
  if (id === null) throw new Error('local-headless is not a session id')
  return id
}

export function toFrame(s: Screen, cols: number, rows: number): Frame {
  const f = new Frame(cols, rows)
  s.rows.forEach((r: Line, y) => f.put(y, 0, r))
  return f
}

export function toText(s: Screen, cols: number, rows: number): string {
  const f = toFrame(s, cols, rows)
  const out: string[] = []
  for (let y = 0; y < rows; y++) {
    let line = ''
    for (let x = 0; x < cols; x++) {
      const c = f.cells[y * cols + x]
      if (c !== undefined && c.w !== 0) line += c.ch
    }
    out.push(line.trimEnd())
  }
  return out.join('\n') + '\n'
}

export function toAnsi(s: Screen, cols: number, rows: number): string {
  const f = toFrame(s, cols, rows)
  const lines: string[] = []
  for (let y = 0; y < rows; y++) lines.push(rowBytes(f, y))
  return lines.join('\r\n')
}
