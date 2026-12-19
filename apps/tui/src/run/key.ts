/** A key as the loop sees it: OpenTUI's name for it, the text it types, its modifiers. */
export interface Key {
  readonly name: string
  readonly text: string
  readonly ctrl: boolean
  readonly alt: boolean
  readonly shift: boolean
  /** Cmd on a Mac (the kitty keyboard protocol's super bit; what `/terminal-setup`'s IDE bindings send). */
  readonly super?: boolean
}
