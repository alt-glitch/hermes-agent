/** A key as the loop sees it: OpenTUI's name for it, the text it types, its modifiers. */
export interface Key {
  readonly name: string
  readonly text: string
  readonly ctrl: boolean
  readonly alt: boolean
  readonly shift: boolean
}
