/**
 * The work panel (Ctrl+B, `/ps`, `/agents`; designer SPEC §1.2 and §2.3): the agents tab draws the
 * delegation tree with the rows the transcript draws under a `delegate_task` call and the selected
 * child's detail below; the processes tab lists every background process with the selected one's
 * output below. The header names the keys valid for the selected row only.
 */

import type { Child, ChildState, ChildTokens, Process } from '@hermes/wire'
import { For, Show, createMemo } from 'solid-js'
import type { WorkView } from '../run/work'
import type { Line, Style } from '../text/styled'
import { textWidth, truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import { wrapLines } from '../text/wrap'
import type { Theme } from '../view/theme'
import { childRows, childStatus, stoppedBy } from '../views/delegation'
import {
  BEFORE_RESTART,
  duration,
  outputLines,
  processCounts,
  processPanelRow,
  REATTACHED,
  reattached,
} from '../views/process'
import { compact } from '../views/turn'
import { LineView, Lines } from './line'

export interface WorkFrame {
  readonly view: WorkView
  readonly theme: Theme
  readonly now: number
  readonly width: number
  readonly height: number
  /** The conversation's model: a child's is shown only when it differs. */
  readonly model: string | null
  /** When the UI last saw each process's output change (Unix seconds). */
  readonly outputAt: (id: string) => number | undefined
}

const sp = (text: string, style: Style = {}) => ({ text, style })

export function clock(seconds: number): string {
  const d = new Date(seconds * 1000)
  return [d.getHours(), d.getMinutes(), d.getSeconds()].map(n => String(n).padStart(2, '0')).join(':')
}

const STATE_WORDS: Record<ChildState['kind'], string> = {
  queued: 'queued',
  running: 'running',
  succeeded: 'done',
  failed: 'failed',
  interrupted: 'interrupted',
  timed_out: 'timed out',
}

/** `2 running · 2 done · 1 failed` over every child of every level. */
export function childCounts(children: readonly Child[]): string {
  const n = new Map<string, number>()
  for (const c of children) n.set(c.state.kind, (n.get(c.state.kind) ?? 0) + 1)
  const parts = Object.entries(STATE_WORDS).flatMap(([k, w]) => {
    const v = n.get(k)
    return v ? [`${v} ${w}`] : []
  })
  return parts.length > 0 ? parts.join(' · ') : 'none yet'
}

/**
 * The key hints that fit in *room*, whole: the ones the user needs least go first (`pgup/pgdn scroll`, then
 * the tab switch), never a hint cut mid-word (designer #15: at 80 columns the keys read `pgup/pgd…`).
 */
export function fitKeys(keys: readonly string[], room: number): string {
  const least = [
    'pgup/pgdn scroll',
    'tab agents',
    'tab processes',
    'enter open',
    'enter output',
    'enter list',
  ]
  let shown = [...keys]
  for (const drop of least) {
    if (textWidth(shown.join(' · ')) <= room) break
    shown = shown.filter(k => k !== drop)
  }
  const said = shown.join(' · ')
  return textWidth(said) <= room ? said : truncate(said, room)
}

function header(title: string, counts: string, keys: readonly string[], t: Theme, width: number): Line {
  const left = ` ${title}  ${counts}`
  const room = Math.max(0, width - textWidth(left) - 2)
  const k = fitKeys(keys, room)
  return [
    sp(` ${title}`, { fg: t.label, bold: true }),
    sp(`  ${counts}`, { fg: t.muted }),
    sp(' '.repeat(Math.max(1, width - textWidth(left) - textWidth(k) - 1))),
    sp(k, { fg: t.muted }),
  ]
}

function rule(t: Theme, width: number, label = ''): Line {
  if (label === '') return [sp('─'.repeat(Math.max(0, width)), { fg: t.border })]
  const text = truncate(` ${label} `, Math.max(0, width - 4))
  return [
    sp('───', { fg: t.border }),
    sp(text, { fg: t.muted }),
    sp('─'.repeat(Math.max(0, width - 3 - textWidth(text))), { fg: t.border }),
  ]
}

/** The rows of a window of `rows` that keeps `focus` in sight. */
function windowed<T>(rows: readonly T[], focus: number, height: number): readonly T[] {
  if (rows.length <= height) return rows
  const start = Math.max(0, Math.min(focus - Math.floor(height / 2), rows.length - height))
  return rows.slice(start, start + height)
}

function wrapped(text: string, style: Style, width: number, max: number): Line[] {
  const lines = wrapLines([sp(sanitize(text).replace(/\s+/g, ' ').trim(), style)], Math.max(8, width))
  if (lines.length <= max) return lines
  return [
    ...lines.slice(0, max - 1),
    [sp(`… ${lines.length - max + 1} more lines`, { fg: style.fg ?? null, italic: true })],
  ]
}

function agentKeys(f: WorkFrame): readonly string[] {
  const v = f.view
  if (v.steering) return ['steer it: enter sends', 'esc cancels']
  if (v.notice) return [v.notice]
  const c = v.selected?.child
  if (c === undefined) return ['tab processes', 'esc']
  const parts = ['↑↓ move']
  if (c.session !== null) parts.push('enter open')
  if (c.state.kind === 'running') parts.push('s steer')
  if (c.state.kind === 'running' || c.state.kind === 'queued') parts.push('x stop')
  if (v.below > 0) parts.push('X stop all below')
  return [...parts, 'tab processes', 'esc']
}

function processKeys(f: WorkFrame): readonly string[] {
  const v = f.view
  if (v.notice) return [v.notice]
  const p = v.processes[v.process]
  if (p === undefined) return ['tab agents', 'esc']
  const parts = ['↑↓ move', v.fullOutput ? 'enter list' : 'enter output', 'pgup/pgdn scroll']
  if (p.state.kind === 'running' && !v.stopping.has(p.id)) parts.push('x stop')
  return [...parts, 'tab agents', 'esc']
}

/** Tokens as the detail pane says them: `12k in · 2k out · 4 calls`. */
function used(k: ChildTokens): string {
  return [
    `${compact(k.input)} in`,
    `${compact(k.output)} out`,
    ...(k.cache_read > 0 ? [`${compact(k.cache_read)} cached`] : []),
    `${k.calls} call${k.calls === 1 ? '' : 's'}`,
  ].join(' · ')
}

/** The selected child, in full: its goal, who it is, how it is doing, what it said. */
function childDetail(f: WorkFrame, width: number): Line[] {
  const t = f.theme
  const sel = f.view.selected
  if (sel === undefined) return []
  const c = sel.child
  const s = childStatus(c.state, f.now, t)
  const st = c.state
  const since = st.kind === 'running' ? st.since : 'at' in st ? st.at - st.duration_s : null
  const how =
    st.kind === 'running'
      ? `running ${duration(f.now - st.since)} · ${st.tools} tool${st.tools === 1 ? '' : 's'} · now: ${st.activity ?? 'thinking'}`
      : st.kind === 'queued'
        ? 'queued'
        : `${STATE_WORDS[st.kind]} after ${duration(st.duration_s)}`
  const who = [
    c.subagent,
    ...(c.session === null ? [] : [`session ${c.session}`]),
    ...(c.model ? [sanitize(c.model)] : []),
    ...(since === null ? [] : [`started ${clock(since)}`]),
    how,
    ...(f.view.below > 0 ? [`${f.view.below} live below`] : []),
  ].join(' · ')
  const sub = f.view.subtree
  const tokens =
    c.tokens.calls === 0 && sub === null
      ? null
      : `tokens ${used(c.tokens)}` +
        (sub === null ? '' : `  ·  with ${sub.agents} below: ${used(sub.tokens)}`)
  const said =
    st.kind === 'succeeded'
      ? wrapped(st.summary, { fg: t.text, italic: true }, width - 2, 3)
      : st.kind === 'failed' || st.kind === 'timed_out'
        ? wrapped(st.error, { fg: s.mark === '✗' ? t.error : t.warn }, width - 2, 3)
        : st.kind === 'interrupted'
          ? wrapped(st.summary || stoppedBy(st.by), { fg: t.warn }, width - 2, 3)
          : []
  const pad = sp(' ')
  return [
    ...wrapped(c.goal, { fg: t.label, bold: true }, width - 2, 2),
    ...wrapped(who, { fg: t.muted }, width - 2, 2),
    ...(tokens === null ? [] : wrapped(tokens, { fg: t.muted }, width - 2, 2)),
    ...said,
  ].map((l): Line => [pad].concat(l))
}

function AgentsTab(props: { readonly frame: WorkFrame }) {
  const f = () => props.frame
  const width = () => f().width
  const rows = createMemo(() => {
    const v = f().view
    const t = f().theme
    const out: Line[] = []
    let focus = 0
    for (const row of v.walked) {
      const indent = row.indent
      if (row.kind === 'tree') {
        // A child's single delegation needs no heading: its one child sits under the child that made it.
        // Nested headings would break the parent's rail: the child that delegated already heads its level.
        if (row.depth === 0) {
          const head = row.tree.mode === 'background' ? ' · in the background' : ''
          out.push([
            sp('  ' + indent),
            sp(`${row.tree.children.length} agents · ${childCounts(row.tree.children)}${head}`, {
              fg: t.muted,
            }),
          ])
        }
        continue
      }
      if (row.child === v.selected?.child) focus = out.length
      out.push(
        ...childRows(row.child, indent, row.last, {
          now: f().now,
          theme: t,
          width: width(),
          selected: v.selected?.child ?? row.child,
          model: f().model,
          stopping: v.stopping,
        }),
      )
    }
    return { out, focus }
  })
  const detail = createMemo(() => childDetail(f(), width()))
  const listHeight = () => Math.max(1, f().height - 2 - (detail().length > 0 ? detail().length + 1 : 0))
  const all = () => f().view.walked.flatMap(r => (r.kind === 'child' ? [r.child] : []))
  return (
    <box flexDirection="column" width="100%" height="100%">
      <LineView line={header('Agents', childCounts(all()), agentKeys(f()), f().theme, width())} />
      <LineView line={rule(f().theme, width())} />
      <Show
        when={rows().out.length > 0}
        fallback={
          <LineView line={[sp('  No delegated work in this conversation.', { fg: f().theme.muted })]} />
        }
      >
        <box flexDirection="column" height={listHeight()} flexShrink={0}>
          <Lines lines={windowed(rows().out, rows().focus, listHeight())} />
        </box>
        <Show when={detail().length > 0}>
          <LineView line={rule(f().theme, width())} />
          <Lines lines={detail()} />
        </Show>
      </Show>
    </box>
  )
}

function outputHeader(p: Process, f: WorkFrame): string {
  const at = f.outputAt(p.id)
  return [
    p.id,
    truncate(sanitize(p.cwd), 40),
    ...(p.backend === 'local' ? [] : [sanitize(p.backend)]),
    `${p.output.seen.toLocaleString('en-US')} chars${p.output.truncated || p.output.tail_cut > 0 ? ' (tail)' : ''}`,
    ...(p.output.truncated ? ['output cut'] : []),
    ...(reattached(p) ? [REATTACHED] : []),
    ...(at === undefined ? [] : [`as of ${clock(at)}`]),
  ].join(' · ')
}

function ProcessesTab(props: { readonly frame: WorkFrame }) {
  const f = () => props.frame
  const t = () => f().theme
  const width = () => f().width
  const v = () => f().view
  const selected = () => v().processes[v().process]
  const listHeight = () =>
    v().fullOutput ? 0 : Math.min(v().processes.length, Math.max(3, Math.floor((f().height - 3) * 0.45)))
  const list = createMemo(() =>
    v().processes.map((p, i) =>
      processPanelRow(p, i === v().process, f().now, t(), width(), v().stopping.has(p.id)),
    ),
  )
  const output = createMemo(() => {
    const p = selected()
    if (p === undefined) return []
    const room = Math.max(1, f().height - 3 - listHeight())
    const lines = outputLines(p, room, v().outputBack)
    if (lines.length === 0)
      return [
        [sp(reattached(p) ? `   ${BEFORE_RESTART}` : '   no output yet', { fg: t().muted, italic: true })],
      ]
    return lines.map((l): Line => [sp('   '), sp(truncate(l, width() - 4), { fg: t().text })])
  })
  return (
    <box flexDirection="column" width="100%" height="100%">
      <LineView line={header('Processes', processCounts(v().processes), processKeys(f()), t(), width())} />
      <LineView line={rule(t(), width())} />
      <Show
        when={selected()}
        fallback={
          <LineView line={[sp('  No background processes in this conversation.', { fg: t().muted })]} />
        }
      >
        {p => (
          <>
            <Show when={listHeight() > 0}>
              <box flexDirection="column" height={listHeight()} flexShrink={0}>
                <Lines lines={windowed(list(), v().process, listHeight())} />
              </box>
            </Show>
            <LineView line={rule(t(), width(), outputHeader(p(), f()))} />
            <For each={output()}>{line => <LineView line={line} />}</For>
          </>
        )}
      </Show>
    </box>
  )
}

/** The panel over the transcript's rows; the status line and composer stay below it. */
export function WorkPanelView(props: { readonly frame: WorkFrame }) {
  return (
    <Show when={props.frame.view.tab === 'agents'} fallback={<ProcessesTab frame={props.frame} />}>
      <AgentsTab frame={props.frame} />
    </Show>
  )
}
