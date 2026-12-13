import type { Platform } from '@hermes/desktop-ipc'
import { addressOf } from '../browser/tabs'

type Key = Pick<KeyboardEvent, 'type' | 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey' | 'isComposing'>

export type TerminalIntent = 'copy' | 'paste' | 'composer' | 'all'

/** A plain click belongs to xterm selection. A terminal may print arbitrary
 * OSC links, so pass only explicit, credential-free HTTP(S) locations. */
export const terminalLink = (
  event: Pick<MouseEvent, 'button' | 'altKey' | 'ctrlKey' | 'metaKey' | 'shiftKey'>,
  href: string,
  platform: Platform,
) => {
  if (event.button !== 0 || event.altKey || !(platform === 'darwin' ? event.metaKey : event.ctrlKey))
    return null
  if (!/^https?:\/\//i.test(href) || href.length > 8192) return null
  const url = addressOf(href)
  return url ? { url, external: event.shiftKey } : null
}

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
