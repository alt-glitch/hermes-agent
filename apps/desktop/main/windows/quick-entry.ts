/**
 * Quick entry: a global chord (Cmd/Ctrl+Shift+Space unless rebound) summons a small composer
 * over whatever app has focus, on the display the cursor is on; the same chord, Escape or a
 * click elsewhere puts it away. Its prompt goes to the main window (`submit-relay.ts`).
 *
 * Main owns the chord and its file (`quick-entry.json`), so a cold launch registers it without
 * the renderer. A chord the system refuses is reported as `taken`, never swallowed; a switched-off
 * feature never holds a chord.
 */

import { screen } from 'electron'
import type { BrowserWindow } from 'electron'
import type { QuickEntryResult, QuickEntryState } from '@hermes/desktop-ipc'
import { quickEntryBounds } from '../geometry.ts'
import type { JsonFile } from '../json-file.ts'
import type { Logger } from '../log.ts'
import type { Windows } from '../windows.ts'
import { focusWindow } from '../windows.ts'
import { parseAccelerator } from './chords.ts'
import type { GlobalChords } from './chords.ts'
import type { QuickEntrySettings } from './saved.ts'
import { SUBMIT_TIMEOUT_MS, SubmitRelay } from './submit-relay.ts'

export interface QuickEntryDeps {
  readonly windows: Windows
  readonly saved: JsonFile<QuickEntrySettings>
  readonly chords: GlobalChords
  readonly log: Logger
  readonly showApp: () => void
}

const refused = (code: string, message: string, retryable: boolean): QuickEntryResult => ({
  ok: false,
  code,
  message,
  retryable,
})

export class QuickEntry {
  readonly #deps: QuickEntryDeps
  readonly #relay: SubmitRelay
  #state: QuickEntryState
  #window: BrowserWindow | null = null

  constructor(deps: QuickEntryDeps) {
    this.#deps = deps
    const saved = deps.saved.get()
    this.#state = { ...saved, registered: false, error: null }
    this.#relay = new SubmitRelay({
      timers: {
        set: (run, ms) => {
          const handle = setTimeout(run, ms)
          return () => clearTimeout(handle)
        },
      },
      timeoutMs: SUBMIT_TIMEOUT_MS,
      onSuccess: () => {
        this.dismiss()
        deps.showApp()
      },
      // The user may be typing again: the window keeps its place and reconciles the unknown outcome.
      onLate: (correlationId, result) => {
        if (this.#window !== null)
          deps.windows.pushTo(this.#window.id, 'quickEntry.lateResult', { correlationId, result })
      },
    })
  }

  get state(): QuickEntryState {
    return this.#state
  }

  /** Registers the saved chord; called once the app is ready. */
  start(): QuickEntryState {
    return this.#apply(this.#deps.saved.get())
  }

  async configure(change: {
    readonly enabled?: boolean
    readonly shortcut?: string
  }): Promise<QuickEntryState> {
    const current = this.#deps.saved.get()
    const enabled = change.enabled ?? current.enabled
    if (change.shortcut !== undefined) {
      const parsed = parseAccelerator(change.shortcut)
      if (!parsed.ok) {
        // A chord that does not parse is reported and not saved; the working one stays registered.
        return { ...this.#state, error: 'invalid' }
      }
      await this.#deps.saved.update(() => ({ enabled, shortcut: parsed.accelerator }))
    } else {
      await this.#deps.saved.update(saved => (saved.enabled === enabled ? saved : { ...saved, enabled }))
    }
    return this.#apply(this.#deps.saved.get())
  }

  /** The chord: summons the composer, or puts it away when it is up. */
  toggle(): void {
    const window = this.#window
    if (window !== null && !window.isDestroyed() && window.isVisible()) {
      window.hide()
      return
    }
    const area = screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea
    if (window !== null && !window.isDestroyed()) {
      window.setBounds(quickEntryBounds(area))
      focusWindow(window)
      this.#deps.windows.pushTo(window.id, 'quickEntry.shown', null)
      return
    }
    this.#window = this.#spawn(quickEntryBounds(area))
  }

  dismiss(): void {
    const window = this.#window
    if (window !== null && !window.isDestroyed()) window.hide()
  }

  /** From the quick-entry window: hands the prompt to the main window and waits for its answer. */
  submit(
    windowId: number,
    text: string,
    target: string,
    connection?: string,
  ): Promise<QuickEntryResult> | QuickEntryResult {
    if (this.#window?.id !== windowId)
      return refused('forbidden', 'Only the quick-entry window submits.', false)
    const prompt = text.trim()
    if (prompt === '') return refused('empty', 'Enter a prompt before submitting.', false)
    const main = this.#deps.windows.main
    if (main === null || main.isDestroyed()) {
      return refused('no-primary', 'The main Hermes window is not open.', true)
    }
    return this.#relay.begin(correlationId =>
      this.#deps.windows.pushTo(main.id, 'quickEntry.submitted', {
        correlationId,
        target,
        text: prompt,
        ...(connection ? { connection } : {}),
      }),
    )
  }

  /** From the main window only: the outcome of a submit it was handed. */
  acknowledge(windowId: number, correlationId: string, result: QuickEntryResult): void {
    if (this.#deps.windows.main?.id !== windowId) throw new Error('Only the main window answers quick entry.')
    this.#relay.acknowledge(correlationId, result)
  }

  #apply(saved: QuickEntrySettings): QuickEntryState {
    const { chords, log } = this.#deps
    if (!saved.enabled) {
      chords.release('quick-entry')
      // Switching the feature off must not leave an always-on-top window behind.
      if (this.#window !== null && !this.#window.isDestroyed()) this.#window.close()
      this.#state = { ...saved, registered: false, error: null }
      return this.#state
    }
    const registered = chords.claim('quick-entry', saved.shortcut, () => this.toggle())
    if (!registered) log.warn('quick-entry', `${saved.shortcut} is taken by another application`)
    this.#state = { ...saved, registered, error: registered ? null : 'taken' }
    return this.#state
  }

  #spawn(bounds: ReturnType<typeof quickEntryBounds>): BrowserWindow {
    const window = this.#deps.windows.open({ kind: 'quick-entry' }, bounds)
    // Losing focus puts it away, like Spotlight: it never holds the keyboard captive.
    window.on('blur', () => {
      if (!window.isDestroyed()) window.hide()
    })
    window.on('closed', () => {
      if (this.#window === window) this.#window = null
    })
    return window
  }
}
