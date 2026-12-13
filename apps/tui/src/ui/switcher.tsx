/**
 * The session switcher over the transcript (designer SPEC §3): a header that says what the list is and
 * what the last query cost, the query line, then the conversations: pinned first, then by day; with a
 * text query, best match first with the matching line under each. From 160 columns the selected
 * conversation's last exchange shows beside the list.
 */

import { createMemo, Show } from 'solid-js'
import type { SwitcherView } from '../run/switcher'
import { PREVIEW_COLS } from '../run/switcher'
import type { Line, Style } from '../text/styled'
import { textWidth, truncate } from '../text/width'
import type { Theme } from '../view/theme'
import { conversationRows, day, previewRows } from '../views/switcher'
import { Lines } from './line'

export interface SwitcherFrame {
  readonly view: SwitcherView
  readonly theme: Theme
  readonly now: number
  readonly width: number
  readonly height: number
}

const sp = (text: string, style: Style = {}) => ({ text, style })

function plural(n: number, word: string): string {
  return `${n.toLocaleString('en')} ${word}${n === 1 ? '' : word.endsWith('h') ? 'es' : 's'}`
}

/** What the list is, in words: a count only when every row is loaded (R5: the wire has no total). */
function what(v: SwitcherView): string {
  const took = v.tookMs === null ? '' : ` · ${v.tookMs < 10 ? v.tookMs.toFixed(1) : Math.round(v.tookMs)} ms`
  if (v.state === 'loading') return 'loading…'
  if (v.query.trim() === '')
    return (v.complete ? plural(v.rows.length, 'conversation') : 'recent conversations') + took
  if (v.state === 'searching') return 'searching…'
  return (v.complete ? plural(v.rows.length, 'match') : 'best matches') + took
}

function header(f: SwitcherFrame): Line[] {
  const t = f.theme
  const v = f.view
  const keys =
    v.deleting !== null
      ? 'ctrl+d again deletes it · any key keeps it '
      : '↑↓ move · enter open · ctrl+d delete · esc '
  const title: Line = [sp(' Sessions', { fg: t.label, bold: true }), sp(`  ${what(v)}`, { fg: t.muted })]
  const used = title.reduce((n, s) => n + textWidth(s.text), 0)
  const hint = 'type to search titles and every message'
  return [
    [
      ...title,
      sp(' '.repeat(Math.max(1, f.width - used - textWidth(keys)))),
      sp(truncate(keys, Math.max(0, f.width - used - 1)), { fg: t.muted }),
    ],
    [
      sp(' › ', { fg: t.accent, bold: true }),
      sp(v.query, { fg: t.label }),
      v.query === '' ? sp(hint, { fg: t.muted, italic: true }) : sp('▏', { fg: t.accent }),
    ],
    [sp('─'.repeat(Math.max(0, f.width)), { fg: t.border })],
  ]
}

/** The list's rows (group headings included) for `width`, and the row index the selection starts at. */
function listRows(
  f: SwitcherFrame,
  width: number,
  height: number,
): { readonly rows: Line[]; readonly focus: number; readonly groups: readonly string[] } {
  const t = f.theme
  const v = f.view
  const out: Line[] = []
  /** The day group each row of `out` belongs to ('' outside groups): the window keeps its heading in sight. */
  const groups: string[] = []
  let focus = 0
  if (v.error !== null) out.push([sp(` ${truncate(v.error, width - 2)}`, { fg: t.warn })])
  if (v.state === 'loading')
    return { rows: [...out, [sp('  loading…', { fg: t.muted, italic: true })]], focus: 0, groups: [] }
  if (v.rows.length === 0) {
    const text = v.query.trim()
    if (text === '') out.push([sp('  No conversations yet.', { fg: t.muted })])
    else if (v.state === 'ready') {
      out.push([sp(`  No conversation matches "${truncate(text, width - 30)}".`, { fg: t.text })])
      if (v.used === 'none') out.push([sp('  try fewer words', { fg: t.muted })])
    }
    return { rows: out, focus: 0, groups: [] }
  }
  const text = v.query.trim() !== ''
  // Only the hits around the selection are laid out (each takes at least one row), whatever is loaded:
  // 1,955 conversations cost what one screen of them costs.
  const from = Math.max(0, v.selected - height)
  const to = Math.min(v.rows.length, v.selected + height + 1)
  let group = ''
  v.rows.slice(from, to).forEach((hit, k) => {
    const i = from + k
    if (!text) {
      const g = i < v.pinned ? 'Pinned' : day(hit.session.last_active_at, f.now)
      if (g !== group) {
        if (group !== '') out.push([])
        out.push([sp(` ${g.toUpperCase()}`, { fg: t.muted, bold: true })])
        group = g
      }
    }
    while (groups.length < out.length) groups.push(group)
    if (i === v.selected) focus = out.length
    out.push(
      ...conversationRows(hit, {
        on: i === v.selected,
        now: f.now,
        theme: t,
        width,
        deleting: v.deleting === hit.session.id,
        query: text,
      }),
    )
  })
  while (groups.length < out.length) groups.push(group)
  return { rows: out, focus, groups }
}

export function SwitcherPanel(props: { readonly frame: SwitcherFrame }) {
  const f = () => props.frame
  const split = () => f().width >= PREVIEW_COLS
  const listWidth = () => (split() ? Math.floor(f().width * 0.6) : f().width)
  const body = () => Math.max(1, f().height - 3)
  const list = createMemo(() => {
    const { rows, focus, groups } = listRows(f(), listWidth(), body())
    if (rows.length <= body()) return rows
    const start = Math.max(0, Math.min(focus - Math.floor(body() / 3), rows.length - body()))
    const shown = rows.slice(start, start + body())
    // A sticky heading: the day of the top row stays named when its heading scrolled away.
    const g = groups[start] ?? ''
    const heading = rows[start]?.[0]?.text.trim() === g.toUpperCase()
    if (g === '' || heading) return shown
    return [[sp(` ${g.toUpperCase()}`, { fg: f().theme.muted, bold: true })], ...shown.slice(1)]
  })
  const preview = createMemo(() => {
    const v = f().view
    const hit = v.rows[v.selected]
    return hit === undefined
      ? []
      : previewRows(hit.session, v.preview, f().theme, f().width - listWidth() - 3, body())
  })
  return (
    <box flexDirection="column" width={f().width} height={f().height}>
      <Lines lines={header(f())} />
      <box flexDirection="row" height={body()}>
        <box flexDirection="column" width={listWidth()} flexShrink={0}>
          <Lines lines={list()} />
        </box>
        <Show when={split()}>
          <box flexDirection="column" width={1} flexShrink={0}>
            <Lines lines={Array.from({ length: body() }, (): Line => [sp('│', { fg: f().theme.border })])} />
          </box>
          <box flexDirection="column" flexGrow={1} paddingLeft={1}>
            <Lines lines={preview()} />
          </box>
        </Show>
      </box>
    </box>
  )
}
