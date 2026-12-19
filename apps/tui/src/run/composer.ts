/**
 * The composer's own keys: editing the draft, the completion list under it (slash commands, `@` paths), prompt
 * history on Up and Down. The app keeps what reaches past the draft (send, interrupt, overlays, scrolling) and
 * asks this first for the rest.
 */

import type { Command } from '@hermes/wire'
import type { History } from '@hermes/terminal-model/history'
import type { ChatInputs } from './inputs'
import type { Key } from './key'

export interface ComposerHost {
  inputs(): ChatInputs
  history(): History
  commands(): readonly Command[]
  cwd(): string
  render(): void
  /** Up on an empty composer with messages queued: the newest back into the draft. */
  unqueueLast(): boolean
  interrupt(): void
  /** The conversation is stored: there is a last message to take back. */
  stored(): boolean
  /** Esc Esc on an empty composer: the last message back to edit. */
  takeBackLast(): void
}

/** Two Esc presses this close together are one double Esc. */
const DOUBLE_ESC_MS = 800

export class ComposerKeys {
  /** The highlighted row of the completion list. */
  completion = 0
  private lastEsc = 0
  /** What a second Esc would do, said while it can (`DOUBLE_ESC_MS`); null once it acted or the window lapsed. */
  armed: string | null = null
  private lapse: ReturnType<typeof setTimeout> | undefined

  constructor(private readonly host: ComposerHost) {}

  private get draft() {
    return this.host.inputs().draft
  }

  /** The commands the draft's `/word` names, at most eight. */
  /** The completion list under the composer: the `@` files that match, else the slash commands that do. */
  choices(files: readonly string[]): { readonly name: string; readonly description: string }[] {
    return files.length > 0
      ? files.map(f => ({ name: `@${f}`, description: f.endsWith('/') ? 'directory' : '' }))
      : this.matches().map(c => ({ name: `/${c.name}`, description: c.description }))
  }

  matches(): readonly Command[] {
    const text = this.draft.text()
    if (!text.startsWith('/') || text.includes(' ')) return []
    const word = text.slice(1)
    return this.host
      .commands()
      .filter(c => c.name.startsWith(word) || c.aliases.some(a => a.startsWith(word)))
      .slice(0, 8)
  }

  /** The command Enter runs when the list is open: the highlighted one, as `/name`; null when none is or when the
   * typed word already names a command (`/mem` runs /mem, not the first command an alias of starts with). */
  picked(): string | null {
    const matches = this.matches()
    const word = this.draft.text().slice(1)
    if (matches.length === 0 || this.draft.text().includes(' ')) return null
    if (this.host.commands().some(c => c.name === word || c.aliases.includes(word))) return null
    const pick = matches[this.completion % matches.length]
    return pick === undefined ? null : `/${pick.name}`
  }

  /** A Cmd chord (main's action modifier on a Mac; the IDE bindings `/terminal-setup` writes send these): Cmd+Enter
   * a new line, Cmd+Z undo, Shift+Cmd+Z redo; any other types nothing. True when the draft changed. */
  chord(k: Key): boolean {
    if (k.name === 'return' || k.name === 'enter') return (this.draft.insert('\n'), true)
    if (k.name === 'z') return k.shift ? this.draft.redo() : this.draft.undo()
    return false
  }

  /** True when the key edited the draft or moved in its lists. */
  key(k: Key): boolean {
    const draft = this.draft
    if (k.text === '\x1f') {
      draft.undo() // Ctrl+_ (readline's undo); Ctrl+Z suspends
      return true
    }
    if (k.ctrl) return this.ctrl(k.name)
    const inputs = this.host.inputs()
    const files = inputs.fileChoices()
    const matches = this.matches()
    const step = (n: number, by: number) => (this.completion = (this.completion + n + by) % n)
    switch (k.name) {
      case 'linefeed':
        draft.insert('\n')
        return true
      case 'tab':
        this.tab()
        return true
      case 'backspace':
        if (draft.empty && inputs.attached.length > 0) inputs.attached = inputs.attached.slice(0, -1)
        else draft.backspace()
        void this.refreshFiles()
        return true
      case 'delete':
        draft.deleteForward()
        return true
      case 'left':
        if (k.alt) draft.wordLeft()
        else draft.left()
        return true
      case 'right':
        if (k.alt) draft.wordRight()
        else draft.right()
        return true
      case 'up':
        if (files.length > 0) step(files.length, -1)
        else if (matches.length > 0) step(matches.length, -1)
        else if (draft.empty && this.host.unqueueLast()) return true
        else if (draft.empty || draft.onFirstLine()) this.recall(-1)
        else draft.vertical(-1)
        return true
      case 'down':
        if (files.length > 0) step(files.length, 1)
        else if (matches.length > 0) step(matches.length, 1)
        else if (draft.onLastLine()) this.recall(1)
        else draft.vertical(1)
        return true
      case 'home':
      case 'end':
        if (draft.empty) return false // the transcript's top or bottom
        if (k.name === 'home') draft.home()
        else draft.end()
        return true
      default:
        if (k.text === '' || k.alt || k.text < ' ') return false
        draft.insert(k.text)
        this.completion = 0
        void this.refreshFiles()
        return true
    }
  }

  /** No double-Esc hint (another conversation, or the UI stopping). */
  disarm(): void {
    clearTimeout(this.lapse)
    this.armed = null
  }

  /** Esc Esc: interrupt a running turn, or put the draft away (Up recalls it), or take the last message back. */
  escape(busy: boolean): void {
    const now = Date.now()
    const twice = now - this.lastEsc < DOUBLE_ESC_MS
    const draft = this.draft
    const arm = (text: string) => {
      this.armed = text
      this.lapse = setTimeout(() => {
        this.armed = null
        this.host.render()
      }, DOUBLE_ESC_MS)
    }
    this.disarm()
    if (busy && twice) this.host.interrupt()
    else if (busy && draft.empty) arm('esc again to interrupt')
    else if (!draft.empty && twice) {
      this.host.history().add(draft.text())
      draft.clear()
    } else if (!busy && draft.empty && this.host.stored()) {
      if (twice) this.host.takeBackLast()
      else arm('esc again to edit your last message')
    }
    this.lastEsc = twice ? 0 : now
  }

  private ctrl(name: string): boolean {
    const draft = this.draft
    switch (name) {
      case 'a':
        draft.home()
        return true
      case 'e':
        draft.end()
        return true
      case 'u':
        draft.killToLineStart()
        return true
      case 'k':
        draft.killToLineEnd()
        return true
      case 'w':
        draft.deleteWordBack()
        return true
      case 'y':
        draft.redo()
        return true
      case 'return': // Ctrl+Enter: a new line, as main's terminal UI (and the IDE binding /terminal-setup writes)
      case 'enter':
        draft.insert('\n')
        return true
      case 'p':
        draft.toggleChip()
        return true
      default:
        return false
    }
  }

  private tab(): void {
    const inputs = this.host.inputs()
    const files = inputs.fileChoices()
    const token = inputs.atToken()
    const pick = files[this.completion % Math.max(1, files.length)]
    if (pick !== undefined && token !== null) {
      const text = this.draft.text()
      this.draft.set(`${text.slice(0, text.length - token.length)}@${pick}${pick.endsWith('/') ? '' : ' '}`)
      this.completion = 0
      void this.refreshFiles()
      return
    }
    const matches = this.matches()
    const m = matches[this.completion % Math.max(1, matches.length)]
    if (m !== undefined) this.draft.set(`/${m.name} `)
  }

  async refreshFiles(): Promise<void> {
    const inputs = this.host.inputs()
    if ((await inputs.refreshFiles(this.host.cwd())) && inputs === this.host.inputs()) {
      this.completion = 0
      this.host.render()
    }
  }

  private recall(direction: -1 | 1): void {
    const text = this.host.history().step(direction, this.draft.text())
    if (text !== null) this.draft.set(text)
  }
}
