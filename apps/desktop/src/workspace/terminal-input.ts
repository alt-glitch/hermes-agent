import type { Platform } from '@hermes/desktop-ipc'

type Key = Pick<KeyboardEvent, 'type' | 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey' | 'isComposing'>

export type TerminalIntent = 'copy' | 'paste' | 'composer' | 'all'

/** Leave ^C (interrupt), ^L (clear) and ^V (literal next) to the shell
 * unless the user has a selection or presses the explicit clipboard chord. */
export const terminalIntent = (e: Key, selected: boolean, platform: Platform): TerminalIntent | null => {
  if (e.type !== 'keydown' || e.altKey || e.isComposing) return null
  const mac = platform === 'darwin'
  if (mac ? !e.metaKey || e.ctrlKey : !e.ctrlKey || e.metaKey) return null
  const key = e.key.toLowerCase()
  if (key === 'l' && selected && !e.shiftKey) return 'composer'
  if (key === 'v' && (mac || e.shiftKey)) return 'paste'
  if (key === 'c' && selected) return 'copy'
  return null
}
