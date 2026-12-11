/**
 * A terminal tab's screen as the pane sees it, and what making one needs. Types only: the screen
 * itself is `xterm-screen.ts`, loaded when the first terminal opens, so nothing of xterm.js is in
 * the window's first chunk.
 */

import type { ReadStore } from '../core/store'
import type { Screen } from './terminals'

/** How the screen draws: the app's light or dark look and the terminal font from settings. */
export interface ScreenLook {
  readonly dark: boolean
  /** `terminal.font_family` as written in config.yaml; empty: the bundled JetBrains Mono. */
  readonly fontFamily: string
}

export interface ScreenOptions {
  readonly look: ReadStore<ScreenLook>
  /** `darwin`, `linux`, `win32`: which modifier opens a link and copies (Cmd on macOS, else Ctrl). */
  readonly platform: string
  openLink(url: string): void
  readClipboard(): Promise<string>
  writeClipboard(text: string): void
  /** A key the app runs as a command (Ctrl+` hides the pane): xterm lets it through to the window. */
  yields(event: KeyboardEvent): boolean
}

export interface PaneScreen extends Screen {
  /** Moves the screen into `slot` (opening it there the first time) and fits it. */
  attach(slot: HTMLElement): void
  /** Takes the screen out of the page; the shell keeps writing into it. */
  detach(): void
  /** Fits the grid to the slot (after the pane or the window changed size). */
  fit(): void
  focus(): void
  /** The selected text, '' when nothing is selected. */
  selection(): string
  selectAll(): void
  /** Types `text` into the shell as a paste (bracketed when the shell asks for that). */
  paste(text: string): void
}
