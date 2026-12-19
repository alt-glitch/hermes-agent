/**
 * The composer's message box: an editable line that holds a draft (`draft.ts`): text, and chips
 * the user cannot type into (a picked command or reference). The browser edits the text; after each
 * edit the box reads itself back into segments, chips by their `data-chip` id (never by label,
 * T23). Programmatic edits (a completion pick, a restore, a clear) go through the handle, which
 * writes the segments back and puts the caret after the change.
 *
 * Enter is the parent's (send); Shift+Enter inserts a line break; a paste inserts plain text
 * (files pasted are the parent's, `attachments.tsx`).
 */

import { composing } from '../core/ime'
import { forwardRef, useImperativeHandle, useLayoutEffect, useRef, type KeyboardEvent } from 'react'

import {
  draftLength,
  emptyDraft,
  expandChip,
  insertChip,
  insertText,
  deleteRange,
  type Chip,
  type Draft,
  type Segment,
} from './draft'
import { isLargePaste } from './large-paste'

export interface EditorHandle {
  focus(): void
  /** Replace units [from, to) with `insert`, caret after it. */
  replace(from: number, to: number, insert: readonly Segment[]): void
  /** Show `draft`, caret at its end. */
  set(draft: Draft): void
}

export interface EditorProps {
  readonly ariaLabel: string
  readonly ariaPlaceholder?: string
  readonly className: string
  /** Shown by CSS while the box is empty (classic). */
  readonly placeholder?: string
  /** The draft or the caret changed (unit offset; null when the box does not have the caret). */
  readonly onChange: (draft: Draft, caret: number | null) => void
  readonly onKeyDown: (event: KeyboardEvent<HTMLDivElement>) => void
  /** What the box shows when it mounts (the draft kept while it was away, e.g. during dictation). */
  readonly initial: Draft
  /** A paste too long to show inline (`isLargePaste`); true once it is taken as a file, else it goes inline. */
  readonly onLargePaste?: (text: string) => boolean
}

const chipElement = (chip: Chip): HTMLElement => {
  const span = document.createElement('span')
  span.contentEditable = 'false'
  span.className = 'composer-chip'
  span.dataset['chip'] = chip.id
  span.dataset['ref'] =
    chip.kind === 'ref' ? (chip.text?.startsWith('@folder:') ? 'folder' : 'file') : 'command'
  if (chip.kind === 'paste' && chip.text !== null) {
    span.setAttribute('role', 'button')
    span.tabIndex = 0
    span.style.cursor = 'pointer'
  }
  span.textContent = chip.label
  return span
}

/** The segments `node`'s children show, in order. */
const readNodes = (node: Node, chips: ReadonlyMap<string, Chip>): Draft => {
  let draft = emptyDraft
  const add = (segment: Segment): void => {
    draft =
      segment.kind === 'text'
        ? insertText(draft, draftLength(draft), segment.text)
        : insertChip(draft, draftLength(draft), segment.chip)
  }
  const children = [...node.childNodes]
  children.forEach((child, index) => {
    if (child instanceof Text) add({ kind: 'text', text: child.data.replaceAll(' ', ' ') })
    else if (child instanceof HTMLElement) {
      const id = child.dataset['chip']
      const chip = id === undefined ? undefined : chips.get(id)
      if (chip !== undefined) add({ kind: 'chip', chip })
      else if (child.tagName === 'BR') {
        // A last <br> only holds an empty last line open; it is not a character.
        if (index < children.length - 1) add({ kind: 'text', text: '\n' })
      } else if (id === undefined) {
        // A block the browser made for a new line.
        if (draftLength(draft) > 0) add({ kind: 'text', text: '\n' })
        for (const segment of readNodes(child, chips).segments) add(segment)
      }
    }
  })
  return draft
}

const caretOf = (root: HTMLElement, chips: ReadonlyMap<string, Chip>): number | null => {
  const selection = window.getSelection()
  const anchor = selection?.anchorNode ?? null
  if (selection === null || anchor === null || !root.contains(anchor)) return null
  const range = document.createRange()
  range.setStart(root, 0)
  range.setEnd(anchor, selection.anchorOffset)
  return draftLength(readNodes(range.cloneContents(), chips))
}

const render = (root: HTMLElement, draft: Draft): void => {
  const nodes: Node[] = draft.segments.map(s =>
    s.kind === 'text' ? document.createTextNode(s.text) : chipElement(s.chip),
  )
  const last = draft.segments.at(-1)
  if (last?.kind === 'text' && last.text.endsWith('\n')) nodes.push(document.createElement('br'))
  root.replaceChildren(...nodes)
}

const placeCaret = (root: HTMLElement, units: number): void => {
  const range = document.createRange()
  let left = units
  let placed = false
  for (const [index, child] of [...root.childNodes].entries()) {
    if (child instanceof Text) {
      if (left <= child.data.length) {
        range.setStart(child, left)
        placed = true
        break
      }
      left -= child.data.length
    } else if (child instanceof HTMLElement && child.dataset['chip'] !== undefined) {
      if (left === 0) {
        range.setStart(root, index)
        placed = true
        break
      }
      left -= 1
    }
  }
  if (!placed) range.setStart(root, root.childNodes.length)
  range.collapse(true)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
}

export const ComposerEditor = forwardRef<EditorHandle, EditorProps>(function ComposerEditor(props, ref) {
  const box = useRef<HTMLDivElement>(null)
  const chips = useRef(new Map<string, Chip>())
  const current = useRef<Draft>(emptyDraft)
  const { onChange, onKeyDown, onLargePaste } = props

  const remember = (draft: Draft): void => {
    for (const segment of draft.segments)
      if (segment.kind === 'chip') chips.current.set(segment.chip.id, segment.chip)
  }
  const show = (draft: Draft, caret: number): void => {
    const root = box.current
    if (root === null) return
    remember(draft)
    current.current = draft
    render(root, draft)
    root.focus()
    placeCaret(root, caret)
    onChange(draft, caret)
  }
  const expandPaste = (target: EventTarget): boolean => {
    if (!(target instanceof HTMLElement)) return false
    const id = target.dataset['chip']
    if (!id || chips.current.get(id)?.kind !== 'paste') return false
    const draft = expandChip(current.current, id)
    show(draft, draftLength(draft))
    return true
  }
  const read = (): void => {
    const root = box.current
    if (root === null) return
    const draft = readNodes(root, chips.current)
    current.current = draft
    onChange(draft, caretOf(root, chips.current))
  }
  const insertHere = (segments: readonly Segment[]): void => {
    const root = box.current
    if (root === null) return
    const caret = caretOf(root, chips.current) ?? draftLength(current.current)
    handle.replace(caret, caret, segments)
  }

  const handle: EditorHandle = {
    focus: () => box.current?.focus(),
    replace: (from, to, insert) => {
      let draft = deleteRange(current.current, from, to)
      let at = from
      for (const segment of insert) {
        draft =
          segment.kind === 'text' ? insertText(draft, at, segment.text) : insertChip(draft, at, segment.chip)
        at += segment.kind === 'text' ? segment.text.length : 1
      }
      show(draft, at)
    },
    set: draft => show(draft, draftLength(draft)),
  }
  useImperativeHandle(ref, () => handle)
  // Local edits already changed the DOM and own its caret. Only repaint a draft
  // delivered from elsewhere (a refused send, another window, or a remount).
  const initial = props.initial
  useLayoutEffect(() => {
    const root = box.current
    if (!root || current.current === initial) return
    remember(initial)
    current.current = initial
    render(root, initial)
    if (document.activeElement === root) placeCaret(root, draftLength(initial))
  }, [initial])

  return (
    <div
      aria-label={props.ariaLabel}
      aria-placeholder={props.ariaPlaceholder}
      className={props.className}
      contentEditable
      data-composer-input
      data-placeholder={props.placeholder}
      onInput={read}
      onClick={event => expandPaste(event.target)}
      onKeyDown={event => {
        if (composing(event.nativeEvent)) return
        // PageUp/PageDown edit nothing here, and the browser's own paging scrolls the boxes around
        // the composer out of the layout (main f7bc26e40e, #49978).
        if (event.key === 'PageUp' || event.key === 'PageDown') {
          event.preventDefault()
          return
        }
        if ((event.key === 'Enter' || event.key === ' ') && expandPaste(event.target)) {
          event.preventDefault()
          return
        }
        if (event.key === 'Enter' && event.shiftKey) {
          event.preventDefault()
          insertHere([{ kind: 'text', text: '\n' }])
          return
        }
        onKeyDown(event)
      }}
      onKeyUp={event => onChange(current.current, caretOf(event.currentTarget, chips.current))}
      onMouseUp={event => onChange(current.current, caretOf(event.currentTarget, chips.current))}
      onPaste={event => {
        if (event.clipboardData.files.length > 0) return
        event.preventDefault()
        const text = event.clipboardData.getData('text/plain')
        if (isLargePaste(text) && onLargePaste?.(text)) return
        if (text !== '') insertHere([{ kind: 'text', text }])
      }}
      ref={box}
      role="textbox"
      suppressContentEditableWarning
    />
  )
})
