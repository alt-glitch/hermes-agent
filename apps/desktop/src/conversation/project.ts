/**
 * The thread as main draws it, projected from the transcript's rows (a pure function, nothing
 * stored). A user row is a prompt; the assistant rows after it are one response. While a turn
 * runs, its response shows every thought, tool call and text as it lands. Once it settles, its
 * work (thoughts, tool calls, the text between them) folds into one "Worked for 4s" line above
 * the answer (the last text), unless the turn called no tools: then the thinking is already one
 * line and stays as it is (main `turn-work-fold.tsx`).
 */

import type { FileEdit, MessageId } from '@hermes/wire'

import type { AttachmentView, Row, RowKey, Status, ToolView } from '../transcript/types'

export type Item =
  | { readonly kind: 'reasoning'; readonly key: string; readonly text: string; readonly streaming: boolean }
  | {
      readonly kind: 'text'
      readonly key: string
      readonly message: RowKey
      readonly text: string
      readonly streaming: boolean
    }
  | { readonly kind: 'tool'; readonly key: string; readonly message: RowKey; readonly tool: ToolView }

export interface PromptBlock {
  readonly widget?: string
  readonly kind: 'prompt'
  readonly key: RowKey
  readonly text: string
  readonly attachments: readonly AttachmentView[]
  readonly at: number | null
  readonly pending: boolean
  /** The prompt of the turn running now. */
  readonly running: boolean
  /** Its stored message: what a restore or an edit takes the conversation back from. */
  readonly stored: MessageId | null
}

export interface ResponseBlock {
  readonly kind: 'response'
  readonly edits?: readonly FileEdit[]
  readonly key: RowKey
  /** Its turn is still running: every item shows, nothing folds. */
  readonly live: boolean
  /** Thoughts, tool calls and text in the order they happened (all of them while live). */
  readonly items: readonly Item[]
  /** Settled with tools: the work folded behind one line, and the answer under it. */
  readonly fold: { readonly work: readonly Item[]; readonly answer: Item | null } | null
  /** Seconds from the prompt to the response's last stored row; null while unknown. */
  readonly seconds: number | null
  readonly at: number | null
  /** The text a Copy takes: the answer, or every text. */
  readonly copy: string
  /** Its last stored message: a branch from here copies the chat through it. */
  readonly through: MessageId | null
  /** This window saw its turn run (not read back from history): main shows how long it took. */
  readonly timed: boolean
  /** The stored prompt it answers: Refresh runs that prompt again. Null before it is stored. */
  readonly prompt: PromptBlock | null
}

export type Block = PromptBlock | ResponseBlock | Extract<Row, { kind: 'turn-end' | 'notice' | 'gap' }>

const itemsOf = (row: Extract<Row, { kind: 'assistant' }>): Item[] => {
  const streaming = row.state === 'streaming'
  const items: Item[] = []
  if (row.reasoning !== '')
    items.push({
      kind: 'reasoning',
      key: `${row.key}/reasoning`,
      text: row.reasoning,
      streaming: streaming && row.text === '' && row.tools.length === 0,
    })
  if (row.text !== '')
    items.push({ kind: 'text', key: `${row.key}/text`, message: row.key, text: row.text, streaming })
  for (const tool of row.tools) items.push({ kind: 'tool', key: tool.key, message: row.key, tool })
  return items
}

const foldOf = (items: readonly Item[]): ResponseBlock['fold'] => {
  if (!items.some(item => item.kind === 'tool')) return null
  const last = items.findLastIndex(item => item.kind === 'text')
  return {
    work: items.filter((_, i) => i !== last),
    answer: last === -1 ? null : (items[last] ?? null),
  }
}

interface Open {
  key: RowKey
  rows: Extract<Row, { kind: 'assistant' }>[]
  prompt: PromptBlock | null
}

export const project = (
  rows: readonly Row[],
  status: Status,
  live: ReadonlyMap<string, unknown> = new Map(),
): readonly Block[] => {
  const blocks: Block[] = []
  let open: Open | null = null
  let prompt: PromptBlock | null = null
  const close = (): void => {
    if (open === null) return
    const items = open.rows.flatMap(itemsOf)
    const running =
      status.running &&
      (open.prompt?.key === status.request || (open.prompt === null && blocks.at(-1) === undefined))
    const ats = open.rows.flatMap(row => (row.at === null ? [] : [row.at]))
    const at = ats.length === 0 ? null : Math.max(...ats)
    const from = open.prompt?.at ?? null
    const texts = items.flatMap(item => (item.kind === 'text' ? [item.text] : []))
    blocks.push({
      kind: 'response',
      key: open.key,
      live: running,
      items,
      fold: running ? null : foldOf(items),
      seconds: at !== null && from !== null ? Math.max(0, Math.round(at - from)) : null,
      at,
      copy: texts.at(-1) ?? '',
      through: (open.rows.findLast(row => row.state === 'stored')?.key ?? null) as MessageId | null,
      timed: running || open.rows.some(row => live.has(row.key)),
      prompt: open.prompt === null || open.prompt.stored === null ? null : open.prompt,
    })
    open = null
  }
  for (const row of rows) {
    if (row.kind === 'assistant') {
      open ??= { key: row.key, rows: [], prompt }
      open.rows.push(row)
      continue
    }
    close()
    if (row.kind === 'user') {
      prompt = {
        kind: 'prompt',
        ...(row.widget ? { widget: row.widget } : {}),
        key: row.key,
        text: row.text,
        attachments: row.attachments,
        at: row.at,
        pending: row.pending,
        running: status.running && status.request === row.key,
        stored: row.pending ? null : row.id,
      }
      blocks.push(prompt)
    } else blocks.push(row)
  }
  close()
  if (!status.running) {
    const index = blocks.findLastIndex(
      block => block.kind === 'response' || block.kind === 'prompt' || block.kind === 'gap',
    )
    const last = blocks[index]
    if (last?.kind === 'response') {
      // A server notice can divide the work and the final text into separate blocks.
      const start = blocks.findLastIndex(block => block.kind === 'prompt' || block.kind === 'gap')
      const edits = changedFiles(
        blocks.slice(start + 1).flatMap(block => (block.kind === 'response' ? block.items : [])),
      )
      if (edits.length) blocks[index] = { ...last, edits }
    }
  }
  return blocks
}

/** "4s", "1m 3s", "2h 5m": how long a turn worked (main `formatWorkDuration`). */
export const workDuration = (seconds: number): string => {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return s % 60 === 0 ? `${m}m` : `${m}m ${s % 60}s`
  const h = Math.floor(m / 60)
  return m % 60 === 0 ? `${h}h` : `${h}h ${m % 60}m`
}

/** Fold the latest settled response in first-touch order, without probing Git.
 * A file in a sandbox and a host file can share the very same path. */
const changedFiles = (items: readonly Item[]): readonly FileEdit[] => {
  const files = new Map<string, FileEdit>()
  for (const item of items) {
    if (item.kind !== 'tool' || item.tool.status !== 'done') continue
    for (const edit of item.tool.edits ?? []) {
      const key = JSON.stringify([edit.host_path, edit.path])
      const previous = files.get(key)
      files.set(
        key,
        previous
          ? { ...edit, added: previous.added + edit.added, removed: previous.removed + edit.removed }
          : edit,
      )
    }
  }
  return Array.from(files.values())
}
