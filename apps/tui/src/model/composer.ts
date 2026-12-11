/**
 * The draft in the composer: a list of units, each one grapheme cluster or one paste chip, and a
 * cursor between units. A chip is a unit of its own, identified by its id, never by its label, so
 * the text sent is always the screen's text with each chip expanded where it sits (bug class T23:
 * main located chips by searching for their label, and two pastes with equal labels swapped).
 *
 * Undo keeps one snapshot per edit that changed the text, as main's input does: an edit is one
 * call here (the app passes a burst of typed characters from one read as one `insert`). Cursor
 * moves are not edits. Replacing the draft wholesale (`set`, `clear`) starts a new history.
 */

import { graphemes } from '../text/width'

export interface Chip {
  readonly id: number
  readonly text: string
  readonly label: string
}

export type Unit = string | Chip

export interface PasteRules {
  /** Collapse a paste with at least this many lines (0: never by lines). */
  readonly lines: number
  /** Collapse a paste with at least this many characters (0: never by size). */
  readonly chars: number
}

export const DEFAULT_PASTE_RULES: PasteRules = { lines: 5, chars: 2000 }

/** `[[ <first 16>.. [N lines] .. <last 28> ]]`, as main labels a collapsed paste. */
export function chipLabel(text: string): string {
  const lines = text.split('\n').length
  const flat = text.replace(/\s+/g, ' ').trim().replaceAll(']]', '] ]')
  const count = `[${compactNumber(lines)} lines]`
  const cps = [...flat]
  if (cps.length <= 16 + 28 + 4) return `[[ ${flat} ${count} ]]`
  return `[[ ${cps.slice(0, 16).join('')}.. ${count} .. ${cps.slice(-28).join('')} ]]`
}

function compactNumber(n: number): string {
  if (n < 1000) return String(n)
  if (n < 1_000_000) return `${(n / 1000).toFixed(n < 10_000 ? 1 : 0).replace(/\.0$/, '')}k`
  return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`
}

const isChip = (u: Unit | undefined): u is Chip => typeof u === 'object'

interface Snapshot {
  readonly units: readonly Unit[]
  readonly at: number
}

/** Main keeps the newest 200 edits. */
const UNDO_LIMIT = 200

function sameUnits(a: readonly Unit[], b: readonly Unit[]): boolean {
  return a.length === b.length && a.every((u, i) => u === b[i])
}

export class Draft {
  private units: Unit[] = []
  private at = 0
  private nextChip = 1
  private undos: Snapshot[] = []
  private redos: Snapshot[] = []

  get cursor(): number {
    return this.at
  }

  get empty(): boolean {
    return this.units.length === 0
  }

  get hasChip(): boolean {
    return this.units.some(isChip)
  }

  /** What is sent: the draft with every chip expanded in place. */
  text(): string {
    return this.units.map(u => (isChip(u) ? u.text : u)).join('')
  }

  /** The units, for drawing. */
  view(): readonly Unit[] {
    return this.units
  }

  set(text: string): void {
    this.units = graphemes(text)
    this.at = this.units.length
    this.forget()
  }

  clear(): void {
    this.units = []
    this.at = 0
    this.forget()
  }

  private forget(): void {
    this.undos = []
    this.redos = []
  }

  /** Run one edit; when it changed the text, the state before it becomes the newest undo step. */
  private edit(change: () => void): void {
    const before: Snapshot = { units: [...this.units], at: this.at }
    change()
    if (sameUnits(before.units, this.units)) return
    this.undos.push(before)
    if (this.undos.length > UNDO_LIMIT) this.undos.shift()
    this.redos = []
  }

  private swap(from: Snapshot[], to: Snapshot[]): boolean {
    const entry = from.pop()
    if (entry === undefined) return false
    to.push({ units: [...this.units], at: this.at })
    this.units = [...entry.units]
    this.at = entry.at
    return true
  }

  undo(): boolean {
    return this.swap(this.undos, this.redos)
  }

  redo(): boolean {
    return this.swap(this.redos, this.undos)
  }

  insert(text: string): void {
    this.edit(() => {
      const add = graphemes(text)
      this.units.splice(this.at, 0, ...add)
      this.at += add.length
    })
  }

  /** A paste: big ones become one chip (padded with a space where it touches text), small ones text. */
  paste(text: string, rules: PasteRules = DEFAULT_PASTE_RULES): void {
    const lines = text.split('\n').length
    const big =
      (rules.lines > 0 && lines >= rules.lines) || (rules.chars > 0 && [...text].length >= rules.chars)
    if (!big) {
      this.insert(text)
      return
    }
    this.edit(() => this.pasteChip(text))
  }

  private pasteChip(text: string): void {
    const chip: Chip = { id: this.nextChip++, text, label: chipLabel(text) }
    const before = this.units[this.at - 1]
    const after = this.units[this.at]
    const out: Unit[] = []
    if (before !== undefined && before !== ' ' && before !== '\n') out.push(' ')
    out.push(chip)
    if (after !== undefined && after !== ' ' && after !== '\n') out.push(' ')
    this.units.splice(this.at, 0, ...out)
    this.at += out.length
  }

  /** Replace the chip nearest before the cursor (else the last one) by its text, or fold it back. */
  toggleChip(): boolean {
    let done = false
    this.edit(() => {
      done = this.expandChip()
    })
    return done
  }

  private expandChip(): boolean {
    for (let i = this.at - 1; i >= 0; i--) {
      const unit = this.units[i]
      if (isChip(unit)) {
        const expanded = graphemes(unit.text)
        this.units.splice(i, 1, ...expanded)
        if (this.at > i) this.at += expanded.length - 1
        return true
      }
    }
    const last = this.units.findLastIndex(isChip)
    if (last < 0) return false
    const unit = this.units[last] as Chip
    const expanded = graphemes(unit.text)
    this.units.splice(last, 1, ...expanded)
    if (this.at > last) this.at += expanded.length - 1
    return true
  }

  backspace(): void {
    if (this.at === 0) return
    this.edit(() => {
      this.units.splice(this.at - 1, 1)
      this.at -= 1
    })
  }

  deleteForward(): void {
    if (this.at < this.units.length) this.edit(() => this.units.splice(this.at, 1))
  }

  left(): void {
    this.at = Math.max(0, this.at - 1)
  }

  right(): void {
    this.at = Math.min(this.units.length, this.at + 1)
  }

  private lineStart(at = this.at): number {
    let i = at
    while (i > 0 && this.units[i - 1] !== '\n') i -= 1
    return i
  }

  private lineEnd(at = this.at): number {
    let i = at
    while (i < this.units.length && this.units[i] !== '\n') i += 1
    return i
  }

  home(): void {
    this.at = this.lineStart()
  }

  end(): void {
    this.at = this.lineEnd()
  }

  private isWord(u: Unit | undefined): boolean {
    return u !== undefined && (isChip(u) || /[\p{L}\p{N}_]/u.test(u))
  }

  wordLeft(): void {
    while (this.at > 0 && !this.isWord(this.units[this.at - 1])) this.at -= 1
    while (this.at > 0 && this.isWord(this.units[this.at - 1])) this.at -= 1
  }

  wordRight(): void {
    while (this.at < this.units.length && !this.isWord(this.units[this.at])) this.at += 1
    while (this.at < this.units.length && this.isWord(this.units[this.at])) this.at += 1
  }

  deleteWordBack(): void {
    this.edit(() => {
      const end = this.at
      this.wordLeft()
      this.units.splice(this.at, end - this.at)
    })
  }

  killToLineStart(): void {
    this.edit(() => {
      const start = this.lineStart()
      this.units.splice(start, this.at - start)
      this.at = start
    })
  }

  killToLineEnd(): void {
    this.edit(() => this.units.splice(this.at, this.lineEnd() - this.at))
  }

  /** Move to the line above or below, keeping the column; false when there is none. */
  vertical(direction: -1 | 1): boolean {
    const start = this.lineStart()
    const column = this.at - start
    if (direction < 0) {
      if (start === 0) return false
      const prevStart = this.lineStart(start - 1)
      this.at = Math.min(prevStart + column, start - 1)
      return true
    }
    const end = this.lineEnd()
    if (end >= this.units.length) return false
    const nextEnd = this.lineEnd(end + 1)
    this.at = Math.min(end + 1 + column, nextEnd)
    return true
  }

  onFirstLine(): boolean {
    return this.lineStart() === 0
  }

  onLastLine(): boolean {
    return this.lineEnd() === this.units.length
  }
}
