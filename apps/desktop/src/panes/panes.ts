/**
 * The right sidebar and what it shows. Today that is the terminal pane; the files, review and
 * preview panes take their place beside it as they are built. One owner, built in the
 * composition root: whether the sidebar is shown, and the terminals.
 *
 * Main's rules: showing the terminal with no terminal open starts one; closing the last terminal
 * hides the sidebar. Every way of showing it (the titlebar button, the View menu, the status bar,
 * the palette, Ctrl+`) goes through `toggle`.
 */

import { createStore, type ReadStore } from '../core/store'
import { createTerminals, type Screen, type Terminals, type TerminalsDeps } from './terminals'

export interface Panes<S extends Screen> {
  /** The right sidebar is shown. */
  readonly sidebar: ReadStore<boolean>
  readonly terminals: Terminals<S>
  /** Show the sidebar (starting a terminal when none is open), or hide it. */
  toggle(): void
  /** A new terminal tab, with the sidebar shown. */
  newTerminal(): void
}

export const createPanes = <S extends Screen>(
  deps: Omit<TerminalsDeps<S>, 'emptied'> & { readonly failed: (reason: string) => void },
): Panes<S> => {
  const sidebar = createStore(false)
  const terminals = createTerminals({ ...deps, emptied: () => sidebar.set(false) })
  const create = (): void =>
    void terminals.create().catch((error: unknown) => {
      deps.failed(error instanceof Error ? error.message : String(error))
    })
  const show = (): void => {
    sidebar.set(true)
    if (terminals.state.get().tabs.length === 0) create()
  }
  return {
    sidebar,
    terminals,
    toggle: () => (sidebar.get() ? sidebar.set(false) : show()),
    newTerminal: () => {
      sidebar.set(true)
      create()
    },
  }
}
