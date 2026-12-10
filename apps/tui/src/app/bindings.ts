/**
 * Key dispatch as data: which key does what in which context (`INVENTORY.md` §5). A key event
 * becomes a spec string (`ctrl+c`, `alt+enter`, `pageup`); the first row matching the context
 * and the spec names the action. Printable characters with no row are typed into the composer.
 */

import type { Key } from '../term/input'

export type Context = 'composer' | 'palette' | 'approval' | 'clarify' | 'picker'

export type Action =
  | 'submit'
  | 'newline'
  | 'cancel'
  | 'eof'
  | 'redraw'
  | 'left'
  | 'right'
  | 'home'
  | 'end'
  | 'word-left'
  | 'word-right'
  | 'backspace'
  | 'delete'
  | 'delete-word'
  | 'kill-start'
  | 'kill-end'
  | 'up'
  | 'down'
  | 'page-up'
  | 'page-down'
  | 'scroll-up'
  | 'scroll-down'
  | 'escape'
  | 'complete'
  | 'toggle-paste'
  | 'model-picker'
  | 'pick'
  | 'next-question'
  | 'prev-question'
  | 'close'

export interface Binding {
  readonly keys: readonly string[]
  readonly when: readonly Context[]
  readonly action: Action
}

const ALL: readonly Context[] = ['composer', 'palette', 'approval', 'clarify', 'picker']
const TYPING: readonly Context[] = ['composer', 'palette']

export const BINDINGS: readonly Binding[] = [
  { keys: ['ctrl+c'], when: ALL, action: 'cancel' },
  { keys: ['ctrl+l'], when: ALL, action: 'redraw' },
  { keys: ['pageup'], when: ALL, action: 'page-up' },
  { keys: ['pagedown'], when: ALL, action: 'page-down' },
  { keys: ['shift+up'], when: ALL, action: 'scroll-up' },
  { keys: ['shift+down'], when: ALL, action: 'scroll-down' },
  { keys: ['enter'], when: ['composer', 'palette', 'approval', 'clarify', 'picker'], action: 'submit' },
  { keys: ['shift+enter', 'ctrl+enter', 'alt+enter', 'ctrl+j'], when: TYPING, action: 'newline' },
  { keys: ['ctrl+d'], when: TYPING, action: 'eof' },
  { keys: ['ctrl+o'], when: TYPING, action: 'model-picker' },
  { keys: ['ctrl+p'], when: TYPING, action: 'toggle-paste' },
  { keys: ['tab'], when: ['palette'], action: 'complete' },
  { keys: ['tab'], when: ['clarify'], action: 'next-question' },
  { keys: ['shift+tab'], when: ['clarify'], action: 'prev-question' },
  { keys: ['escape'], when: ALL, action: 'escape' },
  { keys: ['up'], when: ALL, action: 'up' },
  { keys: ['down'], when: ALL, action: 'down' },
  { keys: ['left'], when: ['composer', 'palette', 'clarify'], action: 'left' },
  { keys: ['right'], when: ['composer', 'palette', 'clarify'], action: 'right' },
  { keys: ['home', 'ctrl+a'], when: ['composer', 'palette', 'clarify'], action: 'home' },
  { keys: ['end', 'ctrl+e'], when: ['composer', 'palette', 'clarify'], action: 'end' },
  { keys: ['alt+left', 'ctrl+left', 'alt+b'], when: TYPING, action: 'word-left' },
  { keys: ['alt+right', 'ctrl+right', 'alt+f'], when: TYPING, action: 'word-right' },
  { keys: ['backspace'], when: ['composer', 'palette', 'clarify', 'picker'], action: 'backspace' },
  { keys: ['delete'], when: TYPING, action: 'delete' },
  { keys: ['ctrl+w', 'alt+backspace', 'ctrl+backspace'], when: TYPING, action: 'delete-word' },
  { keys: ['ctrl+u'], when: ['composer', 'palette', 'clarify', 'picker'], action: 'kill-start' },
  { keys: ['ctrl+k'], when: TYPING, action: 'kill-end' },
  { keys: ['q'], when: ['picker'], action: 'close' },
]

/** `ctrl+alt+shift+name`, with the character as the name for printable keys. */
export function spec(key: Key): string {
  const name = key.name === 'char' ? key.text.toLowerCase() : key.name
  return `${key.ctrl ? 'ctrl+' : ''}${key.alt || key.meta ? 'alt+' : ''}${key.shift && key.name !== 'char' ? 'shift+' : ''}${name}`
}

export function lookup(context: Context, key: Key): Action | null {
  const wanted = spec(key)
  for (const binding of BINDINGS)
    if (binding.when.includes(context) && binding.keys.includes(wanted)) return binding.action
  return null
}
