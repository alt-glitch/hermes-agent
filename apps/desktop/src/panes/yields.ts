/**
 * Which keys a focused terminal hands to the app. A shell uses nearly every chord (Ctrl+K kills a
 * line, Ctrl+P walks history, Ctrl+D ends input), so the terminal keeps all of them but the ones
 * that move the app's own panes (VS Code's "commands to skip shell"): toggle terminal, new
 * terminal, toggle the right sidebar. xterm then leaves the key alone and the window's command
 * layer runs it, under the user's own bindings.
 */

import { actionsPressedBy, bindingsFrom, chordOfPress, KEYBINDS_PREF } from '../settings/keymap'

const APP_ACTIONS: ReadonlySet<string> = new Set([
  'view.showTerminal',
  'view.newTerminal',
  'view.toggleRightSidebar',
])

export const yieldsToApp = (
  event: Pick<KeyboardEvent, 'type' | 'key' | 'code' | 'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey'>,
  platform: string,
  prefs: Readonly<Record<string, string>>,
): boolean => {
  if (event.type !== 'keydown') return false
  const chord = chordOfPress(event, platform)
  if (chord === null || !chord.includes('Mod')) return false
  return actionsPressedBy(chord, bindingsFrom(prefs[KEYBINDS_PREF])).some(action => APP_ACTIONS.has(action))
}
