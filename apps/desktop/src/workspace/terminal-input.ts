import type { Platform } from '@hermes/desktop-ipc'
import type { ILink, Terminal } from '@xterm/xterm'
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

/** Xterm requests links for a single physical row. Reassemble its wrapped
 * logical line, mapping UTF-16 indices back to cells for wide or combining
 * characters. The first xterm provider retains precedence for OSC 8 links. */
export function terminalWebLinks(term: Terminal, row: number, activate: ILink['activate']): ILink[] {
  const {
    cols,
    buffer: { active },
  } = term
  // A mouse move must not scan megabytes of unbroken log output. Allow a
  // maximum-length shell.openExternal URL plus the two surrounding rows.
  const maxRows = Math.ceil(8192 / cols) + 2
  let first = row - 1
  while (first > 0 && active.getLine(first)?.isWrapped) {
    first--
    if (row - first > maxRows) return []
  }
  const cells: number[] = []
  let text = ''
  const scratch = active.getNullCell()
  for (let y = first; y < active.length; y++) {
    const line = active.getLine(y)
    if (!line || (y !== first && !line.isWrapped)) break
    if (y - first >= maxRows) return []
    for (let x = 0; x < cols; x++) {
      const cell = line.getCell(x, scratch)
      if (!cell?.getWidth()) continue
      const chars = cell.getChars() || ' '
      text += chars
      for (let i = 0; i < chars.length; i++) cells.push(y * cols + x)
    }
  }
  const point = (n: number) => ({ x: (n % cols) + 1, y: Math.floor(n / cols) + 1 })
  const links: ILink[] = []
  for (const match of text.matchAll(/\bhttps?:\/\/[^\s<>"'’\x60]+/giu)) {
    let href = match[0].replace(/[.,:;!?]+$/u, '')
    if (href.endsWith(')') && !href.includes('(')) href = href.slice(0, -1)
    if (href.endsWith(']') && !href.includes('[')) href = href.slice(0, -1)
    const start = cells[match.index]
    const end = cells[match.index + href.length - 1]
    if (start === undefined || end === undefined || href.length > 8192 || !addressOf(href)) continue
    const range = { start: point(start), end: point(end) }
    if (range.start.y <= row && row <= range.end.y) links.push({ text: href, range, activate })
  }
  return links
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
