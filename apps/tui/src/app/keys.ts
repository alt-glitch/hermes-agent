/**
 * What keys and pastes do: the binding for the key in the screen's context (`bindings.ts`), then
 * the action there (composer, palette, picker, confirmation, prompt card).
 */

import { busy } from '../model/turn'
import type { Key } from '../term/input'
import { approvalChoices } from '../view/overlays'
import type { App } from './app'
import { lookup, spec, type Action, type Context } from './bindings'
import { deleteStored, isLocalCommand, runSlash } from './commands'

/** Main's double-Esc and double-Enter windows (`src/config/timing.ts`, `useSubmission.ts`). */
const DOUBLE_ESC_MS = 500
const DOUBLE_ENTER_MS = 450

export class Keys {
  private escAt = 0
  private emptyEnterAt = 0

  constructor(private readonly app: App) {}

  /** A printable key with no binding, typed into the composer. */
  plainChar(key: Key): boolean {
    const context = this.app.context()
    return (
      (context === 'composer' || context === 'palette') &&
      key.name === 'char' &&
      !key.ctrl &&
      !key.alt &&
      !key.meta &&
      lookup(context, key) === null
    )
  }

  key(key: Key): void {
    if (this.app.secret.active) return this.app.secret.key(key, this.app.session, this.app.backend.client)
    const context = this.app.context()
    const armed = context === 'picker' ? (this.app.picker?.switcher?.armed ?? null) : null
    if (armed !== null && this.app.picker?.switcher !== undefined) {
      // Once armed, only a second `d` deletes; any other key takes the question back (main).
      this.app.picker.switcher.armed = null
      if (spec(key) === 'd') void deleteStored(this.app, armed).then(() => this.app.render())
      return
    }
    const action = lookup(context, key)
    if (action !== 'escape') this.app.escPrimed = false
    if (action !== null) {
      this.act(action, context, key)
      return
    }
    if (key.name === 'char' && !key.ctrl && !key.alt && !key.meta) this.typeChar(context, key.text)
  }

  private typeChar(context: Context, text: string): void {
    if (context === 'approval') {
      const n = Number.parseInt(text, 10)
      const prompt = this.app.prompts.current()
      if (
        prompt?.kind === 'approval' &&
        n >= 1 &&
        n <= approvalChoices(prompt).length &&
        this.app.promptUi !== null
      ) {
        this.app.promptUi.selected = n - 1
        this.app.card.answerApproval()
      }
      return
    }
    if (context === 'clarify') {
      const ui = this.app.promptUi
      const prompt = this.app.prompts.current()
      if (ui === null || prompt?.kind !== 'clarify') return
      const question = prompt.questions[ui.question]
      if (ui.typing === null && question !== undefined && question.choices.length > 0) {
        const n = Number.parseInt(text, 10)
        if (n >= 1 && n <= question.choices.length + 1) {
          ui.selected = n - 1
          this.app.card.clarifyEnter()
        }
        return
      }
      ui.typing = (ui.typing ?? '') + text
      return
    }
    if (context === 'confirm') {
      const answer = text.toLowerCase()
      if (answer === 'y' || answer === 'n') this.answerConfirm(answer === 'y')
      return
    }
    if (context === 'picker') {
      this.armDelete(text)
      return
    }
    this.typeText(text, false)
  }

  typeText(text: string, pasted: boolean): void {
    if (this.app.secret.active) return this.app.secret.insert(text)
    const ui = this.app.promptUi
    if (this.app.context() === 'clarify' && ui !== null) {
      ui.typing = (ui.typing ?? '') + text
      return
    }
    if (pasted) this.app.draft.paste(text)
    else this.app.draft.insert(text)
    this.app.paletteSelected = 0
    this.app.history.reset()
  }

  scrollBy(rows: number): void {
    this.app.scroll = Math.max(0, this.app.scroll + rows)
  }

  private act(action: Action, context: Context, _key: Key): void {
    switch (action) {
      case 'cancel':
        this.cancel(context)
        return
      case 'redraw':
        this.app.previous = null
        return
      case 'page-up':
        this.scrollBy(Math.max(4, Math.floor(this.app.term.rows / 2)))
        return
      case 'page-down':
        this.scrollBy(-Math.max(4, Math.floor(this.app.term.rows / 2)))
        return
      case 'scroll-up':
        this.scrollBy(1)
        return
      case 'scroll-down':
        this.scrollBy(-1)
        return
      case 'submit':
        this.enter(context)
        return
      case 'newline':
        this.app.draft.insert('\n')
        return
      case 'eof':
        if (this.app.draft.empty) this.app.quit()
        return
      case 'escape':
        this.escape(context)
        return
      case 'up':
      case 'down':
        this.vertical(context, action === 'up' ? -1 : 1)
        return
      case 'complete':
        this.completePalette()
        return
      case 'toggle-paste':
        this.app.draft.toggleChip()
        return
      case 'next-question':
      case 'prev-question':
        this.app.card.switchQuestion(action === 'next-question' ? 1 : -1)
        return
      case 'close':
        this.app.picker = null
        return
      case 'scope':
        if (this.app.picker?.scope !== undefined)
          this.app.picker.scope = this.app.picker.scope === 'session' ? 'global' : 'session'
        return
      case 'model-picker':
        void runSlash(this.app, '/model')
        return
      case 'undo':
        this.app.draft.undo()
        return
      case 'redo':
        this.app.draft.redo()
        return
      case 'kill-end':
        this.app.draft.killToLineEnd()
        this.app.inputs.retry()
        return
      case 'retry':
        this.app.inputs.retry()
        return
      case 'queue-delete':
        // Ctrl+X deletes the queued row being edited, else opens the session switcher (main).
        if (this.app.inputs.queue.editing !== null) {
          this.app.inputs.remove(this.app.inputs.queue.editing)
          this.app.draft.clear()
        } else void runSlash(this.app, '/resume', { echo: false })
        return
      case 'editor':
        void this.app.openEditor()
        return
      case 'backspace':
        if (context === 'clarify' && this.app.promptUi !== null && this.app.promptUi.typing !== null)
          this.app.promptUi.typing = this.app.promptUi.typing.slice(0, -1)
        else if (context === 'composer' || context === 'palette') this.app.draft.backspace()
        return
      case 'left':
      case 'right':
      case 'home':
      case 'end':
      case 'word-left':
      case 'word-right':
      case 'delete':
      case 'delete-word':
      case 'kill-start':
      case 'pick':
        this.edit(action, context)
        return
      default: {
        const _exhaustive: never = action
        return _exhaustive
      }
    }
  }

  private edit(action: Action, context: Context): void {
    if (context !== 'composer' && context !== 'palette') return
    const d = this.app.draft
    const table: Partial<Record<Action, () => void>> = {
      left: () => d.left(),
      right: () => d.right(),
      home: () => d.home(),
      end: () => d.end(),
      'word-left': () => d.wordLeft(),
      'word-right': () => d.wordRight(),
      delete: () => d.deleteForward(),
      'delete-word': () => d.deleteWordBack(),
      'kill-start': () => d.killToLineStart(),
      'kill-end': () => d.killToLineEnd(),
    }
    table[action]?.()
  }

  private cancel(context: Context): void {
    if (this.app.selection !== null) {
      this.app.pointer.copySelection()
      return
    }
    if (context === 'approval') {
      this.app.card.answerApproval('deny')
      return
    }
    if (context === 'clarify') {
      void this.app.card.answerClarify(true)
      return
    }
    if (context === 'confirm' || context === 'picker') {
      this.app.confirm = null
      this.app.picker = null
      return
    }
    if (!this.app.draft.empty) {
      this.app.draft.clear()
      this.app.inputs.queue.editing = null
      return
    }
    if (busy(this.app.turn)) {
      void this.app.interrupt()
      return
    }
    this.app.quit()
  }

  private escape(context: Context): void {
    if (this.app.selection !== null) this.app.selection = null
    else if (context === 'composer' || context === 'palette') this.composerEscape()
    else if (context === 'confirm') this.app.confirm = null
    else if (context === 'picker') {
      const back = this.app.picker?.back
      if (back === undefined) this.app.picker = null
      else void Promise.resolve(back()).then(() => this.app.render())
    } else if (context === 'approval') this.app.card.answerApproval('deny')
    else if (context === 'clarify') {
      if (this.app.promptUi !== null && this.app.promptUi.typing !== null) this.app.promptUi.typing = null
      else void this.app.card.answerClarify(true)
    }
  }

  /**
   * Esc in the composer (`INVENTORY.md` §5.1): cancels a queue edit; twice within 500 ms discards
   * the draft into history, or interrupts a running turn when there is no draft; on an idle, empty
   * composer one Esc primes `esc again to edit previous message`.
   */
  private composerEscape(): void {
    if (this.app.inputs.queue.editing !== null) {
      this.app.inputs.queue.editing = null
      this.app.draft.clear()
      return
    }
    const now = Date.now()
    const double = now - this.escAt <= DOUBLE_ESC_MS
    this.escAt = now
    if (double && !this.app.draft.empty) {
      const text = this.app.draft.text()
      if (text.trim() !== '') this.app.history.add(text)
      this.app.draft.clear()
      this.escAt = 0
      this.app.escPrimed = false
      return
    }
    if (double && busy(this.app.turn)) {
      void this.app.interrupt()
      this.escAt = 0
      this.app.escPrimed = false
      return
    }
    // The second Esc of a prime opens main's rewind browser, which needs a rewind verb on the
    // wire (none yet): it only takes the hint down.
    const eligible = !busy(this.app.turn) && this.app.draft.empty && this.app.session !== null
    this.app.escPrimed = eligible && !this.app.escPrimed
  }

  private vertical(context: Context, direction: -1 | 1): void {
    if (context === 'confirm' && this.app.confirm !== null) {
      this.app.confirm.selected = direction < 0 ? 0 : 1
      return
    }
    if (context === 'picker' && this.app.picker !== null) {
      const n = this.app.picker.rows.length
      this.app.picker.selected = (this.app.picker.selected + direction + n) % Math.max(1, n)
      return
    }
    if ((context === 'approval' || context === 'clarify') && this.app.promptUi !== null) {
      const count = this.promptChoiceCount()
      this.app.promptUi.selected = (this.app.promptUi.selected + direction + count) % Math.max(1, count)
      return
    }
    if (context === 'palette') {
      const n = this.app.paletteRows().length
      this.app.paletteSelected = (this.app.paletteSelected + direction + n) % Math.max(1, n)
      return
    }
    if (this.app.draft.vertical(direction)) return
    // The queue comes before history: Up selects its first row, Down its last (main's order).
    const row = this.app.inputs.queue.cycle(direction < 0 ? 1 : -1)
    if (row !== null) {
      this.app.draft.set(row.text)
      return
    }
    const entry = this.app.history.step(direction, this.app.draft.text())
    if (entry !== null) this.app.draft.set(entry)
  }

  private promptChoiceCount(): number {
    const prompt = this.app.prompts.current()
    if (prompt?.kind === 'approval') return approvalChoices(prompt).length
    if (prompt?.kind === 'clarify')
      return (prompt.questions[this.app.promptUi?.question ?? 0]?.choices.length ?? 0) + 1
    return 1
  }

  private completePalette(): void {
    const row = this.app.paletteRows()[this.app.paletteSelected]
    if (row !== undefined) this.app.draft.set(row.name)
  }

  private enter(context: Context): void {
    if (context === 'approval') {
      this.app.card.answerApproval()
      return
    }
    if (context === 'clarify') {
      this.app.card.clarifyEnter()
      return
    }
    if (context === 'picker') {
      void this.pick()
      return
    }
    if (context === 'confirm') {
      this.answerConfirm(this.app.confirm?.selected === 1)
      return
    }
    if (context === 'palette') {
      const rows = this.app.paletteRows()
      const typed = this.app.draft.text()
      // A fully typed command name runs as typed; only a partial word takes the selected row.
      const word = typed.slice(1).toLowerCase()
      const exact =
        rows.some(r => r.name === typed) ||
        isLocalCommand(word) ||
        this.app.commands.some(c => c.name === word || c.aliases.includes(word))
      const row = rows[this.app.paletteSelected]
      if (!exact && row !== undefined) this.app.draft.set(row.name)
    }
    const text = this.app.draft.text()
    if (text.trim() === '') {
      this.emptyEnter()
      return
    }
    this.emptyEnterAt = 0
    if (this.app.inputs.queue.editing !== null) {
      void this.app.inputs.commitEdit(text)
      return
    }
    this.dispatch(text)
  }

  /** A submitted line: a slash command runs at once (never queued), `!cmd` runs here, the rest is sent. */
  dispatch(text: string): void {
    const shown = [...this.app.draft.view()]
    const display = shown.map(u => (typeof u === 'string' ? u : u.label)).join('')
    const pastes = shown.flatMap(u => (typeof u === 'string' ? [] : [u.text]))
    this.app.history.add(text)
    this.app.scroll = 0
    if (text.startsWith('/')) {
      this.app.draft.clear()
      // Shared metrics count each command a person types once, locally handled ones too; the backend
      // keeps only its registry name (`main`'s reportSlashCommand). Fire and forget.
      this.app.backend.client.call('shared_metrics.slash_command', { command: text }).catch(() => undefined)
      if (!this.app.inputs.command(text)) void runSlash(this.app, text)
      return
    }
    if (text.startsWith('!')) {
      this.app.draft.clear()
      void this.app.inputs.shell(text.slice(1).trim())
      return
    }
    // The journal clears the composer once the input is on disk.
    void this.app.inputs.submit(text, shown.some(u => typeof u !== 'string') ? display : null, pastes)
  }

  /** Enter twice on an empty composer: interrupts a running turn, else resends an unconfirmed input. */
  private emptyEnter(): void {
    const now = Date.now()
    const double = now - this.emptyEnterAt < DOUBLE_ENTER_MS
    this.emptyEnterAt = now
    if (!double) return
    if (busy(this.app.turn)) void this.app.interrupt()
    else this.app.inputs.retry()
  }

  private async pick(): Promise<void> {
    const picker = this.app.picker
    if (picker === null) return
    // A view with nothing to choose (the skill inspect view): Enter goes back, as Esc does.
    if (picker.rows.length === 0 && picker.back !== undefined) {
      await picker.back()
      this.app.render()
      return
    }
    const action = picker.actions?.[picker.selected]
    if (action !== undefined) {
      await action()
      this.app.render()
      return
    }
    const value = picker.values[picker.selected]
    this.app.picker = null
    // The switcher's current row is this session: Enter just closes it.
    if (value === undefined || value === '') return
    await runSlash(this.app, value, { echo: false })
  }

  /** A `d` on a stored row of the session switcher arms its delete. */
  private armDelete(text: string): void {
    const open = this.app.picker?.switcher
    const row = open?.rows[this.app.picker?.selected ?? -1]
    if (open !== undefined && text.toLowerCase() === 'd' && row?.kind === 'stored') open.armed = row.id
  }

  private answerConfirm(yes: boolean): void {
    const open = this.app.confirm
    this.app.confirm = null
    if (yes) open?.run()
  }
}
