/**
 * The window's terminals: the tabs of the terminal pane and the shell behind each, one owner for
 * all of it (built in the composition root, nothing module-level).
 *
 * A tab's shell lives in the main process (`terminal.*` channels, node-pty in a utility process);
 * its screen (xterm.js) lives here, made by `makeScreen`, which loads xterm the first time a tab is
 * made. A screen outlives the pane: hiding the pane detaches the screen's element and the shell
 * keeps writing into it, so the scrollback is all there when the pane comes back.
 *
 * A tab's life is `Life`, moved only by `step`. The rules the store keeps whatever order the
 * user's closes and the main process's answers arrive in: a shell that started is disposed exactly
 * once, unless it exited first (a tab closed while its shell was starting disposes the shell when
 * the start answers); input and resizes go only to a running shell; a shell that exits closes its
 * tab (main's rule: `exit` closes the terminal), and closing the last tab hides the pane.
 */

import type { Bridge, TerminalExit, TerminalOutput, TerminalStart } from '@hermes/desktop-ipc'

import { createStore, type ReadStore } from '../core/store'

export interface Size {
  readonly cols: number
  readonly rows: number
}

export type Life =
  | { readonly kind: 'starting' }
  | { readonly kind: 'running'; readonly pty: string; readonly shell: string }
  | { readonly kind: 'exited'; readonly code: number | null }
  | { readonly kind: 'failed'; readonly reason: string }

export type LifeEvent =
  | { readonly kind: 'started'; readonly pty: string; readonly shell: string }
  | { readonly kind: 'failed'; readonly reason: string }
  | { readonly kind: 'exited'; readonly code: number | null }

/** The one transition table: an event that does not apply leaves the life as it is. */
export const step = (life: Life, event: LifeEvent): Life => {
  switch (event.kind) {
    case 'started':
      return life.kind === 'starting' ? { kind: 'running', pty: event.pty, shell: event.shell } : life
    case 'failed':
      return life.kind === 'starting' ? { kind: 'failed', reason: event.reason } : life
    case 'exited':
      return life.kind === 'running' ? { kind: 'exited', code: event.code } : life
    default: {
      const _exhaustive: never = event
      return _exhaustive
    }
  }
}

export interface Tab {
  readonly id: number
  /** `Terminal` until the shell answers, then its name (`bash`, `zsh`), as main labels a tab. */
  readonly title: string
  readonly life: Life
}

export interface TerminalsState {
  readonly tabs: readonly Tab[]
  /** The tab on screen; null exactly when there are no tabs. */
  readonly active: number | null
}

/** What the store asks of a screen. */
export interface Screen {
  write(data: string): void
  /** The current grid (80x24 until the screen is first fitted into the pane). */
  size(): Size
  onInput(listener: (data: string) => void): void
  onResize(listener: (size: Size) => void): void
  dispose(): void
}

/** The main process's terminals (`ipc/features/terminal.ts`), as the store uses them. */
export interface TerminalPort {
  start(request: Size & { readonly cwd?: string }): Promise<TerminalStart>
  attach(pty: string): void
  write(pty: string, data: string): void
  resize(pty: string, size: Size): void
  dispose(pty: string): void
  onOutput(listener: (output: TerminalOutput) => void): void
  onExit(listener: (exit: TerminalExit) => void): void
}

export const terminalPort = (bridge: Pick<Bridge, 'invoke' | 'send' | 'on'>): TerminalPort => ({
  start: request => bridge.invoke('terminal.start', request),
  attach: pty => bridge.send('terminal.attach', { id: pty }),
  write: (pty, data) => bridge.send('terminal.write', { id: pty, data }),
  resize: (pty, { cols, rows }) => bridge.send('terminal.resize', { id: pty, cols, rows }),
  dispose: pty => bridge.send('terminal.dispose', { id: pty }),
  onOutput: listener => void bridge.on('terminal.output', listener),
  onExit: listener => void bridge.on('terminal.exited', listener),
})

export interface TerminalsDeps<S extends Screen> {
  readonly port: TerminalPort
  /** Makes screens; the first call loads xterm (the store calls it when the first tab is made). */
  readonly makeScreen: () => Promise<() => S>
  /** Where a new shell starts: the open chat's folder; null leaves it to main (the default
   *  project directory, else the home folder). */
  readonly cwd: () => string | null
  /** The last tab closed: the pane hides. */
  readonly emptied: () => void
}

export interface Terminals<S extends Screen> {
  readonly state: ReadStore<TerminalsState>
  /** A new tab with a fresh shell, put on screen. */
  create(): Promise<void>
  select(id: number): void
  close(id: number): void
  closeOthers(id: number): void
  closeAll(): void
  screen(id: number): S | null
}

const NO_TERMINALS: TerminalsState = { tabs: [], active: null }

const reasonOf = (error: unknown): string => (error instanceof Error ? error.message : String(error))

export const createTerminals = <S extends Screen>(deps: TerminalsDeps<S>): Terminals<S> => {
  const { port } = deps
  const state = createStore<TerminalsState>(NO_TERMINALS)
  const screens = new Map<number, S>()
  /** The running shell of each tab, by the main process's id. */
  const byPty = new Map<string, number>()
  let factory: Promise<() => S> | null = null
  let nextId = 1

  const lifeOf = (id: number): Life | null => state.get().tabs.find(tab => tab.id === id)?.life ?? null

  const apply = (id: number, event: LifeEvent): void =>
    state.update(current => ({
      ...current,
      tabs: current.tabs.map(tab => {
        if (tab.id !== id) return tab
        const life = step(tab.life, event)
        return { ...tab, life, title: life.kind === 'running' ? life.shell : tab.title }
      }),
    }))

  /** Forgets a tab and ends its shell when one runs; the next tab (else the previous) takes the screen. */
  const remove = (id: number): void => {
    const current = state.get()
    const index = current.tabs.findIndex(tab => tab.id === id)
    const tab = current.tabs[index]
    if (tab === undefined) return
    if (tab.life.kind === 'running') {
      byPty.delete(tab.life.pty)
      port.dispose(tab.life.pty)
    }
    screens.get(id)?.dispose()
    screens.delete(id)
    const tabs = current.tabs.filter(other => other.id !== id)
    const active = current.active !== id ? current.active : (tabs[index]?.id ?? tabs[index - 1]?.id ?? null)
    state.set({ tabs, active })
    if (tabs.length === 0) deps.emptied()
  }

  port.onOutput(({ id, data }) => {
    const tab = byPty.get(id)
    if (tab !== undefined) screens.get(tab)?.write(data)
  })

  port.onExit(({ id, code }) => {
    const tab = byPty.get(id)
    if (tab === undefined) return
    byPty.delete(id)
    apply(tab, { kind: 'exited', code })
    remove(tab)
  })

  const start = async (id: number, screen: S): Promise<void> => {
    const size = screen.size()
    const cwd = deps.cwd()
    const answer: TerminalStart = await port
      .start(cwd === null ? size : { cwd, ...size })
      .catch((error: unknown) => ({ ok: false, reason: reasonOf(error) }))
    if (!answer.ok) {
      if (lifeOf(id) === null) return
      apply(id, { kind: 'failed', reason: answer.reason })
      screen.write(`\x1b[31m${answer.reason}\x1b[0m\r\n`)
      return
    }
    // Closed while the shell was starting: nobody will use it.
    if (lifeOf(id)?.kind !== 'starting') {
      port.dispose(answer.id)
      return
    }
    apply(id, { kind: 'started', pty: answer.id, shell: answer.shell })
    byPty.set(answer.id, id)
    port.attach(answer.id)
    // The pane fitted the screen while the shell was starting.
    const now = screen.size()
    if (now.cols !== size.cols || now.rows !== size.rows) port.resize(answer.id, now)
  }

  return {
    state,
    create: async () => {
      // A failed load (a missing chunk) is tried again on the next tab.
      factory ??= deps.makeScreen().catch((error: unknown) => {
        factory = null
        throw error
      })
      const make = await factory
      const id = nextId++
      const screen = make()
      screens.set(id, screen)
      screen.onInput(data => {
        const life = lifeOf(id)
        if (life?.kind === 'running') port.write(life.pty, data)
      })
      screen.onResize(size => {
        const life = lifeOf(id)
        if (life?.kind === 'running') port.resize(life.pty, size)
      })
      state.update(current => ({
        tabs: [...current.tabs, { id, title: 'Terminal', life: { kind: 'starting' } }],
        active: id,
      }))
      await start(id, screen)
    },
    select: id => {
      if (state.get().tabs.some(tab => tab.id === id)) state.update(current => ({ ...current, active: id }))
    },
    close: remove,
    closeOthers: id => {
      for (const tab of state.get().tabs) if (tab.id !== id) remove(tab.id)
    },
    closeAll: () => {
      for (const tab of state.get().tabs) remove(tab.id)
    },
    screen: id => screens.get(id) ?? null,
  }
}
