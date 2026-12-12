/**
 * The app's lifecycle as one explicit machine: `running -> quitting -> quit`, one way.
 *
 * Quitting with a live turn asks first (`asking`), and only from `running`: once the teardown has
 * begun nothing can ask again or go back, so a cancelled prompt can never leave a half torn-down
 * app (formal/desktop_lifecycle: QuitIsOneWay). Entering `quitting` closes the child registry in
 * the same step, so no spawn can slip in after it (NoSpawnAfterQuit), and the app exits only after
 * the registry is drained (QuitStopsEveryChild).
 */

import type { ChildRegistry } from './children.ts'
import type { Logger } from './log.ts'

export type Phase = 'running' | 'asking' | 'quitting' | 'quit'

export type LifecycleEvent =
  /** A quit from the menu, the keyboard, the last window, or the OS. `force` skips the prompt. */
  | { readonly type: 'quit'; readonly force: boolean }
  /** The user's answer to "Hermes is still working". */
  | { readonly type: 'answer'; readonly choice: 'keep' | 'quit' }
  /** The teardown finished and the registry is empty. */
  | { readonly type: 'settled' }

export type Effect = 'ask' | 'teardown' | 'exit'

export interface Step {
  readonly phase: Phase
  readonly effects: readonly Effect[]
}

const stay = (phase: Phase): Step => ({ phase, effects: [] })

/** The whole transition table. `busy` is whether any window reports a live turn. */
export function transition(phase: Phase, event: LifecycleEvent, busy: boolean): Step {
  switch (phase) {
    case 'running':
      if (event.type !== 'quit') return stay(phase)
      return busy && !event.force
        ? { phase: 'asking', effects: ['ask'] }
        : { phase: 'quitting', effects: ['teardown'] }
    case 'asking':
      if (event.type === 'answer') {
        return event.choice === 'keep' ? stay('running') : { phase: 'quitting', effects: ['teardown'] }
      }
      if (event.type === 'quit' && event.force) return { phase: 'quitting', effects: ['teardown'] }
      return stay(phase)
    case 'quitting':
      return event.type === 'settled' ? { phase: 'quit', effects: ['exit'] } : stay(phase)
    case 'quit':
      return stay(phase)
  }
}

export interface WorkSummary {
  readonly count: number
  readonly titles: readonly string[]
}

export interface LifecycleDeps {
  readonly children: ChildRegistry
  /** Before leaving running or accepting a pending quit, check each window's file editors. */
  readonly protectEdits?: () => boolean
  /** Shows the "still working" prompt; the answer comes back through `answer()`. */
  readonly ask: (work: WorkSummary) => void
  /** Ends the process. Called once, after the registry is empty. */
  readonly exit: () => void
  readonly log: Logger
  /** A teardown task that has not finished by then is abandoned, so quitting never hangs. */
  readonly teardownDeadlineMs?: number
}

type Task = () => Promise<void> | void

export class Lifecycle {
  readonly #deps: LifecycleDeps
  readonly #work = new Map<number, WorkSummary>()
  readonly #tasks: { name: string; run: Task }[] = []
  readonly #listeners = new Set<(phase: Phase) => void>()
  #phase: Phase = 'running'

  constructor(deps: LifecycleDeps) {
    this.#deps = deps
  }

  get phase(): Phase {
    return this.#phase
  }

  /** Live turns across every window; each window's report replaces only its own. */
  get work(): WorkSummary {
    const all = [...this.#work.values()]
    return { count: all.reduce((sum, w) => sum + w.count, 0), titles: all.flatMap(w => w.titles) }
  }

  reportWork(windowId: number, work: WorkSummary): void {
    if (work.count === 0) this.#work.delete(windowId)
    else this.#work.set(windowId, work)
  }

  forgetWindow(windowId: number): void {
    this.#work.delete(windowId)
  }

  /** Runs during the teardown, in registration order, before the children are drained. */
  onTeardown(name: string, run: Task): void {
    this.#tasks.push({ name, run })
  }

  onPhase(listener: (phase: Phase) => void): () => void {
    this.#listeners.add(listener)
    return () => this.#listeners.delete(listener)
  }

  requestQuit(force = false): void {
    if ((this.#phase === 'running' || (force && this.#phase === 'asking')) && this.#deps.protectEdits?.())
      return
    this.#dispatch({ type: 'quit', force })
  }

  answer(choice: 'keep' | 'quit'): void {
    if (this.#phase === 'asking' && choice === 'quit' && this.#deps.protectEdits?.()) choice = 'keep'
    this.#dispatch({ type: 'answer', choice })
  }

  #dispatch(event: LifecycleEvent): void {
    const step = transition(this.#phase, event, this.work.count > 0)
    if (step.phase !== this.#phase) {
      this.#deps.log.info('lifecycle', `${this.#phase} -> ${step.phase}`, { event: event.type })
      this.#phase = step.phase
      // Closing the registry happens in the same step as entering `quitting`, not in an effect.
      if (step.phase === 'quitting') this.#deps.children.close()
      for (const listener of this.#listeners) listener(step.phase)
    }
    for (const effect of step.effects) this.#run(effect)
  }

  #run(effect: Effect): void {
    switch (effect) {
      case 'ask':
        this.#deps.ask(this.work)
        return
      case 'teardown':
        void this.#teardown().then(() => this.#dispatch({ type: 'settled' }))
        return
      case 'exit':
        this.#deps.exit()
        return
    }
  }

  async #teardown(): Promise<void> {
    const deadline = this.#deps.teardownDeadlineMs ?? 5000
    for (const task of this.#tasks) {
      let timer: ReturnType<typeof setTimeout> | undefined
      const late = new Promise<'late'>(resolve => {
        timer = setTimeout(() => resolve('late'), deadline)
      })
      try {
        // oxlint-disable-next-line no-await-in-loop -- tasks run in order: windows close before logs flush
        const outcome = await Promise.race([Promise.resolve().then(task.run), late])
        if (outcome === 'late') this.#deps.log.warn('lifecycle', `teardown task ${task.name} abandoned`)
      } catch (error) {
        this.#deps.log.warn('lifecycle', `teardown task ${task.name} failed`, { error: String(error) })
      } finally {
        clearTimeout(timer)
      }
    }
    await this.#deps.children.drain()
  }
}
